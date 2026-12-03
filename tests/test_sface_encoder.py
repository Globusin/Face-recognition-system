import unittest
from unittest.mock import Mock, patch
import numpy as np
from utils.face.sface_encoder import SFaceEncoder, embedding_backend
from utils.face import recognition


class SFaceTests(unittest.TestCase):
    def encoder(self):
        encoder = SFaceEncoder({})
        encoder.model = Mock()
        encoder.model.feature.return_value = np.ones((1,128), dtype=np.float32)
        encoder.detector = Mock()
        encoder.detector.detect_rows.return_value = [np.array([10,10,40,40]+[20]*10+[.99],np.float32)]
        return encoder

    def test_normalization_and_alignment(self):
        encoder = self.encoder()
        frame = np.zeros((80,80,3), np.uint8)
        result = encoder.encode(frame,(10,10,40,40))
        self.assertEqual(result[0].shape,(128,))
        self.assertAlmostEqual(float(np.linalg.norm(result[0])),1.0,places=5)
        encoder.model.alignCrop.assert_called_once()

    def test_multiple_or_unrelated_faces_are_rejected(self):
        encoder = self.encoder()
        frame = np.zeros((80,80,3), np.uint8)
        self.assertIsNone(encoder.encode(frame,(60,60,10,10)))
        encoder.detector.detect_rows.return_value *= 2
        self.assertIsNone(encoder.encode(frame))
        encoder.model.feature.assert_not_called()

    def test_backend_and_threshold_separation(self):
        self.assertEqual(embedding_backend({}),'dlib')
        with self.assertRaises(ValueError):
            embedding_backend({'embedding_model': {'backend':'invalid'}})
        with patch.object(recognition, 'config', {'embedding_model':{'backend':'sface','sface':{'similarity':.35}},'similarity':.15}), \
                patch.object(recognition,'find_nearest_sface_user',return_value=(7,.2)) as sface, \
                patch.object(recognition,'find_nearest_user') as dlib:
            self.assertEqual(recognition.match_embedding(np.ones(128)), (7,.2))
            sface.assert_called_once()
            dlib.assert_not_called()
