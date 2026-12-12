import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np

from utils.challenge.buffered_challenge import capture_frames, analyze_frames, RecordedFrame
from utils.challenge.challenge_response import ChallengeFlow, FaceObservation, challenge_settings
from utils.face.face_observations import ObservationRejected


class BufferedTests(unittest.TestCase):
    def flow(self):
        flow = ChallengeFlow(challenge_settings({'count': 1, 'processing_mode': 'buffered'}),
                             now=0, verify_identity=False)
        with patch('utils.challenge.challenge_response.secrets.choice', return_value='TURN_LEFT'):
            for t in (0, .3, .7):
                flow.feed(FaceObservation(t, .3, .3, 0), t)
        flow.acknowledge_prompt(1)
        return flow

    def frames(self, yaws):
        return [RecordedFrame(i+1, 1+(i+1)*.1, yaw, 1, 1) for i,yaw in enumerate(yaws)]

    def analyze(self, flow, yaws, faces=None):
        with patch('utils.challenge.buffered_challenge.detect_faces',
                   side_effect=faces if faces is not None else [[(10,10,40,40)]]*len(yaws)), \
                patch('utils.challenge.buffered_challenge.observe_face',
                      side_effect=lambda image,t,**kw: FaceObservation(t,.3,.3,image)):
            analyze_frames(flow, self.frames(yaws), (10,10,40,40), lambda: None, clock=lambda: 10)

    def test_recorded_turn_and_return_is_accepted_after_processing(self):
        flow = self.flow()
        self.analyze(flow, [0,.4,.4,.4,.4,0,0])
        self.assertEqual(flow.stage, 'passed')
        self.assertEqual(flow.tasks[0]['captured_frames'], 7)
        self.assertEqual(flow.tasks[0]['finished_s'], 10)

    def test_wrong_direction_and_no_return_fail(self):
        for yaws in ([0,-.4,-.4,-.4,-.4,0,0], [0,.4,.4,.4,.4,.4,.4]):
            flow = self.flow()
            self.analyze(flow, yaws)
            self.assertEqual(flow.reason, 'action_not_completed')

    def test_second_face_after_return_invalidates_success(self):
        flow = self.flow()
        with self.assertRaisesRegex(ObservationRejected, 'multiple_faces'):
            self.analyze(flow, [0,.4,.4,.4,.4,0,0],
                         [[(10,10,40,40)]]*6 + [[(10,10,40,40),(60,10,40,40)]])
        self.assertEqual(flow.completed, 0)

    def test_all_frames_and_processing_progress(self):
        flow = self.flow()
        yaws = [0,.4,.4,.4,.4,0,0]
        frames = [RecordedFrame(i+1, 1+(i+1)*.067, yaw, 1, 1)
                  for i, yaw in enumerate(yaws+[0,0,0,0,0])]
        progress = []
        annotations = {}
        points = tuple((i, i) for i in range(68))
        with patch('utils.challenge.buffered_challenge.detect_faces', return_value=[(10,10,40,40)]) as detect, \
                patch('utils.challenge.buffered_challenge.observe_face',
                      side_effect=lambda image,t,**kw: FaceObservation(t,.3,.3,image,
                          head_pose={'status':'estimated', 'yaw_deg':12., 'pitch_deg':0., 'roll_deg':1.},
                          landmarks=points if kw.get('include_landmarks') else None)):
            analyze_frames(flow, frames, (10,10,40,40), lambda: None,
                           analyze_all=True, on_progress=progress.append, clock=lambda: 10, record_trace=True, annotations=annotations)
        self.assertEqual(detect.call_count, len(frames))
        self.assertEqual(flow.tasks[0]['analyzed_frames'], len(frames))
        self.assertEqual(progress[-1], 1.0)
        trace = flow.tasks[0]['frame_trace']
        self.assertEqual(len(trace), len(frames))
        self.assertAlmostEqual(trace[1]['yaw_delta'], .4)
        self.assertAlmostEqual(trace[1]['left_ear'], .3)
        self.assertAlmostEqual(trace[1]['right_ear'], .3)
        self.assertAlmostEqual(trace[1]['left_ear_ratio'], 1.0)
        self.assertEqual(trace[1]['head_pose']['yaw_deg'], 12.)
        self.assertEqual(len(annotations), len(frames))
        self.assertEqual(annotations[frames[0].sequence], points)
        self.assertNotIn('landmarks', trace[1])
        self.assertAlmostEqual(flow.tasks[0]['baseline_right_ear'], .3)
        self.assertTrue(trace[1]['active'])
        self.assertFalse(trace[-1]['active'])
        self.assertTrue(trace[-1]['neutral'])
        import json
        json.dumps(trace, allow_nan=False)

    def test_capture_is_independent_of_detection(self):
        now = [1.0]
        seq = [0]
        def get_frame(*args, **kwargs):
            now[0] += .1
            seq[0] += 1
            return SimpleNamespace(sequence=seq[0], timestamp_ns=round(now[0]*1e9),
                                   image=np.zeros((80,100,3), np.uint8))
        manager = SimpleNamespace(get_last_sequence=lambda role: 0, get_frame=get_frame)
        with patch('utils.challenge.buffered_challenge.detect_faces') as detect:
            frames = capture_frames(manager, 1, 1, lambda: None, clock=lambda: now[0])
        detect.assert_not_called()
        self.assertGreaterEqual(len(frames), 9)
