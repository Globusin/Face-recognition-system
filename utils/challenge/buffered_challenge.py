"""Запись движения отдельно от детекции и анализа (только RAM)."""

import time
from dataclasses import dataclass

import cv2

from utils.capture.video_capture import detect_faces
from utils.face.face_observations import box_overlap, ObservationRejected
from utils.challenge.challenge_response import observe_face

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


def analyze_frames(flow, frames, initial_box, check, *, min_overlap=.25, clock=time.monotonic,
                   analyze_all=False, on_progress=None):
    """Проверяет движение и непрерывность ROI по записанным кадрам.
    
    Свежесть проверена при захвате. В автомат подаются времена захвата,
    а реальный дедлайн и живой трек проверяются отдельно через check().
    """
    task = flow.tasks[-1]
    task['captured_frames'] = len(frames)
    task['capture_seconds'] = frames[-1].timestamp - flow.stage_started
    selected = frames if analyze_all else list(sampled_frames(frames))
    task['selected_frames'] = len(selected)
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
            faces = detect_faces(frame.image)
            if len(faces) != 1:
                raise ObservationRejected('face_lost' if not faces else 'multiple_faces')
            box = faces[0]
            original = (box[0]/frame.scale_x, box[1]/frame.scale_y,
                        box[2]/frame.scale_x, box[3]/frame.scale_y)
            if previous is not None and box_overlap(previous, original) < min_overlap:
                raise ObservationRejected('track_changed')
            previous = original
            face = observe_face(frame.image, frame.timestamp, verify_identity=False, face_box=box)
            check()
            analyzed += 1
            if task['result'] is None and not flow.finished:
                flow.feed(face, frame.timestamp)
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
    except Exception:
        # Даже после обнаруженного возврата оставшиеся кадры не могут
        # содержать смену участника или потерю лица.
        if task['result'] == 'PASS':
            task['result'] = None
            flow.completed -= 1
        raise
    finally:
        task['analyzed_frames'] = analyzed
        task['processing_seconds'] = clock()-started
