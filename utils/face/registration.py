"""Регистрация из UI: единственный владелец паузы и экрана до завершения."""
import threading
import time
from contextlib import contextmanager

from utils.common.maintenance import maintenance
from utils.common.logger import log_info, log_warning
from utils.device.display import DisplayState
from utils.stereo.stereo_calibration import calibration_session


class RegistrationProgress:
    def __init__(self):
        self.lock = threading.Lock()
        self.status = {'active': False, 'stage': 'idle', 'message': ''}

    def snapshot(self):
        with self.lock:
            return dict(self.status)

    def publish(self, stage, message, detail):
        with self.lock:
            self.status = {'active': True, 'stage': stage, 'message': message}
        with maintenance.display_lock:
            if maintenance.display is not None:
                try:
                    maintenance.display.show_state(DisplayState.REGISTERING, detail)
                except Exception as error:
                    log_warning(f'Регистрация: ошибка TFT: {error}')
        log_info(f'Регистрация: {stage}')

    @contextmanager
    def paused(self):
        # Тот же порядок блокировок, что при запуске Challenge-Response.
        # Не захватываем maintenance.lock до begin(): монитор может держать
        # его, ожидая лицо, пока не увидит requested.
        if not calibration_session.lock.acquire(blocking=False):
            raise RuntimeError('Обслуживание камер занято')
        try:
            if calibration_session.active or maintenance.requested.is_set():
                raise RuntimeError('Другой режим обслуживания уже активен')
            maintenance.begin()
            with maintenance.display_lock:
                maintenance.registration_running.set()
        finally:
            calibration_session.lock.release()
        try:
            yield
        finally:
            # Освобождаем только свою паузу, в том числе при ошибке БД/камеры.
            with calibration_session.lock:
                with self.lock:
                    self.status = {'active': False, 'stage': 'idle', 'message': ''}
                with maintenance.display_lock:
                    maintenance.registration_running.clear()
                maintenance.end()
            log_info('Регистрация: мониторинг возобновлён')

    def countdown(self):
        self.publish('prepare', 'Сейчас будет регистрация. Смотрите прямо в камеру.',
                     'Сейчас будет\nрегистрация')
        time.sleep(2)
        for number in (1, 2, 3):
            self.publish('countdown', str(number), f'Смотрите прямо\n{number}')
            time.sleep(1)
        self.publish('capture', 'Фото! Не двигайтесь.', 'Фото!\nНе двигайтесь')

    def processing(self):
        self.publish('processing', 'Обработка фотографии…', 'Обработка')

    def finish(self, success):
        self.publish('success' if success else 'error',
                     'Регистрация завершена' if success else 'Регистрация не удалась',
                     'Успешно' if success else 'Не удалось')
        time.sleep(1)


registration_progress = RegistrationProgress()
