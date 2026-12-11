import unittest
from unittest.mock import patch

from utils.challenge.challenge_session import diagnostic_settings
from utils.challenge.challenge_response import ChallengeFlow, FaceObservation, challenge_settings


class DiagnosticSettingsTests(unittest.TestCase):
    def test_monitor_buffered_timing_is_configurable_and_validated(self):
        settings = challenge_settings({'reading_seconds': 2, 'processing_timeout': 25})
        self.assertEqual(settings['reading_seconds'], 2)
        self.assertEqual(settings['processing_timeout'], 25)
        for values in ({'reading_seconds': -1}, {'reading_seconds': True},
                       {'reading_seconds': float('nan')}, {'processing_timeout': 0},
                       {'processing_timeout': 31}, {'processing_timeout': True}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                challenge_settings(values)

    def test_options_are_local(self):
        config = {'count': 3, 'processing_mode': 'realtime'}
        settings = diagnostic_settings(config, {'command': 'TURN_LEFT', 'count': 1})
        self.assertEqual(settings['processing_mode'], 'buffered')
        self.assertEqual(settings['count'], 1)
        self.assertEqual(settings['reading_seconds'], 3)
        self.assertFalse(settings['record_video'])
        self.assertTrue(diagnostic_settings({}, {'record_video': True})['record_video'])
        self.assertEqual(challenge_settings(config)['count'], 3)
        self.assertEqual(config['processing_mode'], 'realtime')

    def test_fixed_command_not_available_for_authentication(self):
        settings = challenge_settings({})
        with self.assertRaises(ValueError):
            ChallengeFlow(settings, diagnostic_command='TURN_LEFT')
        flow = ChallengeFlow(settings, now=0, verify_identity=False,
                             diagnostic_command='TURN_LEFT')
        with patch('utils.challenge.challenge_response.secrets.choice') as choose:
            for t in (0, .3, .7):
                flow.feed(FaceObservation(t, .3, .3, 0), t)
        self.assertEqual(flow.command, 'TURN_LEFT')
        choose.assert_not_called()

    def test_independent_limits_and_full_analysis(self):
        settings = diagnostic_settings({'action_timeout': 3}, {'capture_seconds': 8,
                                        'processing_timeout': 20, 'analyze_all_frames': True})
        self.assertEqual(settings['capture_seconds'], 8)
        self.assertEqual(settings['processing_timeout'], 20)
        self.assertGreater(settings['action_timeout'], settings['capture_seconds'])
        self.assertTrue(settings['analyze_all_frames'])

    def test_landmark_backend_can_be_selected_only_for_this_experiment(self):
        config = {'landmark_backend': 'dlib'}
        self.assertEqual(diagnostic_settings(config, {'landmark_backend': 'mediapipe'})['landmark_backend'],
                         'mediapipe')
        self.assertEqual(challenge_settings(config)['landmark_backend'], 'dlib')
        self.assertEqual(challenge_settings({'landmark_backend':'mediapipe'})['landmark_backend'],
                         'mediapipe')
        with self.assertRaises(ValueError):
            challenge_settings({'landmark_backend': 'unknown'})
        with self.assertRaises(ValueError):
            diagnostic_settings(config, {'landmark_backend': 'unknown'})

    def test_angle_method_requires_mediapipe(self):
        with self.assertRaises(ValueError):
            challenge_settings({'turn_method':'mediapipe_angle'})
        with self.assertRaises(ValueError):
            diagnostic_settings({}, {'turn_method':'mediapipe_angle'})
        self.assertEqual(diagnostic_settings({}, {'landmark_backend':'mediapipe','turn_method':'mediapipe_angle'})['turn_method'],
                         'mediapipe_angle')
        with self.assertRaises(ValueError):
            challenge_settings({'landmark_backend':'mediapipe','turn_method':'mediapipe_angle',
                                'turn_angle_deg':5, 'neutral_angle_deg':10})

    def test_invalid_options(self):
        for options in ({'command':'BLINK'}, {'count':True}, {'reading_seconds':-1},
                        {'capture_seconds':100}, {'turn_ratio':0}, {'analyze_all_frames':1},
                        {'processing_timeout':0}, {'record_video':1}, []):
            with self.subTest(options=options), self.assertRaises(ValueError):
                diagnostic_settings({}, options)
