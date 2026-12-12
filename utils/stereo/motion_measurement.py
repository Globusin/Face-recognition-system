"""Базовый офлайн-замер на исходных данных; никогда не разрешает доступ."""
import json
import time

import cv2

from utils.capture.frame_pairing import CameraFrame, FramePairer
from utils.stereo.motion_experiment import ROLES
from utils.stereo.motion_estimation import estimate_motion
from utils.stereo.stereo_calibration import load_calibration
from utils.stereo.stereo_liveness import rule_based_classifier, UNKNOWN
from utils.stereo.two_view_pad import extract_face_points, measure_face_geometry


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def recorded_pairs(streams, max_delta_ms):
    """Воспроизводим FIFO-сопоставление CameraManager по времени доставки."""
    pairer = FramePairer(max_delta_ms, buffer_size=8)
    frames = [CameraFrame(role, row['sequence'], row['timestamp_ns'], row)
              for role in ROLES for row in streams[role]]
    pairs = []
    for frame in sorted(frames, key=lambda f: f.timestamp_ns):
        pairer.add_frame(frame)
        while pairer.pairs:
            pairs.append(pairer.pairs.popleft())
    return pairs


def select_pairs(pairs, cue_ns, active_seconds, samples):
    """Фиксированные моменты активной фазы, без отбора по результату геометрии."""
    if samples < 1:
        raise ValueError('Нужно хотя бы одно измерение')
    used = set()
    for i in range(samples):
        target = cue_ns + int((i + 0.5) / samples * active_seconds * 1e9)
        candidates = [p for p in pairs if p.number not in used
                      and all(cue_ns <= f.timestamp_ns <= cue_ns + active_seconds * 1e9
                              for f in (p.primary, p.secondary))]
        pair = min(candidates, key=lambda p: abs(
            (p.primary.timestamp_ns+p.secondary.timestamp_ns)//2-target), default=None)
        if pair is not None and abs((pair.primary.timestamp_ns+pair.secondary.timestamp_ns)//2-target) <= 150_000_000:
            used.add(pair.number)
            yield target, pair
        else:
            yield target, None


def load_image(folder, role, row):
    image = cv2.imread(str(folder / role / row['file']))
    if image is None:
        raise ValueError('Кадр отсутствует или повреждён')
    return image


def measure_recorded(folder, pair, preceding, arrays, metadata):
    started = time.perf_counter()
    diagnostics = {}
    row = dict(pair_number=pair.number, delta_ms=pair.delta_ms,
               signed_delta_ms=(pair.primary.timestamp_ns-pair.secondary.timestamp_ns)/1e6,
               timestamps_ns={r: getattr(pair, r).timestamp_ns for r in ROLES},
               sequences={r: getattr(pair, r).sequence for r in ROLES},
               timing_verified=False, diagnostic_only=True, access_granted=False,
               status='not_measurable', decision=UNKNOWN)
    limits = dict(metadata['limits'], max_delta_ms=metadata['limits']['static_max_delta_ms'])
    points, speeds, timings = {}, {}, {}
    try:
        if pair.delta_ms > limits['max_delta_ms']:
            raise ValueError('Превышен статический предел рассогласования')
        for role in ROLES:
            frame = getattr(pair, role)
            image = load_image(folder, role, frame.image)
            if list(image.shape[1::-1]) != metadata['image_size']:
                raise ValueError('Размер кадров не соответствует калибровке')
            tick = time.perf_counter()
            points[role] = extract_face_points(image)
            timings[role+'_landmarks_ms'] = (time.perf_counter()-tick)*1000
            previous = preceding[role].get(frame.sequence)
            if previous is not None:
                tick = time.perf_counter()
                try:
                    speeds[role] = estimate_motion(load_image(folder, role, previous),
                        image, points[role], (frame.timestamp_ns-previous['timestamp_ns'])/1e9)
                except (ValueError, cv2.error):
                    speeds[role] = None
                timings[role+'_motion_ms'] = (time.perf_counter()-tick)*1000
        tick = time.perf_counter()
        metrics = measure_face_geometry(points['primary'], points['secondary'],
                                        arrays, limits, diagnostics, record_points=True)
        timings['geometry_ms'] = (time.perf_counter()-tick)*1000
        row.update(status='measured', metrics=metrics)
    except (ValueError, RuntimeError, ImportError, cv2.error) as error:
        row['reason'] = str(error)
    decision, reason, features = rule_based_classifier(row, metadata['classifier'], 'validated')
    row.update(decision=decision, reason=reason, features=features,
               diagnostics=diagnostics, raw_points={r:p.tolist() for r,p in points.items()},
               motion=speeds, timings=timings,
               elapsed_seconds=time.perf_counter()-started)
    return row


def measure_experiment(folder, samples=5):
    metadata = read_json(folder / 'metadata.json')
    calibration, arrays = load_calibration(folder / 'calibration', metadata['cameras'],
                                            mounting_confirmed=True)
    if (calibration['units'] != 'mm' or calibration['validation']['fingerprint']
            != metadata['calibration_fingerprint']):
        raise ValueError('Калибровка эксперимента изменена')
    output = folder / 'measurements.jsonl'
    temporary = output.with_suffix('.tmp')
    with temporary.open('w', encoding='utf-8') as stream:
        for index, condition in enumerate(metadata['protocol']['schedule'], 1):
            trial_folder = folder / f'{index:04d}'
            base = dict(experiment_id=metadata['experiment_id'], trial=index,
                        condition=condition, timing_verified=False,
                        diagnostic_only=True, access_granted=False)
            try:
                trial = read_json(trial_folder / 'trial.json')
                if trial['status'] != 'complete':
                    raise ValueError('Запись неполная')
                streams = {r: [json.loads(line) for line in
                           (trial_folder / r / 'frames.jsonl').read_text(encoding='utf-8').splitlines()]
                           for r in ROLES}
                preceding = {r: {b['sequence']: a for a,b in zip(streams[r],streams[r][1:])}
                             for r in ROLES}
                pairs = recorded_pairs(streams, metadata['pair_max_delta_ms'])
                active = metadata['protocol']['conditions'][condition][1]
                selections = list(select_pairs(pairs, trial['cue_ns'], active, samples))
            except (OSError, ValueError, KeyError) as error:
                selections = [(None,None)]*samples
                trial_error = str(error)
            else:
                trial_error = None
            for sample, (target, pair) in enumerate(selections, 1):
                row = dict(base, sample=sample, target_ns=target)
                if pair is None:
                    row.update(decision=UNKNOWN, status='not_measurable',
                               reason=trial_error or 'Нет пары около заданного момента')
                else:
                    row.update(measure_recorded(trial_folder, pair, preceding, arrays, metadata))
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n')
            stream.flush()
            print(f'Обработано испытание {index}', flush=True)
    temporary.replace(output)
    return output
