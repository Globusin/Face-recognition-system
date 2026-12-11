"""MediaPipe Face Landmarker для заданий; независимая модель, не извлекает embeddings."""
import hashlib
import math
import threading
from contextlib import contextmanager
from functools import wraps

import cv2
import numpy as np

from utils.paths import PROJECT_ROOT
from utils.common.timing import record_duration
from utils.face.head_pose import estimate_head_pose

MODEL_PATH = PROJECT_ROOT / 'data/models/face_landmarker_v1.task'
MODEL_SHA256 = '64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff'
POINT_COUNT = 478
# Порядок соответствует EAR: угол, две верхние точки, угол, две нижние.
# Названия left/right сохраняют порядок dlib (левый/правый на изображении).
LEFT_EYE = (33, 160, 158, 133, 153, 144)
RIGHT_EYE = (362, 385, 387, 263, 373, 380)
NOSE = 1
CHIN = 152
MOUTH = (61, 291)

_lock = threading.Lock()
_mp = None
_local = threading.local()


class LandmarkBackendUnavailable(RuntimeError):
    pass


def _create_detector(mp):
    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=str(MODEL_PATH)),
        running_mode=mp.tasks.vision.RunningMode.VIDEO,
        # YuNet проверяет число лиц на полном кадре перед каждым наблюдением.
        # Одна цель позволяет MediaPipe использовать сопровождение и сглаживание.
        num_faces=1, min_face_detection_confidence=.5,
        min_face_presence_confidence=.5, min_tracking_confidence=.5,
        output_facial_transformation_matrixes=True)
    return mp.tasks.vision.FaceLandmarker.create_from_options(options)


def preload():
    global _mp
    with _lock:
        if _mp is not None:
            return
        try:
            import mediapipe as mp
            if (not MODEL_PATH.is_file() or
                    hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest() != MODEL_SHA256):
                raise ValueError('Нет проверенной модели; запустите scripts/install_mediapipe.py')
            detector = _create_detector(mp)
            detector.close()
            _mp = mp
        except Exception as error:
            raise LandmarkBackendUnavailable(f'MediaPipe недоступен: {error}') from error


class VideoStream:
    def __init__(self):
        self.detector = None
        self.last_ms = None
        self.roi = None
        self.image_size = None

    def crop(self, rgb, location):
        height, width = rgb.shape[:2]
        top, right, bottom, left = location
        if self.roi is not None and self.image_size == (width, height):
            x1, y1, x2, y2 = self.roi
            if x1 <= left and top >= y1 and right <= x2 and bottom <= y2:
                return rgb[y1:y2, x1:x2], self.roi
        # Запас 60% с каждой стороны сохраняет лоб, подбородок и поворот.
        pad_x, pad_y = .6*(right-left), .6*(bottom-top)
        roi = (max(0, math.floor(left-pad_x)), max(0, math.floor(top-pad_y)),
               min(width, math.ceil(right+pad_x)), min(height, math.ceil(bottom+pad_y)))
        # При изменении системы координат старый внутренний трек непригоден.
        if self.roi is not None:
            self.close()
        self.roi, self.image_size = roi, (width, height)
        x1, y1, x2, y2 = roi
        return rgb[y1:y2, x1:x2], roi

    def close(self):
        if self.detector is not None:
            detector, self.detector = self.detector, None
            self.last_ms = None
            detector.close()

    def detect(self, rgb, timestamp):
        if not np.isfinite(timestamp):
            raise ValueError('stale_frame')
        stamp = int(round(timestamp*1000))
        if self.last_ms is not None and stamp <= self.last_ms:
            raise ValueError('stale_frame')
        # После паузы между заданиями не переносим устаревший трек.
        if self.last_ms is not None and stamp-self.last_ms > 1500:
            self.close()
        preload()
        try:
            if self.detector is None:
                self.detector = _create_detector(_mp)
            self.last_ms = stamp
            return self.detector.detect_for_video(_mp.Image(
                image_format=_mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)), stamp)
        except Exception as error:
            raise LandmarkBackendUnavailable(f'Ошибка MediaPipe: {error}') from error


@contextmanager
def video_stream():
    # Вложенный анализ буфера использует тот же поток и исходные времена кадров.
    previous = getattr(_local, 'stream', None)
    if previous is not None:
        yield previous
        return
    stream = VideoStream()
    _local.stream = stream
    try:
        yield stream
    finally:
        try:
            stream.close()
        finally:
            del _local.stream


