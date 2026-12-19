"""Управление замком: имитация или позиционный сервопривод MG90S."""

import logging
import math
import threading
import time
from typing import Optional

from utils.common.logger import log_info, log_error, log_warning


class LockController:
    """Состояние отражает команду приводу, а не показание датчика засова."""

    def __init__(self, config: Optional[dict] = None):
        self.config = config or {}
        settings = self.config.get('lock', {})
        if not isinstance(settings, dict):
            raise ValueError('lock должен быть словарём')
        self.mode = settings.get('mode', 'mock')
        if self.mode not in ('mock', 'servo'):
            raise ValueError('lock.mode: допустимы mock и servo')
        self.logger = logging.getLogger(__name__)
        self.is_locked = True if self.mode == 'mock' else None
        self._mutex = threading.Lock()
        self._servo = None
        self._factory = None
        self._closed = False
        self._settings = settings
        if self.mode == 'servo':
            self._validate_servo_settings()
        else:
            log_warning('Замок: режим имитации, физический привод не используется', logger=self.logger)

    def _number(self, name, default):
        value = self._settings.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f'lock.{name}: требуется конечное число')
        return float(value)

    def _validate_servo_settings(self):
        self.pin = self._settings.get('gpio_pin', 18)
        if type(self.pin) is not int or not 0 <= self.pin <= 27:
            raise ValueError('lock.gpio_pin: требуется BCM номер от 0 до 27')
        self.chip = self._settings.get('gpio_chip', 0)
        if type(self.chip) is not int or self.chip < 0:
            raise ValueError('lock.gpio_chip: требуется неотрицательное целое число')
        self.locked_angle = self._number('locked_angle', 0)
        self.unlocked_angle = self._number('unlocked_angle', 90)
        if not (0 <= self.locked_angle <= 180 and 0 <= self.unlocked_angle <= 180):
            raise ValueError('Углы сервопривода должны быть в диапазоне 0..180')
        if self.locked_angle == self.unlocked_angle:
            raise ValueError('Положения открытия и закрытия должны различаться')
        self.move_seconds = self._number('move_seconds', 0.7)
        if not 0 < self.move_seconds <= 5:
            raise ValueError('lock.move_seconds: допустим диапазон (0, 5]')
        self.min_pulse = self._number('min_pulse_width', 0.001)
        self.max_pulse = self._number('max_pulse_width', 0.002)
        if not 0 < self.min_pulse < self.max_pulse < 0.02:
            raise ValueError('Требуется 0 < min_pulse_width < max_pulse_width < 0.02')
        self.detach_after_move = self._settings.get('detach_after_move', False)
        if type(self.detach_after_move) is not bool:
            raise ValueError('lock.detach_after_move: требуется true или false')

    def _get_servo(self):
        if self._servo is None:
            # Явный backend исключает незаметный переход на другой GPIO-драйвер.
            from gpiozero import AngularServo
            from gpiozero.pins.lgpio import LGPIOFactory

            factory = LGPIOFactory(chip=self.chip)
            try:
                servo = AngularServo(
                    self.pin, min_angle=0, max_angle=180, initial_angle=None,
                    min_pulse_width=self.min_pulse,
                    max_pulse_width=self.max_pulse,
                    pin_factory=factory,
                )
            except Exception:
                factory.close()
                raise
            self._factory = factory
            self._servo = servo
        return self._servo

    def _move(self, locked):
        with self._mutex:
            if self._closed:
                return False
            try:
                if self.mode == 'servo':
                    # Любая частично выполненная команда оставляет состояние неизвестным.
                    self.is_locked = None
                    servo = self._get_servo()
                    servo.angle = self.locked_angle if locked else self.unlocked_angle
                    time.sleep(self.move_seconds)
                    if self.detach_after_move:
                        servo.detach()
                self.is_locked = locked
                action = 'закрытие' if locked else 'открытие'
                log_info(
                    f'Замок ({self.mode}): выполнена команда на {action}; '
                    'датчик положения отсутствует', logger=self.logger,
                )
                return True
            except Exception as error:
                self.is_locked = None
                log_error(f'Ошибка команды замку; положение неизвестно: {error}', logger=self.logger)
                return False

    def unlock(self) -> bool:
        return self._move(False)

    def lock(self) -> bool:
        return self._move(True)

    def is_unlocked(self) -> bool:
        return self.is_locked is False

    def close(self):
        """Освобождает GPIO. Перед вызовом владелец должен выполнить lock()."""
        with self._mutex:
            self._closed = True
            self.is_locked = None
            try:
                if self._servo is not None:
                    self._servo.close()
            finally:
                if self._factory is not None:
                    self._factory.close()


def initialize_lock_controller(config: Optional[dict] = None) -> LockController:
    return LockController(config)
