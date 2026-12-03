"""Установка модели SFace с проверкой SHA-256 по Git LFS OpenCV Zoo."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

URL = ('https://media.githubusercontent.com/media/opencv/opencv_zoo/main/'
       'models/face_recognition_sface/face_recognition_sface_2021dec.onnx')
SHA256 = '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'
SIZE = 38696353
TARGET = Path(__file__).resolve().parents[1] / 'data/models/face_recognition_sface_2021dec.onnx'


def main():
    if TARGET.is_file() and TARGET.stat().st_size == SIZE and hashlib.sha256(TARGET.read_bytes()).hexdigest() == SHA256:
        print(TARGET)
        return
    with urlopen(URL, timeout=60) as response:
        content = response.read(SIZE + 1)
    if len(content) != SIZE or hashlib.sha256(content).hexdigest() != SHA256:
        raise RuntimeError('Контрольная сумма модели SFace не совпадает')
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    temporary = TARGET.with_suffix('.tmp')
    temporary.write_bytes(content)
    temporary.replace(TARGET)
    print(TARGET)


if __name__ == '__main__':
    main()
