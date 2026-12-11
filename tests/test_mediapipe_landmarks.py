import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace
import json

import numpy as np

from utils.challenge.challenge_response import observe_face, challenge_settings, ChallengeFlow, FaceObservation
from utils.challenge.mediapipe_landmarks import (
    LEFT_EYE, RIGHT_EYE, NOSE, CHIN, MOUTH, mesh_geometry, check_mesh_roi,
    native_pose, detect_mesh, LandmarkBackendUnavailable, VideoStream, video_stream,
)
from utils.challenge.buffered_challenge import analyze_frames, RecordedFrame


def sample_mesh(nose_x=100):
    points = np.tile([100., 90.], (478, 1))
    eye = np.array([[60,70],[65,66],[75,66],[80,70],[75,74],[65,74]], float)
    points[list(LEFT_EYE)] = eye
    points[list(RIGHT_EYE)] = eye + [60,0]
    points[NOSE] = [nose_x,90]
    points[CHIN] = [100,145]
    points[list(MOUTH)] = [[80,115],[120,115]]
    points[10] = [100,40]
    points[234] = [45,90]
    points[454] = [155,90]
    return points


class MediaPipeTests(unittest.TestCase):
    def test_native_angles_and_invalid_matrix(self):
        for angle in (-40, 0, 40):
            theta = np.deg2rad(angle)
            matrix = np.eye(4)
            matrix[:3,:3] = 1.02*np.array([[np.cos(theta),0,np.sin(theta)],
                                          [0,1,0],[-np.sin(theta),0,np.cos(theta)]])
            result = native_pose(matrix)
            self.assertAlmostEqual(result['yaw_deg'], angle)
            self.assertAlmostEqual(result['pitch_deg'], 0)
            self.assertAlmostEqual(result['roll_deg'], 0)
        matrix = np.eye(4)
        matrix[0,0] = -1
        self.assertEqual(native_pose(matrix)['status'], 'not_measurable')

    def test_angle_method_both_directions_and_wrong_direction(self):
        for command, direction in [('TURN_LEFT',1),('TURN_RIGHT',-1)]:
            for correct in (True, False):
                flow = ChallengeFlow(challenge_settings({'count':1,'landmark_backend':'mediapipe',
                                      'turn_method':'mediapipe_angle'}), now=0,
                                      verify_identity=False, diagnostic_command=command)
                def feed(t, angle):
                    pose = dict(status='estimated', yaw_deg=angle, roi_xyxy=[0,0,200,180], image_size=[200,180])
                    flow.feed(FaceObservation(t,.3,.3,0.,mesh_pose=pose),t)
                for stamp in (0,.3,.7):
                    feed(stamp, 5.)
                flow.acknowledge_prompt(1.)
                for stamp in (1.1,1.2,1.3,1.4,1.5):
                    feed(stamp, 5+direction*(30 if correct else -30))
                feed(1.6, 5.)
                self.assertEqual(flow.stage, 'passed' if correct else 'action')

    def test_angle_method_rejects_changed_roi_and_missing_pose(self):
        for changed in (True, False):
            flow = ChallengeFlow(challenge_settings({'count':1,'landmark_backend':'mediapipe',
                                  'turn_method':'mediapipe_angle'}), now=0,
                                  verify_identity=False, diagnostic_command='TURN_LEFT')
            for stamp in (0,.3,.7):
                flow.feed(FaceObservation(stamp,.3,.3,0.,mesh_pose=dict(
                    status='estimated',yaw_deg=0,roi_xyxy=[0,0,200,180],image_size=[200,180])),stamp)
            flow.acknowledge_prompt(1.)
            pose = dict(status='estimated',yaw_deg=30,roi_xyxy=[1,0,200,180],image_size=[200,180]) if changed else None
            flow.feed(FaceObservation(1.1,.3,.3,0.,mesh_pose=pose),1.1)
            self.assertEqual(flow.reason, 'pose_roi_changed' if changed else 'pose_not_measurable')

    def test_ratio_mode_still_records_native_baseline(self):
        flow = ChallengeFlow(challenge_settings({'count':1,'landmark_backend':'mediapipe'}),
                             now=0, verify_identity=False, diagnostic_command='TURN_LEFT')
        for stamp, angle in ((0,3.),(.3,4.),(.7,5.)):
            flow.feed(FaceObservation(stamp,.3,.3,0.,mesh_pose=dict(
                status='estimated',yaw_deg=angle,roi_xyxy=[0,0,200,180],image_size=[200,180])),stamp)
        self.assertEqual(flow.baseline_angle, 4.)
        self.assertEqual(flow.tasks[0]['baseline_yaw_deg'], 4.)
        self.assertFalse(flow.angular)

    def test_geometry_and_direction(self):
        left, right, yaw, pose = mesh_geometry(sample_mesh(100))
        self.assertAlmostEqual(left, .4)
        self.assertAlmostEqual(right, .4)
        self.assertAlmostEqual(yaw, 0)
        self.assertAlmostEqual(mesh_geometry(sample_mesh(118))[2], .3)
        self.assertAlmostEqual(mesh_geometry(sample_mesh(82))[2], -.3)
        self.assertEqual(pose.shape, (6,2))

    def test_roi_mismatch_rejected(self):
        check_mesh_roi(sample_mesh(), (30,160,150,40))
        with self.assertRaisesRegex(ValueError, 'landmarks_not_detected'):
            check_mesh_roi(sample_mesh(), (0,20,20,0))

    def test_observe_returns_all_points_without_embedding(self):
        with patch('utils.challenge.mediapipe_landmarks.detect_mesh',
                   return_value=(sample_mesh(), np.eye(4))), \
                patch('utils.challenge.mediapipe_landmarks.estimate_head_pose',
                      return_value={'status':'estimated'}) as pose:
            result = observe_face(np.zeros((180,200,3), np.uint8), 1.,
                                  verify_identity=False, face_box=(40,30,120,120),
                                  landmark_backend='mediapipe', include_landmarks=True)
        self.assertIsNone(result.embedding)
        self.assertEqual(len(result.landmarks), 478)
        self.assertEqual(result.mesh_pose['matrix'], np.eye(4).tolist())
        self.assertEqual(pose.call_args.kwargs['image_points'].shape, (6,2))
        json.dumps(result.mesh_pose, allow_nan=False)

    def test_native_pose_available_without_solvepnp(self):
        with patch('utils.challenge.mediapipe_landmarks.detect_mesh',
                   return_value=(sample_mesh(), np.eye(4))), \
                patch('utils.challenge.mediapipe_landmarks.estimate_head_pose') as pose:
            result = observe_face(np.zeros((180, 200, 3), np.uint8), 1.,
                                  verify_identity=False, face_box=(40, 30, 120, 120),
                                  landmark_backend='mediapipe', include_solvepnp=False)
        pose.assert_not_called()
        self.assertIsNone(result.head_pose)
        self.assertEqual(result.mesh_pose['yaw_deg'], 0)

    def test_no_fallback_when_backend_unavailable(self):
        with patch('utils.challenge.mediapipe_landmarks.detect_mesh',
                   side_effect=LandmarkBackendUnavailable('unavailable')):
            with self.assertRaises(LandmarkBackendUnavailable):
                observe_face(np.zeros((180,200,3), np.uint8), 1.,
                             verify_identity=False, face_box=(40,30,120,120),
                             landmark_backend='mediapipe')

    def test_missing_multiple_and_invalid_mesh(self):
        import utils.challenge.mediapipe_landmarks as module
        detector = Mock()
        rgb = np.zeros((180,200,3), np.uint8)
        for faces, reason in (([], 'face_lost'), ([[],[]], 'multiple_faces'),
                              ([[SimpleNamespace(x=.5,y=.5)]], 'landmarks_not_detected')):
            detector.return_value = SimpleNamespace(face_landmarks=faces, facial_transformation_matrixes=[])
            with patch.object(VideoStream, 'detect', detector):
                with self.assertRaisesRegex(ValueError, reason):
                    detect_mesh(rgb, 1.)

    def test_crop_stays_fixed_and_resets_tracker_on_shift(self):
        image = np.zeros((480,640,3), np.uint8)
        stream = VideoStream()
        cropped, roi = stream.crop(image, (150,300,250,200))
        self.assertEqual(roi, (140,90,360,310))
        self.assertEqual(cropped.shape[:2], (220,220))
        detector = Mock()
        stream.detector = detector
        _, unchanged = stream.crop(image, (155,305,255,205))
        self.assertEqual(unchanged, roi)
        detector.close.assert_not_called()
        _, moved = stream.crop(image, (150,530,250,430))
        self.assertNotEqual(moved, roi)
        detector.close.assert_called_once()

    def test_roi_points_restored_to_full_frame(self):
        # ROI (140,90,360,310) вокруг YuNet box (200,150,100,100).
        full = sample_mesh() + [150,110]
        local = full - [140,90]
        with patch('utils.challenge.mediapipe_landmarks.detect_mesh',
                   return_value=(local, np.eye(4))) as detect, \
                patch('utils.challenge.mediapipe_landmarks.estimate_head_pose',
                      return_value={'status':'estimated'}) as pose:
            result = observe_face(np.zeros((480,640,3), np.uint8), 1.,
                                  verify_identity=False, face_box=(200,150,100,100),
                                  landmark_backend='mediapipe', include_landmarks=True)
        self.assertEqual(detect.call_args.args[0].shape[:2], (220,220))
        self.assertEqual(result.mesh_pose['roi_xyxy'], [140,90,360,310])
        np.testing.assert_array_equal(result.landmarks, full)
        np.testing.assert_array_equal(pose.call_args.kwargs['image_points'][0], full[NOSE])
        self.assertEqual(pose.call_args.args[1], (640,480))

    def test_video_timestamps_and_lifetime(self):
        import utils.challenge.mediapipe_landmarks as module
        mp = SimpleNamespace(Image=Mock(), ImageFormat=SimpleNamespace(SRGB=1))
        first, second = Mock(), Mock()
        rgb = np.zeros((180,200,3), np.uint8)
        with patch.object(module, 'preload'), patch.object(module, '_mp', mp), \
                patch.object(module, '_create_detector', side_effect=[first, second]):
            with video_stream() as stream:
                stream.detect(rgb, 1.)
                with video_stream() as nested:
                    self.assertIs(nested, stream)
                    nested.detect(rgb, 1.067)
                with self.assertRaisesRegex(ValueError, 'stale_frame'):
                    stream.detect(rgb, 1.067)
                stream.detect(rgb, 4.)
            self.assertEqual([call.args[1] for call in first.detect_for_video.call_args_list], [1000,1067])
            second.detect_for_video.assert_called_once()
            first.close.assert_called_once()
            second.close.assert_called_once()

    def test_buffered_analysis_propagates_backend(self):
        flow = ChallengeFlow(challenge_settings({'count':1,'landmark_backend':'mediapipe'}),
                             now=0, verify_identity=False, diagnostic_command='TURN_LEFT')
        for t in (0,.3,.7):
            flow.feed(FaceObservation(t,.3,.3,0.), t)
        flow.acknowledge_prompt(1.)
        frames = [RecordedFrame(i+1, 1+(i+1)*.1, yaw, 1, 1)
                  for i,yaw in enumerate([0,.4,.4,.4,.4,0,0])]
        def observe(image, timestamp, **kwargs):
            self.assertEqual(kwargs['landmark_backend'], 'mediapipe')
            return FaceObservation(timestamp,.3,.3,image,mesh_pose=native_pose(np.eye(4)))
        with patch('utils.challenge.buffered_challenge.detect_faces', return_value=[(10,10,40,40)]), \
                patch('utils.challenge.buffered_challenge.observe_face', side_effect=observe):
            analyze_frames(flow, frames, None, lambda: None, analyze_all=True,
                           record_trace=True, clock=lambda: 10.)
        self.assertEqual(flow.tasks[0]['landmark_backend'], 'mediapipe')
        self.assertEqual(flow.tasks[0]['frame_trace'][0]['mesh_pose']['status'], 'estimated')
        self.assertEqual(flow.tasks[0]['result'], 'PASS')
