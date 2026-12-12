import unittest
from unittest.mock import Mock, patch

from utils.common.maintenance import MaintenanceMode
from utils.face.registration import RegistrationProgress
from utils.device.display import DisplayState
from src.monitor import safe_display_state


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.mode = MaintenanceMode()
        self.mode.display = Mock()
        self.progress = RegistrationProgress()
        self.patches = [
            patch('utils.face.registration.maintenance', self.mode),
            patch('src.monitor.maintenance', self.mode),
            patch('utils.face.registration.time.sleep'),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_countdown_and_monitor_cannot_overwrite_screen(self):
        with self.progress.paused():
            self.assertTrue(self.mode.requested.is_set())
            self.assertTrue(self.mode.registration_running.is_set())
            self.progress.countdown()
            self.assertEqual(self.progress.snapshot()['stage'], 'capture')
            calls = self.mode.display.show_state.call_args_list
            self.assertEqual([c.args[1] for c in calls],
                             ['Сейчас будет\nрегистрация', 'Смотрите прямо\n1',
                              'Смотрите прямо\n2', 'Смотрите прямо\n3', 'Фото!\nНе двигайтесь'])
            safe_display_state(self.mode.display, DisplayState.STANDBY)
            self.assertEqual(self.mode.display.show_state.call_count, 5)
            self.progress.processing()
            self.progress.finish(True)
        self.assertFalse(self.mode.requested.is_set())
        self.assertFalse(self.mode.registration_running.is_set())
        self.assertFalse(self.progress.snapshot()['active'])
        safe_display_state(self.mode.display, DisplayState.STANDBY)
        self.assertEqual(self.mode.display.show_state.call_args.args[0], DisplayState.STANDBY)

    def test_exception_restores_monitor(self):
        with self.assertRaises(RuntimeError):
            with self.progress.paused():
                raise RuntimeError('Ошибка БД')
        self.assertFalse(self.mode.requested.is_set())
        self.assertFalse(self.mode.registration_running.is_set())

    def test_existing_maintenance_not_cleared(self):
        self.mode.requested.set()
        with self.assertRaises(RuntimeError):
            with self.progress.paused():
                self.fail('Второй режим обслуживания запущен')
        self.assertTrue(self.mode.requested.is_set())

    def test_open_door_prevents_registration(self):
        self.mode.door_open.set()
        with self.assertRaises(RuntimeError):
            with self.progress.paused():
                self.fail('Регистрация при открытом замке')
        self.assertFalse(self.mode.requested.is_set())
        self.assertFalse(self.mode.registration_running.is_set())
