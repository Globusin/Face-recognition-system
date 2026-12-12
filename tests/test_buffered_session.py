"""Общий сценарий: временные бюджеты, TFT и отмена без оборудования."""

import unittest
from unittest.mock import Mock, patch

from utils.challenge.buffered_challenge import RecordedFrame, BUFFERED_COMMANDS
from utils.challenge.buffered_session import ChallengeDisplayError, run_buffered_task
from utils.challenge.challenge_response import ChallengeFlow, FaceObservation, challenge_settings
from utils.face.face_observations import ObservationRejected


class BufferedSessionTests(unittest.TestCase):
    def setUp(self):
        self.now = .7
        self.display = Mock()
        self.progress = []
        self.saved = Mock()
        self.settings = challenge_settings({'count': 1, 'processing_mode': 'buffered'})
        self.flow = ChallengeFlow(self.settings, now=0, verify_identity=False)
        with patch('utils.challenge.challenge_response.secrets.choice', return_value='TURN_LEFT'):
            for timestamp in (0, .3, .7):
                self.flow.feed(FaceObservation(timestamp, .3, .3, 0), timestamp)
        self.assertEqual(self.flow.stage, 'prompt')

    def clock(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds

    def capture(self, manager, started, duration, check, **kwargs):
        # Отсчёт должен закончиться до начала записи и запуска action_timeout.
        self.assertAlmostEqual(started, .7 + self.settings['reading_seconds'])
        self.assertEqual(self.flow.stage, 'action')
        frames = [RecordedFrame(i + 1, started + (i + 1) * .1, yaw, 1, 1)
                  for i, yaw in enumerate([0, .4, .4, .4, .4, 0, 0])]
        self.now = started + duration
        check()
        kwargs['on_progress'](1)
        return frames

    def run_task(self, *, check=lambda: None, frame_seconds=.9):
        def observe(image, timestamp, **kwargs):
            self.now += frame_seconds
            return FaceObservation(timestamp, .3, .3, image)

        with patch('utils.challenge.buffered_session.capture_frames', side_effect=self.capture), \
                patch('utils.challenge.buffered_challenge.detect_faces', return_value=[(10, 10, 40, 40)]), \
                patch('utils.challenge.buffered_challenge.observe_face', side_effect=observe):
            return run_buffered_task(
                self.flow, Mock(), self.display, check,
                lambda *args: self.progress.append(args), clock=self.clock, wait=self.wait,
                on_analysis_finished=self.saved,
            )

    def test_analysis_has_own_budget_and_same_tft_sequence(self):
        self.assertEqual(self.run_task(), 7)
        self.assertEqual(self.flow.stage, 'passed')
        self.assertGreater(self.now, 3.7 + self.settings['action_timeout'])
        self.assertAlmostEqual(self.flow.tasks[0]['reading_seconds'], 3)
        shown = [call.args[1] for call in self.display.show_state.call_args_list]
        self.assertEqual(shown, [BUFFERED_COMMANDS['TURN_LEFT'] + f'\nСтарт через {n} с'
                                 for n in (3, 2, 1)])
        images = [call.args[0] for call in self.display.show_challenge_image.call_args_list]
        self.assertIn('turn_left_025.png', images)
        self.assertIn('turn_left_100.png', images)
        self.assertIn('processing_025.png', images)
        self.assertIn('processing_100.png', images)
        self.assertEqual(images[-1], 'challenge_success.png')
        stages = [row[0] for row in self.progress]
        self.assertLess(stages.index('instruction'), stages.index('recording'))
        self.assertLess(stages.index('recording'), stages.index('processing'))
        self.assertEqual(stages[-1], 'task_passed')

    def test_processing_timeout_is_separate_from_action_timeout(self):
        self.settings['processing_timeout'] = 5
        with self.assertRaisesRegex(ObservationRejected, '^processing_timeout$'):
            self.run_task(frame_seconds=1)
        self.saved.assert_called_once()  # Частичные данные доступны диагностике.
        self.assertNotEqual(self.flow.tasks[-1]['result'], 'PASS')

    def test_slow_capture_cannot_use_processing_budget(self):
        def capture(manager, started, duration, check, **kwargs):
            self.now = started + self.settings['action_timeout']
            check()
        with patch.object(self, 'capture', side_effect=capture):
            with self.assertRaisesRegex(ObservationRejected, '^action_timeout$'):
                self.run_task()
        self.saved.assert_not_called()

    def test_zero_reading_time_starts_recording_without_countdown(self):
        self.settings['reading_seconds'] = 0
        self.run_task()
        self.display.show_state.assert_not_called()
        self.assertEqual(self.flow.tasks[0]['reading_seconds'], 0)

    def test_global_session_deadline_still_limits_analysis(self):
        def check():
            if self.now >= 8:
                raise ObservationRejected('session_timeout')
        with self.assertRaisesRegex(ObservationRejected, '^session_timeout$'):
            self.run_task(check=check)
        self.saved.assert_called_once()

    def test_face_loss_during_analysis_is_not_ignored(self):
        def check():
            if self.now >= 8:
                raise ObservationRejected('face_lost')
        with self.assertRaisesRegex(ObservationRejected, '^face_lost$'):
            self.run_task(check=check)

    def test_cancellation_during_countdown_prevents_recording(self):
        def check():
            if self.now >= 1:
                raise ObservationRejected('cancelled')
        with self.assertRaisesRegex(ObservationRejected, '^cancelled$'):
            self.run_task(check=check)
        self.assertNotIn('recording', [row[0] for row in self.progress])
        self.saved.assert_not_called()

    def test_tft_failure_prevents_recording(self):
        self.display.show_state.side_effect = RuntimeError('SPI unavailable')
        with self.assertRaises(ChallengeDisplayError):
            self.run_task()
        self.assertEqual(self.flow.stage, 'prompt')
        self.saved.assert_not_called()
