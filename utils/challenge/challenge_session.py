"""Диагностическая сессия заданий: измерения и видео только по согласию, без embeddings."""

import threading
import time
import uuid
import json
from datetime import datetime, timezone

from utils.capture.camera_manager import get_camera_manager
from utils.common.config_loader import load_config
from utils.device.display import DisplayState, NullDisplay
from utils.challenge.challenge_display import show_turn, show_processing, show_result
from utils.challenge.diagnostic_video import save_diagnostic_video
from utils.challenge.mediapipe_landmarks import scoped_video
from utils.challenge.challenge_response import ACTIVE_COMMANDS, COMMANDS, ChallengeFlow, challenge_settings, observe_face, validate_turn_method
from utils.common.maintenance import maintenance
from utils.challenge.buffered_challenge import BUFFERED_COMMANDS, capture_frames, analyze_frames
from utils.face.face_observations import ObservationRejected
from utils.capture.camera_manager import CameraUnavailableError
from utils.stereo.stereo_calibration import calibration_session, write_json
from utils.common.logger import log_info, log_error
from utils.common.timing import measure_time, record_duration
from utils.capture.video_capture import detect_faces
from utils.paths import PROJECT_ROOT


def diagnostic_settings(config, options=None):
    """Параметры только лабораторного режима; рабочая политика не изменяется."""
    settings = challenge_settings(config)
    if options is None:
        return settings
    if not isinstance(options, dict):
        raise ValueError('Некорректные параметры эксперимента')
    if set(options) - {'command', 'count', 'reading_seconds', 'capture_seconds', 'analyze_all_frames', 'processing_timeout', 'record_video', 'landmark_backend', 'turn_method'}:
        raise ValueError('Неизвестный параметр эксперимента')
    command = options.get('command', 'random')
    count = options.get('count', 1)
    reading = options.get('reading_seconds', 3.0)
    capture = options.get('capture_seconds', 4.0)
    all_frames = options.get('analyze_all_frames', True)
    processing = options.get('processing_timeout', 15.0)
    record_video = options.get('record_video', False)
    backend = options.get('landmark_backend', settings['landmark_backend'])
    if backend not in ('dlib', 'mediapipe'):
        raise ValueError('Неизвестная модель ключевых точек')
    method = options.get('turn_method', settings['turn_method'] if backend == settings['landmark_backend'] else 'yaw_ratio')
    if command not in ('random', *ACTIVE_COMMANDS):
        raise ValueError('Неизвестное задание')
    if type(count) is not int or not 1 <= count <= 3:
        raise ValueError('Число заданий должно быть от 1 до 3')
    if type(reading) not in (int, float) or not 0 <= reading <= 5:
        raise ValueError('Время ознакомления должно быть от 0 до 5 секунд')
    if type(capture) not in (int, float) or not 2 <= capture <= 8:
        raise ValueError('Время записи должно быть от 2 до 8 секунд')
    if type(record_video) is not bool:
        raise ValueError('Сохранение видео должно быть true или false')
    if type(all_frames) is not bool:
        raise ValueError('Режим анализа должен быть true или false')
    if type(processing) not in (int, float) or not 5 <= processing <= 30:
        raise ValueError('Время обработки должно быть от 5 до 30 секунд')
    settings.update(processing_mode='buffered', count=count, reading_seconds=reading,
                    capture_seconds=capture, diagnostic_command=command,
                    analyze_all_frames=all_frames, processing_timeout=processing,
                    record_video=record_video, landmark_backend=backend, turn_method=method,
                    action_timeout=max(settings['action_timeout'], capture + .5))
    validate_turn_method(settings)
    return settings


