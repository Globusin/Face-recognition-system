"""Запись движения отдельно от детекции и анализа (только RAM)."""

import time
import math
from dataclasses import dataclass

import cv2

from utils.capture.video_capture import detect_faces
from utils.face.face_observations import box_overlap, ObservationRejected
from utils.challenge.challenge_response import observe_face
from utils.challenge.mediapipe_landmarks import scoped_video

BUFFERED_COMMANDS = {
    'TURN_LEFT': 'Поверните\nголову влево\nи обратно',
    'TURN_RIGHT': 'Поверните\nголову вправо\nи обратно',
    'BLINK': 'Моргните\nдвумя глазами',
}
MAX_FRAMES = 160
MAX_WIDTH = 640
ANALYSIS_INTERVAL = 1 / 12
MAX_CAPTURE_GAP = 0.25


@dataclass(frozen=True)
class RecordedFrame:
    sequence: int
    timestamp: float
    image: object
    scale_x: float
    scale_y: float


def capture_frames(manager, started, duration, check, *, clock=time.monotonic,
                   max_frames=MAX_FRAMES, max_bytes=None, on_progress=None):
    """Читает все новые кадры существующего потока камеры, не запускает модель."""
    end = started + duration
    frames = []
    buffered_bytes = 0
    sequence = manager.get_last_sequence('primary')
    while clock() < end:
        check()
        frame = manager.get_frame('primary', after_sequence=sequence,
                                  timeout=min(.1, max(0, end-clock())), latest=False)
        if frame is None:
            continue
        if frame.sequence <= sequence:
            raise ObservationRejected('stale_frame')
        sequence = frame.sequence
        stamp = frame.timestamp_ns / 1e9
        if stamp <= started:
            continue
        if stamp > end:
            break
        if (stamp > clock() or clock()-stamp > .5
                or (frames and (stamp <= frames[-1].timestamp
                                or frame.sequence != frames[-1].sequence+1))):
            raise ObservationRejected('stale_frame')
        if stamp - (frames[-1].timestamp if frames else started) > MAX_CAPTURE_GAP:
            raise ObservationRejected('capture_gap')
        if len(frames) >= max_frames:
            raise ObservationRejected('capture_overflow')
        h, w = frame.image.shape[:2]
        scale = min(1.0, MAX_WIDTH/max(w, h))
        width, height = max(1, round(w*scale)), max(1, round(h*scale))
        image = (cv2.resize(frame.image, (width, height), interpolation=cv2.INTER_AREA)
                 if (width, height) != (w, h) else frame.image.copy())
        buffered_bytes += image.nbytes
        if max_bytes is not None and buffered_bytes > max_bytes:
            raise ObservationRejected('capture_overflow')
        frames.append(RecordedFrame(sequence, stamp, image, width/w, height/h))
        if on_progress is not None:
            on_progress((stamp-started)/duration)
    check()
    if len(frames) < 3 or end-frames[-1].timestamp > MAX_CAPTURE_GAP:
        raise ObservationRejected('capture_gap')
    if on_progress is not None:
        on_progress(1.0)
    return frames


def sampled_frames(frames):
    """Ограничивает стоимость landmarks, сохраняя исходные времена и последний кадр."""
    last = None
    for frame in frames:
        if last is None or frame.timestamp-last >= ANALYSIS_INTERVAL or frame is frames[-1]:
            yield frame
            last = frame.timestamp


