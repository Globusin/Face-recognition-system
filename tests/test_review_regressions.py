"""Регрессии ревью: сбои ресурсов и входных данных, без оборудования."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch

import numpy as np

from src.app import app
from utils.access.policy_store import load_override, save_override
from utils.capture.camera_manager import CameraManager, CameraReader
from utils.capture.frame_pairing import CameraFrame
from utils.storage import db_connect as db


class StorageRegressionTests(unittest.TestCase):
    def test_password_is_passed_without_conninfo_interpolation(self):
        password = "space ' slash\\ host=other"
        with patch.object(db, 'load_config', return_value={'database': {'password': password}}), \
                patch.object(db.psycopg, 'connect') as connect:
            db.create_connection()
        self.assertEqual(connect.call_args.kwargs['password'], password)
        self.assertEqual(connect.call_args.args, ())
        self.assertEqual(connect.call_args.kwargs['host'], 'localhost')

    def test_dlib_registration_is_one_transaction(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(7,), (12,)]
        with patch.object(db, 'create_connection') as connect:
            connect.return_value.__enter__.return_value = connection
            self.assertEqual(db.register_dlib_embedding(np.ones(128), username=' Test '), 7)
        connect.assert_called_once()
        self.assertEqual(cursor.execute.call_count, 3)
        self.assertEqual(cursor.execute.call_args.args[1], (7, 12))
        connection.commit.assert_not_called()  # Коммит — только при выходе из контекста.

    def test_failed_registration_exits_transaction_with_error(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(7,), (12,)]
        cursor.execute.side_effect = [None, None, RuntimeError('link failed')]
        with patch.object(db, 'create_connection') as connect:
            connect.return_value.__enter__.return_value = connection
            with self.assertRaises(RuntimeError):
                db.register_dlib_embedding(np.ones(128), username='Test')
        self.assertIs(connect.return_value.__exit__.call_args.args[0], RuntimeError)
        connection.commit.assert_not_called()

    def test_invalid_dlib_template_never_opens_connection(self):
        with patch.object(db, 'create_connection') as connect:
            for vector in (np.ones(127), np.full(128, np.nan)):
                with self.assertRaises(ValueError):
                    db.register_dlib_embedding(vector, username='Test')
            connect.assert_not_called()


class CameraRegressionTests(unittest.TestCase):
    def test_setting_failure_releases_capture(self):
        capture = Mock()
        reader = CameraReader('primary', 0, {'format': 'BAD'}, capture_factory=lambda _: capture)
        with self.assertRaises(RuntimeError):
            reader.start()
        capture.release.assert_called_once()
        self.assertIsNone(reader.capture)

    def test_read_exception_marks_camera_failed_and_discards_frames(self):
        reader = CameraReader('primary', 0, {})
        reader.capture = Mock()
        reader.capture.read.side_effect = RuntimeError('disconnected')
        reader.frames.append(CameraFrame('primary', 1, 1, object()))
        reader._read_loop()
        self.assertIsNotNone(reader.error)
        self.assertEqual(len(reader.frames), 0)
        self.assertIsNone(reader.get_latest_frame(timeout=0))
        reader.capture.release.assert_called_once()

    def test_stop_discards_pairs_and_unpaired_frames(self):
        manager = CameraManager(config={'cameras': {}}, use_process_lock=False)
        for role in ('primary', 'secondary'):
            manager.pairer.add_frame(CameraFrame(role, 1, 1, object()))
        manager.pairer.add_frame(CameraFrame('primary', 2, 2, object()))
        manager.stop()
        self.assertIsNone(manager.pairer.wait_for_pair(timeout=0))
        self.assertFalse(manager.pairer.primary_frames)


class PolicyRegressionTests(unittest.TestCase):
    def test_concurrent_saves_always_leave_a_complete_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'policy.json'
            values = [{'stereo_mode': 'required', 'challenge_mode': 'always', 'challenge_count': i}
                      for i in range(1, 6)]
            with ThreadPoolExecutor(max_workers=5) as executor:
                list(executor.map(lambda value: save_override(path, value), values))
            self.assertIn(load_override(path)['challenge_response']['pipeline_count'], range(1, 6))
            self.assertEqual(list(Path(folder).glob('*.tmp')), [])

    def test_missing_policy_is_optional_but_corrupt_policy_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'policy.json'
            self.assertEqual(load_override(path), {})
            for payload in ('{', '[]', '{}', json.dumps({'stereo_liveness': 'off'})):
                path.write_text(payload)
                with self.subTest(payload=payload), self.assertRaises(ValueError):
                    load_override(path)
            save_override(path, {'stereo_mode': 'required', 'challenge_mode': 'always', 'challenge_count': 2})
            self.assertEqual(load_override(path)['stereo_liveness']['mode'], 'required')


class ApiRegressionTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        patcher = patch('src.app.authorize_admin', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_calibration_download_rejects_non_object_json(self):
        with patch('src.app.calibration_session.download_frame') as download:
            for payload in ([1], 'text', 1, None):
                response = self.client.post('/api/calibration/frame/primary', json=payload)
                self.assertEqual(response.status_code, 400)
            download.assert_not_called()

    def test_delete_error_does_not_expose_database_details(self):
        with patch('src.app.delete_user_by_id', side_effect=RuntimeError('private database details')):
            response = self.client.delete('/api/delete_user/1')
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('private database details', response.get_data(as_text=True))

    def test_corrupt_policy_is_not_reported_as_default(self):
        with patch('src.app.load_override', side_effect=ValueError('bad policy')):
            self.assertEqual(self.client.get('/api/authentication/policy').status_code, 503)
