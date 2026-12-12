"""SFace OpenCV Zoo (2021dec), один экземпляр на процесс."""
import hashlib
import threading
import cv2
import numpy as np
from utils.paths import PROJECT_ROOT
from utils.capture.yunet_detector import YuNetDetector
from utils.common.timing import measure_time

MODEL_PATH = PROJECT_ROOT / 'data/models/face_recognition_sface_2021dec.onnx'
MODEL_SHA256 = '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'
MODEL_SIZE = 38696353


def embedding_backend(config):
    backend = config.get('embedding_model', {}).get('backend', 'dlib')
    if backend not in ('dlib', 'sface'):
        raise ValueError(f'Неизвестная модель эмбеддингов: {backend}')
    return backend


def iou(a, b):
    x, y, w, h = a
    X, Y, W, H = b
    intersection = max(0, min(x+w, X+W)-max(x, X))*max(0, min(y+h, Y+H)-max(y, Y))
    union = w*h + W*H - intersection
    return intersection / union if union > 0 else 0


class SFaceEncoder:
    def __init__(self, detector_settings):
        self.detector = YuNetDetector(detector_settings)
        self.lock = threading.Lock()
        self.model = None

    def preload(self):
        with self.lock:
            if self.model is None:
                if not MODEL_PATH.is_file():
                    raise RuntimeError('Нет модели SFace. Запустите scripts/install_sface.py')
                if (MODEL_PATH.stat().st_size != MODEL_SIZE or
                        hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest() != MODEL_SHA256):
                    raise RuntimeError('Контрольная сумма модели SFace не совпадает')
                self.model = cv2.FaceRecognizerSF.create(str(MODEL_PATH), '')

    def encode(self, frame, expected_box=None):
        """BGR, единственное лицо; повторная детекция даёт 5 точек для alignCrop."""
        self.preload()
        with measure_time('SFace: ключевые точки YuNet'):
            rows = self.detector.detect_rows(frame)
        if len(rows) != 1:
            return None
        row = rows[0]
        if expected_box is not None and iou(row[:4], expected_box) < .3:
            return None
        with self.lock:
            with measure_time('SFace: выравнивание'):
                aligned = self.model.alignCrop(frame, row)
            with measure_time('SFace: вычисление эмбеддинга'):
                vector = np.asarray(self.model.feature(aligned), dtype=np.float32).reshape(-1).copy()
        if vector.shape != (128,) or not np.isfinite(vector).all():
            return None
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm <= 1e-8:
            return None
        return [vector / norm]
