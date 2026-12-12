import unittest
from unittest.mock import MagicMock, patch
import numpy as np
from utils.storage import db_connect as db


class SFaceStorageTests(unittest.TestCase):
    def test_query_is_isolated(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (7, .1)
        with patch.object(db, '_lookup_connection') as lookup:
            lookup.return_value.__enter__.return_value = conn
            self.assertEqual(db.find_nearest_sface_user(np.ones(128)), (7, .1))
        sql = cur.execute.call_args.args[0]
        self.assertIn('FROM sface_embeddings', sql)
        self.assertNotIn('users_to_embeddings', sql)

    def test_register_rejects_bad_vector_before_connection(self):
        with patch.object(db, 'create_connection') as connect:
            with self.assertRaises(ValueError):
                db.register_sface_embedding(np.zeros(128), user_id=1)
            connect.assert_not_called()

    def test_registration_for_existing_user(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (7,)
        with patch.object(db, 'create_connection') as connect:
            connect.return_value.__enter__.return_value = conn
            self.assertEqual(db.register_sface_embedding(
                np.ones(128)/np.sqrt(128), user_id=7), 7)
        self.assertIn('INSERT INTO sface_embeddings', cur.execute.call_args.args[0])
        self.assertEqual(cur.execute.call_count, 2)