def scoped_video(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with video_stream():
            return function(*args, **kwargs)
    return wrapped


def detect_mesh(rgb, timestamp):
    with video_stream() as stream:
        result = stream.detect(rgb, timestamp)
    if not result.face_landmarks:
        raise ValueError('face_lost')
    if len(result.face_landmarks) != 1:
        raise ValueError('multiple_faces')
    height, width = rgb.shape[:2]
    points = np.asarray([(p.x*width, p.y*height) for p in result.face_landmarks[0]],
                        dtype=np.float64)
    if points.shape != (POINT_COUNT, 2) or not np.isfinite(points).all():
        raise ValueError('landmarks_not_detected')
    matrices = result.facial_transformation_matrixes
    matrix = matrices[0] if len(matrices) == 1 else None
    return points, matrix


def mesh_geometry(points):
    from utils.challenge.challenge_response import eye_aspect_ratio
    left, right = points[list(LEFT_EYE)], points[list(RIGHT_EYE)]
    centers = sorted([left.mean(axis=0), right.mean(axis=0)], key=lambda p: p[0])
    distance = centers[1][0]-centers[0][0]
    if distance < 10:
        raise ValueError('landmarks_not_detected')
    yaw = float((points[NOSE, 0]-(centers[0][0]+centers[1][0])/2)/distance)
    corners = sorted(points[list(MOUTH)], key=lambda p: p[0])
    pose_points = np.asarray([points[NOSE], points[CHIN], *centers, *corners])
    return eye_aspect_ratio(left), eye_aspect_ratio(right), yaw, pose_points


def check_mesh_roi(points, location):
    # Проверяем соответствие найденного MediaPipe лица сопровождаемому ROI YuNet.
    top, right, bottom, left = location
    x1, y1 = points.min(axis=0)
    x2, y2 = points.max(axis=0)
    intersection = max(0., min(x2, right)-max(x1, left))*max(0., min(y2, bottom)-max(y1, top))
    union = (x2-x1)*(y2-y1)+(right-left)*(bottom-top)-intersection
    if union <= 0 or intersection/union < .25:
        raise ValueError('landmarks_not_detected')


def native_pose(matrix):
    # Оси нативной камеры MediaPipe: X вправо, Y вверх, Z к камере.
    # Rz(roll) Ry(yaw) Rx(pitch); положительный yaw — влево для участника.
    invalid = {'status': 'not_measurable', 'ground_truth': False}
    if matrix is None:
        return invalid
    try:
        value = np.asarray(matrix, dtype=float)
        if (value.shape != (4, 4) or not np.isfinite(value).all()
                or not np.allclose(value[3], [0,0,0,1], atol=1e-3)):
            return invalid
        # Удаляем возможный общий масштаб, но отклоняем отражение и сильное искажение.
        u, singular, vt = np.linalg.svd(value[:3, :3])
        if singular[-1] < 1e-6 or singular[0]/singular[-1] > 1.15:
            return invalid
        rotation = u @ vt
        if np.linalg.det(rotation) <= 0:
            return invalid
        horizontal = math.hypot(rotation[0,0], rotation[1,0])
        if horizontal < .02:
            return invalid
        yaw = math.degrees(math.atan2(-rotation[2,0], horizontal))
        pitch = math.degrees(math.atan2(rotation[2,1], rotation[2,2]))
        roll = math.degrees(math.atan2(rotation[1,0], rotation[0,0]))
        return dict(status='estimated', method='mediapipe_canonical_to_runtime',
                    matrix=value.tolist(), yaw_deg=yaw, pitch_deg=pitch, roll_deg=roll,
                    convention='Rz_Ry_Rx; X_right_Y_up_Z_toward_camera',
                    calibrated=False, ground_truth=False)
    except (ValueError, TypeError, np.linalg.LinAlgError):
        return invalid


def observe_mesh(image, timestamp, durations=None, *, verify_identity=True,
                 face_box=None, include_landmarks=False, include_solvepnp=True):
    from utils.challenge.challenge_response import FaceObservation, known_face_location
    from utils.capture.video_capture import detect_faces
    with record_duration(durations, 'image_preparation'):
        scale = min(1., 640/image.shape[1])
        resized = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    with record_duration(durations, 'face_detection'):
        if face_box is None:
            boxes = detect_faces(image)
            if len(boxes) != 1:
                raise ValueError('face_lost' if not boxes else 'multiple_faces')
            face_box = boxes[0]
        location = known_face_location(face_box, scale, rgb.shape[:2])
    with record_duration(durations, 'landmarks'):
        with video_stream() as stream:
            cropped, roi = stream.crop(rgb, location)
            points, matrix = detect_mesh(cropped, timestamp)
        # Все геометрические вычисления и наложение точек остаются в системе полного кадра.
        points = points + np.array(roi[:2], dtype=float)
        check_mesh_roi(points, location)
        left, right, yaw, pose_points = mesh_geometry(points)
    embedding = None
    if verify_identity:
        # Идентификация остаётся прежней, этот путь не заменяет embedding backend.
        import face_recognition
        with record_duration(durations, 'embedding'):
            encodings = face_recognition.face_encodings(rgb, known_face_locations=[location],
                                                        num_jitters=1, model='small')
        if len(encodings) != 1:
            raise ValueError('landmarks_not_detected')
        embedding = np.asarray(encodings[0])
    pose = None
    if include_solvepnp:
        with record_duration(durations, 'head_pose'):
            pose = estimate_head_pose(None, rgb.shape[1::-1], image_points=pose_points)
    with record_duration(durations, 'mesh_pose'):
        mesh_pose = native_pose(matrix)
        mesh_pose['running_mode'] = 'VIDEO'
        mesh_pose['roi_xyxy'] = list(roi)
        mesh_pose['image_size'] = list(rgb.shape[1::-1])
        mesh_pose['input_size'] = [roi[2]-roi[0], roi[3]-roi[1]]
    overlay = tuple((round(x/scale), round(y/scale)) for x,y in points) if include_landmarks else None
    return FaceObservation(timestamp, left, right, yaw, embedding, pose, overlay, mesh_pose)
