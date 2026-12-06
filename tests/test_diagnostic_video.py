import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, Mock

import numpy as np

from utils.challenge.buffered_challenge import RecordedFrame
from utils.challenge.challenge_response import diagnostic_landmarks
from utils.challenge.diagnostic_video import annotated_frame, save_diagnostic_video


class DiagnosticVideoTests(unittest.TestCase):
    def test_68_points_without_duplicate_lip_indices(self):
        points = [(i, i) for i in range(68)]
        face = dict(chin=points[:17], left_eyebrow=points[17:22],
                    right_eyebrow=points[22:27], nose_bridge=points[27:31],
                    nose_tip=points[31:36], left_eye=points[36:42], right_eye=points[42:48],
                    top_lip=points[48:55]+[points[i] for i in (64,63,62,61,60)],
                    bottom_lip=points[54:60]+[points[i] for i in (48,60,67,66,65,64)])
        self.assertEqual(diagnostic_landmarks(face), tuple(points))

    def test_overlay_does_not_modify_capture(self):
        frame = RecordedFrame(1, 1.1, np.zeros((360,640,3), np.uint8), 1, 1)
        result = annotated_frame(frame, ((30,30),), None, 1.)
        self.assertEqual(result.shape, (458,640,3))
        self.assertGreater(result[30,30,1], 0)
        self.assertFalse(frame.image.any())

    def test_video_saves_all_frames_even_when_not_analyzed(self):
        frames = [RecordedFrame(i, 1+i*.1, np.zeros((360,640,3), np.uint8), 1, 1)
                  for i in range(1,4)]
        writer = Mock()
        writer.isOpened.return_value = True
        def create(name, *args):
            Path(name).write_bytes(b'fake avi')
            return writer
        with TemporaryDirectory() as folder, patch(
                'utils.challenge.diagnostic_video.cv2.VideoWriter', side_effect=create):
            path = Path(folder)/'test.avi'
            result = save_diagnostic_video(path, frames, {1: ((30,30),)}, [], 1.)
            self.assertEqual(result['frames'], 3)
            self.assertEqual(result['annotated_frames'], 1)
            self.assertAlmostEqual(result['fps'], 10)
            self.assertEqual(writer.write.call_count, 3)
            writer.release.assert_called_once()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_failed_writer_leaves_no_file(self):
        frames = [RecordedFrame(i, 1+i*.1, np.zeros((360,640,3), np.uint8), 1, 1)
                  for i in range(1,4)]
        writer = Mock()
        writer.isOpened.return_value = False
        with TemporaryDirectory() as folder, patch(
                'utils.challenge.diagnostic_video.cv2.VideoWriter', return_value=writer):
            with self.assertRaises(OSError):
                save_diagnostic_video(Path(folder)/'test.avi', frames, {}, [], 1.)
            self.assertEqual(list(Path(folder).iterdir()), [])
