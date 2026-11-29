"""Плоская мишень и временной шум на синтетических данных"""

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from utils.stereo.calibration_quality import measure_planarity, measure_depth_stability, measure_vertical_errors, summarize_vertical_series, align_board_corner_order
from utils.stereo.stereo_calibration import CalibrationSession, board_points


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.points = board_points(27).astype(np.float64)
        self.points[:, 2] = 600 + self.points[:, 0] * 0.2

    def test_tilted_plane_and_nonplanar_board(self):
        self.assertLess(measure_planarity(self.points)['plane_max_mm'], 1e-9)
        bent = self.points.copy()
        bent[:, 2] += ((bent[:, 0] - 81) / 81) ** 2 * 5
        self.assertGreater(measure_planarity(bent)['plane_rms_mm'], 1)
        with self.assertRaises(ValueError):
            measure_planarity(np.zeros((49, 3)))

    def test_signed_vertical_offset_and_residual(self):
        left = self.points[:, :2].copy()
        right = left.copy()
        right[:, 1] += 6
        right[0, 1] += 2
        result = measure_vertical_errors(left, right)
        self.assertEqual(result['vertical_signed_median_px'], -6)
        self.assertEqual(result['vertical_max_px'], 8)
        self.assertAlmostEqual(result['vertical_residual_rms_px'], 2 / 7)
        self.assertEqual(result['signed_vertical_errors_px'][0], -8)
        self.assertEqual(len(result['vertical_errors_px']), 49)
        self.assertEqual(measure_vertical_errors(right, left)['vertical_signed_median_px'], 6)
        with self.assertRaises(ValueError):
            measure_vertical_errors(left[:48], right)

    def test_vertical_series_preserves_bias_and_variation(self):
        frames = [dict(signed_vertical_errors_px=[value] * 49) for value in (-4, -5, -6)]
        result = summarize_vertical_series(frames)
        self.assertEqual(result['vertical_signed_median_px'], -5)
        self.assertEqual(result['vertical_max_px'], 6)
        self.assertEqual(result['vertical_bias_std_px'], 1)
        self.assertEqual(result['vertical_residual_rms_px'], 0)
        self.assertEqual(result['vertical_corner_signed_mean_px'], [-5] * 49)

    def test_corner_order_all_four_rotations(self):
        reference = self.points[:, :2].reshape(7, 7, 2)
        for rotation in range(4):
            with self.subTest(rotation=rotation):
                corners = np.rot90(reference, rotation).reshape(49, 1, 2)
                aligned, diagnostics = align_board_corner_order(corners, reference.reshape(49, 1, 2))
                np.testing.assert_array_equal(aligned.reshape(7, 7, 2), reference)
                self.assertEqual(diagnostics['rotation_degrees'], (-rotation % 4) * 90)
                self.assertEqual(diagnostics['max_shift_px'], 0)
                self.assertFalse(diagnostics['ambiguous'])

    def test_corner_order_does_not_remove_real_displacement(self):
        reference = self.points[:, :2].reshape(49, 1, 2)
        moved = reference.copy()
        moved[12, 0, 1] += 6
        aligned, diagnostics = align_board_corner_order(
            np.rot90(moved.reshape(7, 7, 2), 2).reshape(49, 1, 2), reference)
        np.testing.assert_array_equal(aligned, moved)
        self.assertEqual(diagnostics['max_shift_px'], 6)
        self.assertEqual(diagnostics['worst_corner_number'], 13)
        self.assertFalse(diagnostics['ambiguous'])

    def test_corner_order_ambiguous_grid(self):
        reference = np.zeros((49, 1, 2))
        _, diagnostics = align_board_corner_order(reference, reference)
        self.assertTrue(diagnostics['ambiguous'])
        self.assertEqual(diagnostics['order_margin_px'], 0)
        with self.assertRaises(ValueError):
            align_board_corner_order(reference[:48], reference)

    def test_depth_noise_is_not_removed_by_plane_fit(self):
        series = [self.points + (0, 0, offset) for offset in (-1, 0, 1)]
        result = measure_depth_stability(series)
        self.assertAlmostEqual(result['point_depth_std_mean_mm'], 1)
        self.assertAlmostEqual(result['center_depth_std_mm'], 1)
        self.assertAlmostEqual(result['center_depth_range_mm'], 2)
        self.assertEqual(measure_depth_stability([self.points] * 3)['point_depth_std_max_mm'], 0)
        for invalid in ([self.points] * 2, [self.points * np.nan] * 3):
            with self.assertRaises(ValueError):
                measure_depth_stability(invalid)

    def run_series(self, mode='ok'):
        session = CalibrationSession()
        session.active, session.session_id = True, 'test-session'
        session.image_size = (1280, 720)
        corners = self.points[:, :2].reshape(49, 1, 2).copy()
        if mode == 'ambiguous':
            corners[:] = 0
        def observation(number):
            return dict(rotation=0, corners={'primary': corners.copy(), 'secondary': corners.copy()},
                        pair=SimpleNamespace(primary=SimpleNamespace(sequence=number, timestamp_ns=number * 1000000000),
                                             secondary=SimpleNamespace(sequence=number, timestamp_ns=number * 1000000000),
                                             delta_ms=2))
        session.observation = observation(1)
        count = 1
        def observe(*args, **kwargs):
            nonlocal count
            count += 1
            session.observation = observation(1 if mode == 'duplicate' else count)
            if mode == 'lost':
                session.observation['corners']['secondary'] = None
            if mode == 'moved':
                session.observation['corners']['primary'][12, 0, 1] += 6
            if mode == 'rotated':
                for role, rotation in (('primary', 1), ('secondary', 2)):
                    session.observation['corners'][role] = np.rot90(
                        corners.reshape(7, 7, 2), rotation).reshape(49, 1, 2).copy()

        with tempfile.TemporaryDirectory() as root, \
                patch.object(session, '_root', return_value=Path(root)), \
                patch.object(session, 'verify_observation'), \
                patch.object(session, 'observe', side_effect=observe), \
                patch('utils.stereo.stereo_calibration.load_calibration', return_value=({}, {})), \
                patch('utils.stereo.stereo_calibration.triangulate_board', return_value=(self.points, [self.points[:, :2], self.points[:, :2] + (0, 4)])) as triangulate, \
                patch('utils.stereo.stereo_calibration.time.perf_counter',
                      side_effect=iter((0, 26, 27)) if mode == 'timeout' else time.perf_counter), \
                patch('utils.stereo.stereo_calibration.time.sleep'):
            if mode in ('ok', 'rotated'):
                result = session.measure_quality('test-session', 'snapshot', 'a' * 32, True, True, True)
                self.assertEqual(result['quality']['frames'], 10)
                self.assertEqual(result['quality']['vertical_signed_median_px'], -4)
                self.assertEqual(result['quality']['vertical_max_px'], 4)
                self.assertEqual(result['quality']['vertical_residual_rms_px'], 0)
                self.assertEqual(len(result['report']['frames']), 10)
                self.assertEqual(result['quality']['center_depth_range_mm'], 0)
                self.assertLess(result['quality']['plane_max_mm'], 1e-9)
                self.assertEqual(len(result['report']['corner_order_checks']), 10)
                for call in triangulate.call_args_list:
                    np.testing.assert_array_equal(call.args[0], corners)
                    np.testing.assert_array_equal(call.args[1], corners)
                if mode == 'rotated':
                    for entry in result['report']['corner_order_checks']:
                        self.assertEqual(entry['cameras']['primary']['rotation_degrees'], 270)
                        self.assertEqual(entry['cameras']['secondary']['rotation_degrees'], 180)
            else:
                with self.assertRaises(ValueError):
                    session.measure_quality('test-session', 'snapshot', 'a' * 32, True, True, True)
            report_path = next((Path(root) / 'test-session' / 'quality_checks').glob('*.json'))
            report = json.loads(report_path.read_text())
            self.assertEqual(report['status'], 'measured' if mode in ('ok', 'rotated') else 'not_measurable')
            if mode in ('moved', 'ambiguous'):
                failure = report['corner_order_checks'][-1]
                self.assertEqual(failure['status'], 'rejected')
                detail = failure['cameras']['primary']
                if mode == 'moved':
                    self.assertEqual(detail['status'], 'shift_exceeded')
                    self.assertEqual(detail['worst_corner_number'], 13)
                    self.assertEqual(detail['max_shift_px'], 6)
                else:
                    self.assertEqual(detail['status'], 'ambiguous')
                triangulate.assert_not_called()
            self.assertEqual(session.samples, [])
            self.assertIsNone(session.observation)
            self.assertFalse((Path(root) / 'test-session' / 'parameters.npz').exists())

    def test_fresh_series_and_read_only_calibration(self):
        self.run_series()

    def test_rotated_numbering_is_stabilized_in_series(self):
        self.run_series('rotated')

    def test_invalid_series_is_not_a_success(self):
        for mode in ('duplicate', 'lost', 'moved', 'ambiguous', 'timeout'):
            with self.subTest(mode=mode):
                self.run_series(mode)

    def test_stationary_confirmation_required(self):
        with self.assertRaises(ValueError):
            CalibrationSession().measure_quality(None, None, None, True, True, False)


if __name__ == '__main__':
    unittest.main()