@scoped_video
def analyze_frames(flow, frames, initial_box, check, *, min_overlap=.25, clock=time.monotonic,
                   analyze_all=False, on_progress=None, record_trace=False, annotations=None):
    """Проверяет движение и непрерывность ROI по записанным кадрам.
    
    Свежесть проверена при захвате. В автомат подаются времена захвата,
    а реальный дедлайн и живой трек проверяются отдельно через check().
    """
    task = flow.tasks[-1]
    task['captured_frames'] = len(frames)
    task['capture_seconds'] = frames[-1].timestamp - flow.stage_started
    selected = frames if analyze_all else list(sampled_frames(frames))
    task['selected_frames'] = len(selected)
    backend = flow.settings.get('landmark_backend', 'dlib')
    backend_kwargs = {'landmark_backend': backend} if backend != 'dlib' else {}
    if flow.angular and not record_trace:
        backend_kwargs['include_solvepnp'] = False
    if record_trace:
        task['landmark_backend'] = backend
    trace = [] if record_trace else None
    if trace is not None:
        task['frame_trace'] = trace
        task['turn_ratio'] = flow.settings['turn_ratio']
        task['neutral_ratio'] = flow.settings['neutral_ratio']
        task['baseline_left_ear'] = float(flow.baseline[0])
        task['baseline_right_ear'] = float(flow.baseline[1])
        task['open_ratio'] = flow.settings['open_ratio']
        task['motion_unit'] = 'deg' if flow.angular else 'ratio'
    capture_start = flow.stage_started
    baseline = float(flow.baseline[2])
    started = clock()
    previous = initial_box
    analyzed = 0
    last_stamp = None
    try:
        for frame in selected:
            check()
            if last_stamp is not None and frame.timestamp-last_stamp > MAX_CAPTURE_GAP:
                raise ObservationRejected('capture_gap')
            last_stamp = frame.timestamp
            entry = None
            if trace is not None:
                entry = dict(sequence=frame.sequence, time_s=frame.timestamp-capture_start,
                             stage_before=flow.stage, yaw_ratio=None, yaw_delta=None,
                             left_ear=None, right_ear=None, left_ear_ratio=None,
                             right_ear_ratio=None, head_pose=None,
                             active=None, neutral=None, hold_seconds=None, error=None)
                trace.append(entry)
            detection_started = time.perf_counter()
            faces = detect_faces(frame.image)
            if entry is not None:
                entry['detection_ms'] = (time.perf_counter()-detection_started)*1000
                entry['face_count'] = len(faces)
            if len(faces) != 1:
                raise ObservationRejected('face_lost' if not faces else 'multiple_faces')
            box = faces[0]
            original = (box[0]/frame.scale_x, box[1]/frame.scale_y,
                        box[2]/frame.scale_x, box[3]/frame.scale_y)
            if previous is not None and box_overlap(previous, original) < min_overlap:
                raise ObservationRejected('track_changed')
            previous = original
            durations = {} if entry is not None else None
            if entry is None:
                face = observe_face(frame.image, frame.timestamp, verify_identity=False, face_box=box, **backend_kwargs)
            else:
                kwargs = {'include_landmarks': True} if annotations is not None else {}
                face = observe_face(frame.image, frame.timestamp, durations=durations,
                                    verify_identity=False, face_box=box, **kwargs, **backend_kwargs)
                if annotations is not None:
                    annotations[frame.sequence] = face.landmarks
                entry['stages_ms'] = {name: sum(values) for name, values in durations.items()}
                yaw = float(face.yaw)
                left = float(face.left_eye)
                right = float(face.right_eye)
                entry['head_pose'] = face.head_pose
                entry['landmark_backend'] = backend
                entry['mesh_pose'] = getattr(face, 'mesh_pose', None)
                if math.isfinite(left):
                    entry.update(left_ear=left, left_ear_ratio=left/float(flow.baseline[0]))
                if math.isfinite(right):
                    entry.update(right_ear=right, right_ear_ratio=right/float(flow.baseline[1]))
                if all(math.isfinite(v) for v in (yaw, left, right)):
                    entry.update(yaw_ratio=yaw, yaw_delta=yaw-baseline)
                    mesh = getattr(face, 'mesh_pose', None) or {}
                    entry['yaw_deg'] = mesh.get('yaw_deg')
                    entry['yaw_delta_deg'] = (mesh['yaw_deg']-flow.baseline_angle
                                              if flow.baseline_angle is not None and mesh.get('yaw_deg') is not None
                                              and flow.pose_roi(face) == flow.baseline_roi else None)
                    try:
                        value, delta, eyes_open, active, neutral = flow.motion_metrics(face, task['command'])
                    except ValueError as error:
                        raise ObservationRejected(str(error)) from error
                    entry.update(motion_value=value, motion_delta=delta, eyes_open=eyes_open,
                                 active=active, neutral=neutral)
            if flow.angular and entry is None:
                try:
                    flow.motion_metrics(face, task['command'])
                except ValueError as error:
                    raise ObservationRejected(str(error)) from error
            check()
            analyzed += 1
            if task['result'] is None and not flow.finished:
                flow.feed(face, frame.timestamp)
            if entry is not None:
                entry.update(stage_after=flow.stage, observation_status=flow.observation_status,
                             hold_seconds=None if flow.action_started is None else
                             max(0.0, frame.timestamp-flow.action_started))
            if flow.stage == 'failed':
                break
            if on_progress is not None:
                on_progress(analyzed/len(selected))
        check()
        if task['result'] != 'PASS' or flow.stage == 'failed':
            flow.fail(flow.reason or 'action_not_completed', clock())
        elif task['result'] == 'PASS':
            now = clock()
            task['finished_s'] = flow.task_time(now)
            task['total_seconds'] = task['finished_s']-task['generated_s']
            flow.stage_started = now
            flow.last_timestamp = None
    except Exception as error:
        if trace and trace[-1].get('stage_after') is None:
            trace[-1]['error'] = str(error) if isinstance(error, (ObservationRejected, ValueError)) else type(error).__name__
        # Даже после обнаруженного возврата оставшиеся кадры не могут
        # содержать смену участника или потерю лица.
        if task['result'] == 'PASS':
            task['result'] = None
            flow.completed -= 1
        raise
    finally:
        task['analyzed_frames'] = analyzed
        task['processing_seconds'] = clock()-started
        if record_trace and task['result'] != 'PASS':
            task['motion_status'] = ('threshold_not_crossed' if task['first_action_s'] is None else
                                     'turn_not_held' if task['confirmed_s'] is None else
                                     'return_not_detected' if task['returned_s'] is None else
                                     'interrupted')
