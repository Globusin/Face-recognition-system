"""Проверки драйвера без реального GPIO."""

import sys
import unittest
from unittest.mock import Mock, patch

from utils.access.lock_controller import LockController


class LockControllerTests(unittest.TestCase):
    def test_mock_needs_no_gpio(self):
        with patch.dict(sys.modules, {'gpiozero': None}):
            controller = LockController()
            self.assertTrue(controller.unlock())
            self.assertTrue(controller.is_unlocked())
            self.assertTrue(controller.lock())
            self.assertFalse(controller.is_unlocked())
            controller.close()
            self.assertFalse(controller.unlock())

    def test_invalid_settings_rejected_before_gpio(self):
        invalid = [
            {'mode': 'typo'}, {'mode': 'servo', 'gpio_pin': True},
            {'mode': 'servo', 'locked_angle': float('nan')},
            {'mode': 'servo', 'unlocked_angle': 181},
            {'mode': 'servo', 'unlocked_angle': 0},
            {'mode': 'servo', 'move_seconds': 0},
            {'mode': 'servo', 'detach_after_move': 'false'},
            {'mode': 'servo', 'min_pulse_width': 0.003},
        ]
        for settings in invalid:
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                LockController({'lock': settings})

    def test_missing_dependency_fails_without_mock_fallback(self):
        controller = LockController({'lock': {'mode': 'servo'}})
        with patch.dict(sys.modules, {'gpiozero': None}):
            self.assertFalse(controller.unlock())
        self.assertIsNone(controller.is_locked)
        self.assertFalse(controller.is_unlocked())

    def test_commands_and_resource_cleanup(self):
        gpiozero = Mock()
        pins = Mock()
        servo = gpiozero.AngularServo.return_value
        factory = pins.LGPIOFactory.return_value
        modules = {'gpiozero': gpiozero, 'gpiozero.pins.lgpio': pins}
        with patch.dict(sys.modules, modules), patch('utils.access.lock_controller.time.sleep'):
            controller = LockController({'lock': {'mode': 'servo'}})
            gpiozero.AngularServo.assert_not_called()
            self.assertIsNone(controller.is_locked)
            self.assertTrue(controller.unlock())
            self.assertEqual(servo.angle, 90)
            self.assertTrue(controller.lock())
            self.assertEqual(servo.angle, 0)
            servo.detach.assert_not_called()
            gpiozero.AngularServo.assert_called_once_with(
                18, min_angle=0, max_angle=180, initial_angle=None,
                min_pulse_width=0.001, max_pulse_width=0.002, pin_factory=factory,
            )
            controller.close()
            servo.close.assert_called_once()
            factory.close.assert_called_once()
            self.assertFalse(controller.lock())

    def test_partial_motion_failure_leaves_unknown_state_and_can_retry_lock(self):
        controller = LockController({'lock': {'mode': 'servo'}})
        controller._servo = Mock()
        with patch('utils.access.lock_controller.time.sleep', side_effect=OSError('PWM failure')):
            self.assertFalse(controller.unlock())
        self.assertIsNone(controller.is_locked)
        with patch('utils.access.lock_controller.time.sleep'):
            self.assertTrue(controller.lock())
        self.assertTrue(controller.is_locked)

    def test_optional_detach_failure_is_not_success(self):
        controller = LockController({'lock': {'mode': 'servo', 'detach_after_move': True}})
        controller._servo = Mock()
        controller._servo.detach.side_effect = OSError('detach failed')
        with patch('utils.access.lock_controller.time.sleep'):
            self.assertFalse(controller.lock())
        self.assertIsNone(controller.is_locked)

    def test_constructor_failure_releases_factory(self):
        gpiozero = Mock()
        gpiozero.AngularServo.side_effect = OSError('pin busy')
        pins = Mock()
        with patch.dict(sys.modules, {'gpiozero': gpiozero, 'gpiozero.pins.lgpio': pins}):
            controller = LockController({'lock': {'mode': 'servo'}})
            self.assertFalse(controller.unlock())
            pins.LGPIOFactory.return_value.close.assert_called_once()

    def test_close_releases_factory_even_when_servo_close_fails(self):
        controller = LockController({'lock': {'mode': 'servo'}})
        controller._servo = Mock()
        controller._factory = Mock()
        controller._servo.close.side_effect = OSError('close failed')
        with self.assertRaises(OSError):
            controller.close()
        controller._factory.close.assert_called_once()
        self.assertFalse(controller.unlock())


class ManualLockTestTests(unittest.TestCase):
    def run_manual(self, arguments, controller):
        from scripts import test_lock
        with patch.object(sys, 'argv', ['test_lock.py', *arguments]), \
                patch.object(test_lock, 'load_config', return_value={}), \
                patch.object(test_lock, 'initialize_lock_controller', return_value=controller), \
                patch.object(test_lock.time, 'sleep'), patch('builtins.print'):
            return test_lock.main()

    def test_no_motion_without_explicit_flag(self):
        controller = Mock(mode='servo')
        self.assertEqual(self.run_manual([], controller), 0)
        controller.unlock.assert_not_called()
        controller.lock.assert_not_called()
        controller.close.assert_called_once()

    def test_failed_unlock_still_attempts_lock_and_releases_gpio(self):
        controller = Mock(mode='servo')
        controller.unlock.return_value = False
        self.assertEqual(self.run_manual(['--actuate'], controller), 1)
        self.assertEqual(controller.lock.call_count, 2)
        controller.close.assert_called_once()

    def test_failed_final_lock_is_an_error(self):
        controller = Mock(mode='servo')
        controller.lock.side_effect = [True, False]
        self.assertEqual(self.run_manual(['--actuate'], controller), 1)
        controller.close.assert_called_once()
