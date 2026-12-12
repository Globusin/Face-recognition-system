"""Локальная запись независимых потоков камер. Без аутентификации и замка."""
import json
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2

from utils.capture.camera_manager import CameraManager
from utils.common.logger import log_warning
from utils.stereo.stereo_calibration import camera_signature, load_calibration, write_json
from utils.stereo.stereo_liveness import liveness_settings
from utils.stereo.two_view_pad import measurement_limits
from utils.paths import PROJECT_ROOT

ROLES = ('primary', 'secondary')
ROOT = PROJECT_ROOT / 'data/experiments/stereo_motion'


def experiment_path(name):
    if not name or Path(name).name != name or name in ('.', '..'):
        raise ValueError('Укажите простое имя эксперимента')
    path = ROOT / name
    if not path.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError('Каталог вне локального хранилища')
    return path


def create_experiment(name, config, manager, protocol):
    settings = liveness_settings(config)
    if not settings['calibration_id'] or not settings['mounting_confirmed']:
        raise ValueError('Нужна подтверждённая калибровка и неизменный монтаж')
    signature = camera_signature(manager)
    source = Path(config.get('stereo_calibration', {}).get('output_dir', 'data/calibration'))
    if not source.is_absolute():
        source = PROJECT_ROOT / source
    source = source / settings['calibration_id']
    folder = experiment_path(name)
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    snapshot = folder / 'calibration'
    snapshot.mkdir(mode=0o700)
    for filename in ('metadata.json', 'parameters.npz'):
        shutil.copyfile(source / filename, snapshot / filename)
    metadata, _ = load_calibration(snapshot, signature, mounting_confirmed=True)
    if metadata.get('units') != 'mm':
        raise ValueError('Калибровка должна быть в миллиметрах')
    try:
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=PROJECT_ROOT,
                                      text=True).strip()
        dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'],
                                            cwd=PROJECT_ROOT, text=True).strip())
    except (OSError, subprocess.SubprocessError):
        sha, dirty = None, None
    info = dict(version=1, experiment_id=name,
                created_at=datetime.now(timezone.utc).isoformat(),
                git_sha=sha, git_dirty=dirty, cameras=signature,
                calibration_id=settings['calibration_id'],
                calibration_fingerprint=metadata['validation']['fingerprint'],
                image_size=metadata['image_size'],
                limits=measurement_limits(config.get('stereo_pad', {})),
                classifier=settings['classifier'],
                pair_max_delta_ms=manager.pairer.max_delta_ns / 1e6,
                detector='dlib_hog', landmark_model='dlib_68',
                monitor_detector=config.get('face_detection', {}).get('backend', 'haar'),
                timestamp_source='read_complete_monotonic',
                timing_verified=False, protocol=protocol)
    write_json(folder / 'metadata.json', info)
    return folder


def capture_trial(manager, folder, condition, trial, *, duration=3.0,
                  memory_mib=512, cue=None, on_save_progress=None):
    """Два потребителя независимых кадров; PNG записываются только после захвата."""
    if not 0.5 < duration <= 10 or memory_mib <= 0:
        raise ValueError('Некорректная длительность или лимит памяти')
    folder.mkdir(mode=0o700, exist_ok=False)
    records = {role: [] for role in ROLES}
    errors = []
    used_bytes = 0
    lock = threading.Lock()
    stop = threading.Event()
    start_ns = time.monotonic_ns()
    end_ns = start_ns + int(duration * 1e9)

    def collect(role):
        nonlocal used_bytes
        last = 0
        try:
            while not stop.is_set() and time.monotonic_ns() < end_ns:
                frame = manager.get_frame(role, after_sequence=last, timeout=0.1)
                if frame is None:
                    continue
                last = frame.sequence
                if not start_ns <= frame.timestamp_ns < end_ns:
                    continue
                with lock:
                    size = frame.image.nbytes
                    if used_bytes + size > memory_mib * 1024**2:
                        raise MemoryError('Лимит RAM записи исчерпан')
                    used_bytes += size
                    records[role].append(frame)
        except Exception as error:
            with lock:
                errors.append(str(error))
            stop.set()

    threads = [threading.Thread(target=collect, args=(role,)) for role in ROLES]
    for thread in threads:
        thread.start()
    cue_ns = None
    try:
        if not stop.wait(max(0, (start_ns + 500_000_000 - time.monotonic_ns()) / 1e9)):
            cue_ns = time.monotonic_ns()
            if cue is not None:
                cue()
        stop.wait(max(0, (end_ns - time.monotonic_ns()) / 1e9))
    finally:
        stop.set()
        for thread in threads:
            thread.join()
    stats = _save_frames(folder, records, duration, on_save_progress)
    info = dict(trial=trial, condition=condition, start_ns=start_ns, end_ns=end_ns,
                cue_ns=cue_ns, duration_seconds=duration, camera_stats=stats,
                captured_bytes=used_bytes, errors=errors,
                status='complete' if not errors and cue_ns is not None
                and all(records.values()) else 'incomplete')
    write_json(folder / 'trial.json', info)
    return info


def _save_frames(folder, records, duration, on_save_progress=None):
    """Сохраняет кадры после захвата и сообщает прогресс без влияния на данные."""
    stats = {}
    total = sum(len(frames) for frames in records.values())
    saved = 0
    callback = on_save_progress

    def notify():
        nonlocal callback
        if callback is not None:
            try:
                callback(saved, total)
            except Exception as error:
                # Сбой индикации не должен прерывать сохранение эксперимента.
                log_warning(f'Индикация сохранения недоступна: {error}')
                callback = None

    # Первый вызов происходит только после завершения потоков захвата.
    notify()
    for role, frames in records.items():
        target = folder / role
        target.mkdir(mode=0o700)
        with (target / 'frames.jsonl').open('w', encoding='utf-8') as stream:
            for frame in frames:
                filename = f'{frame.sequence:08d}.png'
                if not cv2.imwrite(str(target / filename), frame.image,
                                   [cv2.IMWRITE_PNG_COMPRESSION, 1]):
                    raise OSError('Не удалось сохранить кадр')
                stream.write(json.dumps(dict(sequence=frame.sequence,
                    timestamp_ns=frame.timestamp_ns, read_time_ms=frame.read_time_ms,
                    file=filename), allow_nan=False) + '\n')
                saved += 1
                notify()
        gaps = sum(max(0, b.sequence - a.sequence - 1)
                   for a, b in zip(frames, frames[1:]))
        stats[role] = dict(frames=len(frames), missing_between=gaps,
                           effective_fps=len(frames) / duration)
    return stats
