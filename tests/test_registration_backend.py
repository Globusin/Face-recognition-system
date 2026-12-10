"""Выбор модели регистрации из конфигурации, без камер и реальной БД."""

import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import add_user
from src.app import app
from utils.face import recognition
from utils.storage import db_connect


class RegistrationBackendTests(unittest.TestCase):
    def test_frame_encoding_uses_only_configured_model(self):
        frame = np.zeros((80, 80, 3), dtype=np.uint8)
        vector = np.ones(128) / np.sqrt(128)
        for backend in ('dlib', 'sface'):
            with self.subTest(backend=backend), \
                    patch.object(recognition, 'config', {'embedding_model': {'backend': backend}}), \
                    patch.object(recognition, 'capture_face_frames', return_value=[(frame, (20, 20, 30, 30))]), \
                    patch.object(recognition.face_recognition, 'face_encodings', return_value=[vector]) as dlib, \
                    patch.object(recognition, 'get_sface_encoder') as sface:
                sface.return_value.encode.return_value = [vector]
                result = recognition.create_embeddings_from_camera()
                np.testing.assert_array_equal(result[0], vector)
                if backend == 'dlib':
                    dlib.assert_called_once()
                    sface.assert_not_called()
                else:
                    sface.return_value.encode.assert_called_once()
                    dlib.assert_not_called()

    def test_api_saves_new_and_existing_users_with_configured_model(self):
        vector = np.ones(128) / np.sqrt(128)
        for backend in ('dlib', 'sface'):
            for existing in (False, True):
                with self.subTest(backend=backend, existing=existing), \
                        patch.object(recognition, 'config', {'embedding_model': {'backend': backend}}), \
                        patch('src.app.authorize_admin', return_value=None), \
                        patch('src.app.registration_progress'), \
                        patch('src.app.create_embeddings_from_camera', return_value=[vector]), \
                        patch.object(recognition, 'register_dlib_embedding', return_value=7) as dlib, \
                        patch.object(recognition, 'register_sface_embedding', return_value=7) as sface:
                    # Клиент не может выбрать другую модель через query string.
                    query = {'user_id': '7'} if existing else {'name': ' Test '}
                    query['backend'] = 'sface' if backend == 'dlib' else 'dlib'
                    response = app.test_client().post('/api/add_user', query_string=query)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json['backend'], backend)
                    selected, other = (dlib, sface) if backend == 'dlib' else (sface, dlib)
                    selected.assert_called_once_with(
                        vector, username=None if existing else 'Test',
                        user_id=7 if existing else None,
                    )
                    other.assert_not_called()

    def test_invalid_backend_is_rejected_before_capture(self):
        with patch.object(recognition, 'config', {'embedding_model': {'backend': 'invalid'}}), \
                patch('src.app.authorize_admin', return_value=None), \
                patch('src.app.create_embeddings_from_camera') as capture:
            response = app.test_client().post('/api/add_user?name=Test')
        self.assertEqual(response.status_code, 409)
        capture.assert_not_called()

    def test_cli_uses_same_model_for_new_and_existing_users(self):
        vector = np.ones(128) / np.sqrt(128)
        for backend in ('dlib', 'sface'):
            for existing in (False, True):
                args = ['add_user.py', '--user-id', '7'] if existing else ['add_user.py', '--name', 'Test']
                with self.subTest(backend=backend, existing=existing), \
                        patch('sys.argv', args), patch('builtins.input'), patch('builtins.print'), \
                        patch.object(recognition, 'config', {'embedding_model': {'backend': backend}}), \
                        patch.object(add_user, 'create_embeddings_from_camera', return_value=[vector]), \
                        patch.object(recognition, 'register_dlib_embedding', return_value=7) as dlib, \
                        patch.object(recognition, 'register_sface_embedding', return_value=7) as sface:
                    add_user.main()
                    selected, other = (dlib, sface) if backend == 'dlib' else (sface, dlib)
                    selected.assert_called_once_with(
                        vector, username=None if existing else 'Test',
                        user_id=7 if existing else None,
                    )
                    other.assert_not_called()


class DlibRegistrationStorageTests(unittest.TestCase):
    def test_existing_user_gets_dlib_template_without_new_user(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.side_effect = [(7,), (12,)]
        with patch.object(db_connect, 'create_connection') as connect:
            connect.return_value.__enter__.return_value = connection
            self.assertEqual(db_connect.register_dlib_embedding(np.ones(128), user_id=7), 7)
        queries = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertIn('FOR UPDATE', queries[0])
        self.assertIn('INSERT INTO embeddings', queries[1])
        self.assertIn('INSERT INTO users_to_embeddings', queries[2])
        self.assertFalse(any('INSERT INTO users (' in query for query in queries))

    def test_missing_user_does_not_leave_template(self):
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = None
        with patch.object(db_connect, 'create_connection') as connect:
            connect.return_value.__enter__.return_value = connection
            with self.assertRaisesRegex(ValueError, 'Пользователь не найден'):
                db_connect.register_dlib_embedding(np.ones(128), user_id=7)
        cursor.execute.assert_called_once()

    def test_ambiguous_registration_is_rejected_before_database(self):
        with patch.object(db_connect, 'create_connection') as connect:
            for options in ({}, {'username': 'Test', 'user_id': 7}):
                with self.assertRaises(ValueError):
                    db_connect.register_dlib_embedding(np.ones(128), **options)
            connect.assert_not_called()
