"""Вывод разных потоков не должен перемешивать команды SPI"""

import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from PIL import Image
import time
import unittest
from unittest.mock import Mock, patch

from utils.device.display import TFTDisplay, DisplayState


class DisplayTests(unittest.TestCase):
    def test_output_is_serialized_between_threads(self):
        driver = Mock(width=128, height=160)
        active = 0
        maximum = 0
        counter_lock = threading.Lock()

        def write(image):
            nonlocal active, maximum
            with counter_lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(.01)
            with counter_lock:
                active -= 1

        driver.image.side_effect = write
        display = TFTDisplay(driver)
        barrier = threading.Barrier(3)
        errors = []

        def output(action):
            try:
                barrier.wait(timeout=2)
                action()
            except Exception as error:
                errors.append(error)

        actions = [lambda: display.show_state(DisplayState.CHALLENGE, 'Смотрите прямо'),
                   lambda: display.show_text('Проверка'), display.clear]
        threads = [threading.Thread(target=output, args=(action,)) for action in actions]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(maximum, 1)
        self.assertEqual(driver.image.call_count, 3)

    def test_challenge_asset_is_displayed_without_caption(self):
        driver = Mock(width=128, height=160)
        display = TFTDisplay(driver)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'challenge'
            path.mkdir()
            Image.new('RGB', (128,160), (10,20,30)).save(path / 'turn_left_025.png')
            with patch('utils.device.display.DISPLAY_IMAGE_DIR', Path(folder)):
                display.show_challenge_image('turn_left_025.png', 'fallback')
                image = driver.image.call_args.args[0]
                self.assertEqual(image.getpixel((0,0)), (10,20,30))
                self.assertEqual(image.size, (128,160))
                display.show_challenge_image('turn_left_050.png', 'fallback')
                self.assertEqual(driver.image.call_args.args[0].size, (128,160))

    def test_driver_error_is_logged_and_lock_is_released(self):
        driver = Mock(width=128, height=160)
        display = TFTDisplay(driver)
        driver.image.side_effect = OSError('SPI недоступен')
        with patch('utils.device.display.log_error') as log:
            with self.assertRaises(OSError):
                display.show_state(DisplayState.CHALLENGE)
        self.assertIn('SPI недоступен', log.call_args.args[0])
        self.assertIsNone(display._last_state)
        driver.image.side_effect = None
        display.clear()


if __name__ == '__main__':
    unittest.main()
