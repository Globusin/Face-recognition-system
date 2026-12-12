"""Установка фиксированной модели MediaPipe (пакет Python устанавливается отдельно)."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

URL = 'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task'
SHA256 = '64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff'
SIZE = 3758596
TARGET = Path(__file__).resolve().parents[1] / 'data/models/face_landmarker_v1.task'


def main():
    if not TARGET.is_file() or hashlib.sha256(TARGET.read_bytes()).hexdigest() != SHA256:
        with urlopen(URL, timeout=60) as response:
            content = response.read(SIZE+1)
        if len(content) != SIZE or hashlib.sha256(content).hexdigest() != SHA256:
            raise RuntimeError('Контрольная сумма модели MediaPipe не совпадает')
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        temporary = TARGET.with_suffix('.tmp')
        temporary.write_bytes(content)
        temporary.replace(TARGET)
    import sys
    sys.path.insert(0, str(TARGET.parents[2]))
    from utils.challenge.mediapipe_landmarks import preload
    preload()
    print(f'MediaPipe Face Landmarker: {TARGET}')


if __name__ == '__main__':
    main()