class ChallengeSession:
    def __init__(self):
        self.lock = threading.Lock()
        self.cancelled = threading.Event()
        self.worker = None
        self.session_id = None
        self.result = dict(stage='idle', access_granted=False, experimental=True)

    def status(self):
        with self.lock:
            result = dict(self.result)
            result['session_id'] = self.session_id
            return result

    def start(self, consent, preparation_mode=False, options=None):
        if type(preparation_mode) is not bool:
            raise ValueError('Режим подготовки должен быть true или false')
        if consent is not True:
            raise ValueError('Подтвердите согласие участника')
        settings = diagnostic_settings(load_config().get('challenge_response', {}), options)
        if settings['landmark_backend'] == 'mediapipe':
            from utils.challenge.mediapipe_landmarks import preload
            preload()
        # Тот же порядок блокировок, что у калибровки: сначала её lock
        if not calibration_session.lock.acquire(blocking=False):
            raise RuntimeError('Обслуживание камер занято')
        try:
            with self.lock:
                if self.worker is not None and self.worker.is_alive():
                    raise RuntimeError('Проверка уже запущена')
                if calibration_session.active or maintenance.requested.is_set():
                    raise RuntimeError('Сначала завершите калибровку')
                if maintenance.display is None or isinstance(maintenance.display, NullDisplay):
                    raise RuntimeError('Для заданий запустите монитор с работающим TFT-дисплеем')
                maintenance.begin()
                maintenance.challenge_running.set()
                self.cancelled.clear()
                self.session_id = uuid.uuid4().hex
                self.result = dict(stage='starting', access_granted=False, experimental=True,
                                   identity_continuity_checked=False)
                self.worker = threading.Thread(target=self._run, args=(settings, preparation_mode), name='challenge-session', daemon=True)
                try:
                    self.worker.start()
                except Exception:
                    maintenance.challenge_running.clear()
                    maintenance.requested.clear()
                    raise
        finally:
            calibration_session.lock.release()
        return self.status()

    def cancel(self, session_id):
        with self.lock:
            if not session_id or session_id != self.session_id:
                raise ValueError('Неизвестная сессия заданий')
            self.cancelled.set()
        return self.status()

    def _publish(self, flow, stage=None, remaining=None, progress=None):
        with self.lock:
            self.result = flow.snapshot(time.monotonic())
            self.result['landmark_backend'] = flow.settings['landmark_backend']
            if stage is not None:
                self.result['stage'] = stage
                self.result['remaining_seconds'] = remaining
                self.result['stage_progress'] = progress
                if stage in ('instruction', 'recording', 'processing', 'saving_video', 'task_passed'):
                    self.result['result'] = None
                    if flow.tasks:
                        self.result['command'] = flow.tasks[-1]['command']
            self.result['display_available'] = not isinstance(maintenance.display, NullDisplay)

    def _read_prompt(self, flow, display, seconds):
        """Отдельное окно ознакомления; кадры до сигнала не засчитываются."""
        command = BUFFERED_COMMANDS[flow.command]
        if self.cancelled.is_set():
            raise ObservationRejected('cancelled')
        if seconds > 0:
            shown = int(seconds + .999)
            display.show_state(DisplayState.CHALLENGE, command + f'\nСтарт через {shown} с')
        else:
            shown = None
        started = time.monotonic()
        while True:
            if self.cancelled.is_set():
                raise ObservationRejected('cancelled')
            remaining = max(0, started + seconds - time.monotonic())
            if remaining <= 0:
                break
            whole_seconds = int(remaining + .999)
            if whole_seconds != shown:
                display.show_state(DisplayState.CHALLENGE, command + f'\nСтарт через {whole_seconds} с')
                shown = whole_seconds
            self._publish(flow, 'instruction', round(remaining, 1))
            self.cancelled.wait(min(.2, remaining))
        flow.tasks[-1]['reading_seconds'] = time.monotonic() - started

    @scoped_video
    def _run(self, settings, preparation_mode=False):
        flow = ChallengeFlow(settings, preparation_mode=preparation_mode, verify_identity=False,
                             diagnostic_command=settings.get('diagnostic_command', 'random'))
        created_at = datetime.now(timezone.utc).isoformat()
        display = maintenance.display
        try:
            with maintenance.lock, measure_time('Случайные задания', summary=True):
                manager = get_camera_manager()
                manager.start()
                sequence = 0
                last_stage = None
                while not flow.finished:
                    if self.cancelled.is_set():
                        flow.fail('cancelled')
                        break
                    flow.check_timeout(time.monotonic())
                    if flow.finished:
                        break
                    if flow.stage != last_stage:
                        detail = 'Смотрите\nпрямо\nГлаза открыты' if flow.stage == 'baseline' else 'Вернитесь\nв исходное\nположение'
                        display.show_state(DisplayState.CHALLENGE, detail)
                        last_stage = flow.stage
                    with measure_time('Задания: свежий кадр'):
                        frame = manager.get_latest_frame('primary', timeout=0.5)
                        if frame is not None and frame.sequence <= sequence:
                            frame = manager.get_frame('primary', after_sequence=sequence, timeout=0.5)
                    if frame is None:
                        flow.fail('camera_unavailable')
                        break
                    now = time.monotonic()
                    age = now - frame.timestamp_ns / 1e9
                    gap = None if flow.last_timestamp is None else frame.timestamp_ns / 1e9 - flow.last_timestamp
                    flow.frame_timing = dict(sequence=frame.sequence, previous_sequence=sequence,
                        stage=flow.stage, command=flow.command,
                        age_before_processing_ms=age * 1000, frame_age_limit_ms=500,
                        observation_gap_ms=None if gap is None else gap * 1000,
                        observation_limit_ms=settings['max_gap_seconds'] * 1000,
                        age_after_processing_ms=None, processing_ms=None)
                    if frame.sequence <= sequence or not 0 <= age <= 0.5:
                        flow.frame_timing['failure'] = ('non_increasing_sequence' if frame.sequence <= sequence
                            else 'future_frame_timestamp' if age < 0 else 'frame_too_old_before_processing')
                        flow.fail('stale_frame')
                        break
                    sequence = frame.sequence
                    processing_started = time.perf_counter()
                    durations = {}
                    with measure_time('Задания: детекция и ключевые точки'):
                        try:
                            box = None
                            if settings['processing_mode'] == 'buffered':
                                with record_duration(durations, 'face_detection'):
                                    faces = detect_faces(frame.image)
                                if len(faces) != 1:
                                    raise ValueError('face_lost' if not faces else 'multiple_faces')
                                box = faces[0]
                            kwargs = ({'landmark_backend': settings['landmark_backend']}
                                      if settings['landmark_backend'] != 'dlib' else {})
                            observation = observe_face(frame.image, frame.timestamp_ns / 1e9, durations,
                                                       verify_identity=False, face_box=box, **kwargs)
                            flow.frame_timing['mesh_pose'] = getattr(observation, 'mesh_pose', None)
                            flow.frame_timing['head_pose'] = observation.head_pose
                            flow.frame_timing['left_ear'] = float(observation.left_eye)
                            flow.frame_timing['right_ear'] = float(observation.right_eye)
                        except ValueError as error:
                            if str(error) in ('face_lost', 'landmarks_not_detected'):
                                flow.missing_observation(str(error))
                                self._publish(flow)
                                self.cancelled.wait(0.1)
                                continue
                            raise
                        finally:
                            flow.frame_timing['stages_ms'] = {name: sum(values) for name, values in durations.items()}
                            flow.frame_timing['processing_ms'] = (time.perf_counter() - processing_started) * 1000
                            flow.frame_timing['age_after_processing_ms'] = (time.monotonic() - frame.timestamp_ns / 1e9) * 1000
                            log_info(f'Проверка заданий: сессия {self.session_id}, профиль кадра: '
                                     + json.dumps(flow.frame_timing, ensure_ascii=False))
                    flow.feed(observation, time.monotonic())
                    if flow.stage == 'prompt':
                        buffered = settings['processing_mode'] == 'buffered'
                        if buffered:
                            self._read_prompt(flow, display, settings.get('reading_seconds', 3.0))
                        if flow.tasks:
                            flow.tasks[-1]['prompt_started_s'] = flow.task_time(time.monotonic())
                        if buffered:
                            show_turn(display, flow.command, 25)
                        else:
                            display.show_state(DisplayState.CHALLENGE, COMMANDS[flow.command])
                        # Старые кадры до завершения вывода команды не засчитываются
                        flow.acknowledge_prompt(time.monotonic())
                        last_stage = 'action'
                        if settings['processing_mode'] == 'buffered':
                            started = flow.stage_started

                            duration = settings['capture_seconds']
                            command = flow.command

                            def check_capture():
                                if self.cancelled.is_set():
                                    raise ObservationRejected('cancelled')

                            def progress_callback(stage, draw, deadline):
                                # Первый PNG — 25%; остальные меняются только на границах.
                                shown = 25
                                def update(fraction):
                                    nonlocal shown
                                    step = min(100, max(25, int(fraction * 4) * 25))
                                    if step > shown:
                                        draw(step)
                                        shown = step
                                    self._publish(flow, stage, round(max(0, deadline-time.monotonic()), 1),
                                                  min(100, round(fraction*100)))
                                return update

                            flow.last_timestamp = None
                            self._publish(flow, 'recording', duration, 0)
                            frames = capture_frames(manager, started, duration, check_capture,
                                max_frames=240, max_bytes=192*1024*1024,
                                on_progress=progress_callback('recording',
                                    lambda step: show_turn(display, command, step), started+duration))
                            sequence = frames[-1].sequence
                            processing_timeout = settings.get('processing_timeout', 15.0)
                            processing_deadline = time.monotonic() + processing_timeout

                            def check_processing():
                                check_capture()
                                if time.monotonic() >= processing_deadline:
                                    raise ObservationRejected('processing_timeout')

                            show_processing(display, 25)
                            self._publish(flow, 'processing', processing_timeout, 0)
                            task = flow.tasks[-1]
                            annotations = {} if settings.get('record_video', False) else None
                            try:
                                analyze_frames(flow, frames, None, check_processing,
                                    analyze_all=settings.get('analyze_all_frames', True), record_trace=True,
                                    annotations=annotations,
                                    on_progress=progress_callback('processing',
                                        lambda step: show_processing(display, step), processing_deadline))
                            finally:
                                if annotations is not None:
                                    video_started = time.monotonic()
                                    self._publish(flow, 'saving_video')
                                    try:
                                        folder = PROJECT_ROOT / 'data' / 'challenge_checks'
                                        filename = f'{self.session_id}_task_{task["number"]}.avi'
                                        task['video'] = save_diagnostic_video(
                                            folder / filename, frames, annotations,
                                            task.get('frame_trace', []), started,
                                            landmark_backend=settings['landmark_backend'])
                                    except Exception as error:
                                        task['video'] = dict(status='error', reason='video_write_failed')
                                        log_error(f'Не удалось сохранить диагностическое видео: {type(error).__name__}: {error}')
                                    finally:
                                        task['video']['saving_seconds'] = time.monotonic()-video_started
                                del frames
                            if flow.tasks[-1]['result'] == 'PASS':
                                show_result(display, True)
                                self._publish(flow, 'task_passed')
                                self.cancelled.wait(.5)
                            last_stage = None
                    self._publish(flow)
                if self.cancelled.is_set():
                    flow.fail('cancelled')
        except ObservationRejected as error:
            flow.fail(str(error))
        except CameraUnavailableError:
            flow.fail('camera_unavailable')
        except ValueError as error:
            known = ('face_lost', 'multiple_faces', 'landmarks_not_detected',
                     'pose_not_measurable', 'pose_roi_changed', 'stale_frame')
            flow.fail(str(error) if str(error) in known else 'processing_error')
        except Exception as error:
            flow.fail('processing_error')
            log_error(f'Ошибка сессии заданий: {type(error).__name__}')
        finally:
            if flow.reason == 'stale_frame':
                log_info(f'Проверка заданий: сессия {self.session_id}, диагностика stale_frame: '
                         + json.dumps(flow.frame_timing, ensure_ascii=False))
            # Сброс дисплея выполняется до возвращения управления монитору
            try:
                if settings['processing_mode'] == 'buffered':
                    show_result(display, flow.stage == 'passed')
                else:
                    display.show_state(DisplayState.CHALLENGE,
                        'Задания\nвыполнены' if flow.stage == 'passed' else 'Проверка\nне пройдена')
                self.cancelled.wait(1)
                display.show_state(DisplayState.STANDBY)
            except Exception as error:
                log_error(f'Проверка заданий: не удалось восстановить TFT после заданий: {type(error).__name__}: {error}')
            report_available = False
            if self.session_id is not None:
                report = flow.snapshot(time.monotonic())
                report.update(version=5, session_id=self.session_id, created_at=created_at,
                              settings=dict(settings), timestamp_source='read_complete_monotonic',
                              pose_is_estimate=True, diagnostic_only=True,
                              pose_convention='degrees; object_to_camera; Rz(roll)*Ry(yaw)*Rx(pitch); X_right_Y_down_Z_forward',
                              timing_kind='sampled_threshold_crossings_not_true_motion_onset',
                              prompt_timestamp_source='display_call_completed_not_physical_display_measurement')
                try:
                    folder = PROJECT_ROOT / 'data' / 'challenge_checks'
                    folder.mkdir(parents=True, exist_ok=True)
                    write_json(folder / f'{self.session_id}.json', report)
                    report_available = True
                    log_info(f'Проверка заданий: сохранён отчёт {self.session_id}.json')
                except (OSError, ValueError) as error:
                    log_error(f'Проверка заданий: не удалось сохранить отчёт: {error}')
            self._publish(flow)
            with self.lock:
                self.result['report_available'] = report_available
            flow.anchor = None
            flow.neutral_samples.clear()
            with maintenance.lock:
                maintenance.challenge_running.clear()
                maintenance.requested.clear()
            log_info(f'Проверка заданий: сессия {self.session_id}, результат {flow.stage}, '
                     f'причина {flow.reason}, заданий {flow.completed}; '
                     'подмена участника не контролируется; замок не управляется')


challenge_session = ChallengeSession()
