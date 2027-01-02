import unittest
import uuid
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from app.models.connection import DatabaseConnection
from app.services.connection import (
    ConnectionConfigurationError,
    ConnectionConflictError,
    ConnectionNotFoundError,
    create_connection,
    delete_connection,
    get_connection,
    list_connections,
    test_connection as run_test_connection,
    update_connection,
)
from app.services.connection_manager import (
    ConnectionManager,
    build_external_url,
    classify_driver_error,
)
from app.services.crypto import (
    CryptoConfigurationError,
    CredentialDecryptionError,
    decrypt_secret,
    encrypt_secret,
)

try:
    from tests.fixtures import DatasetAPITestBase, get_test_database_url
except ImportError:
    from fixtures import DatasetAPITestBase, get_test_database_url


class TestCredentialEncryption(unittest.TestCase):
    """Unit tests for Fernet credential encryption and error handling."""

    def test_encrypt_decrypt_roundtrip(self):
        key = Fernet.generate_key().decode("utf-8")
        plaintext = "s3cr3t!p@ssw0rd"
        token = encrypt_secret(plaintext, key=key)

        self.assertNotEqual(token, plaintext)
        self.assertNotIn(plaintext, token)
        self.assertEqual(decrypt_secret(token, key=key), plaintext)

    def test_missing_encryption_key_raises_configuration_error(self):
        with patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", None):
            with self.assertRaises(CryptoConfigurationError):
                encrypt_secret("some_password")
            with self.assertRaises(CryptoConfigurationError):
                decrypt_secret("some_token")

    def test_invalid_encryption_key_raises_configuration_error(self):
        with self.assertRaises(CryptoConfigurationError):
            encrypt_secret("some_password", key="not-a-valid-fernet-key")

    def test_wrong_key_or_corrupt_token_raises_decryption_error_safely(self):
        key1 = Fernet.generate_key().decode("utf-8")
        key2 = Fernet.generate_key().decode("utf-8")
        secret = "ultra_secret_value"
        token = encrypt_secret(secret, key=key1)

        with self.assertRaises(CredentialDecryptionError) as ctx:
            decrypt_secret(token, key=key2)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn(key1, str(ctx.exception))
        self.assertNotIn(key2, str(ctx.exception))

        with self.assertRaises(CredentialDecryptionError):
            decrypt_secret("corrupted-token", key=key1)


class TestConnectionManagerUnit(unittest.TestCase):
    """Unit tests for URL construction, driver error classification, and engine lifecycle."""

    def test_build_external_url_with_special_characters_and_ssl(self):
        url = build_external_url(
            host="db.example.internal",
            port=5432,
            database_name="analytics",
            username="analyst",
            password="p@ss:word/with?chars",
            ssl_mode="require",
        )
        self.assertEqual(url.drivername, "postgresql+psycopg")
        self.assertEqual(url.username, "analyst")
        self.assertEqual(url.password, "p@ss:word/with?chars")
        self.assertEqual(url.host, "db.example.internal")
        self.assertEqual(url.port, 5432)
        self.assertEqual(url.database, "analytics")
        self.assertEqual(url.query, {"sslmode": "require"})
        # SQLAlchemy masks password in str()
        self.assertNotIn("p@ss:word/with?chars", str(url))

    def test_classify_driver_errors(self):
        cases = [
            ("password authentication failed for user \"u\"", "authentication_failed"),
            ("FATAL: database \"missing_db\" does not exist", "unknown_database"),
            ("permission denied for schema restricted", "permission_denied"),
            ("SSL connection has been closed unexpectedly", "ssl_error"),
            ("timeout expired", "connection_timeout"),
            ("could not translate host name \"badhost\" to address", "unreachable_host"),
            ("connection to server at \"localhost\", port 59999 failed: Connection refused", "server_unavailable"),
            ("unexpected driver failure", "connection_failed"),
        ]
        for raw_msg, expected_category in cases:
            exc = OperationalError("SELECT 1", {}, Exception(raw_msg))
            category, safe_msg = classify_driver_error(exc)
            self.assertEqual(category, expected_category)
            self.assertNotIn("badhost", safe_msg)
            self.assertNotIn("missing_db", safe_msg)

    def test_engine_cache_invalidation_and_disposal(self):
        key = Fernet.generate_key().decode("utf-8")
        mgr = ConnectionManager()
        conn_id = uuid.uuid4()
        conn = DatabaseConnection(
            id=conn_id,
            name="cache-test",
            db_type="postgresql",
            host="localhost",
            port=5432,
            database_name="datapilot_test",
            username="postgres",
            encrypted_password=encrypt_secret("pw1", key=key),
        )

        mock_engine_1 = MagicMock()
        mock_engine_2 = MagicMock()

        with patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", key):
            with patch.object(mgr, "_create_engine", side_effect=[mock_engine_1, mock_engine_2]):
                e1 = mgr.get_engine(conn)
                e1_again = mgr.get_engine(conn)
                self.assertIs(e1, mock_engine_1)
                self.assertIs(e1_again, mock_engine_1)
                self.assertFalse(mock_engine_1.dispose.called)

                # Rotate credential -> must dispose old engine and create new engine
                conn.encrypted_password = encrypt_secret("pw2", key=key)
                e2 = mgr.get_engine(conn)
                self.assertIs(e2, mock_engine_2)
                self.assertTrue(mock_engine_1.dispose.called)

                # Explicit dispose_all
                mgr.dispose_all()
                self.assertTrue(mock_engine_2.dispose.called)


class TestConnectionServiceIntegration(unittest.TestCase, DatasetAPITestBase):
    """Integration tests for connection registration, testing, rotation, and deletion."""

    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.test_url = make_url(get_test_database_url())

    @classmethod
    def tearDownClass(cls):
        cls.teardown_test_database()

    def setUp(self):
        self.setup_temp_storage_and_db()
        self.clean_connections()
        self.fernet_key = Fernet.generate_key().decode("utf-8")
        self.key_patcher = patch("app.services.crypto.settings.DATAPILOT_ENCRYPTION_KEY", self.fernet_key)
        self.key_patcher.start()

    def tearDown(self):
        from app.services.connection_manager import connection_manager
        connection_manager.dispose_all()
        self.key_patcher.stop()
        self.clean_connections()
        self.teardown_temp_storage_and_db()

    def clean_connections(self):
        with self.TestingSessionLocal() as session:
            session.query(DatabaseConnection).delete()
            session.commit()

    def test_create_list_get_and_password_never_plaintext(self):
        raw_pw = self.test_url.password or ""
        with self.TestingSessionLocal() as session:
            conn = create_connection(
                db=session,
                name="test-warehouse",
                host=self.test_url.host or "localhost",
                port=self.test_url.port or 5432,
                database_name=self.test_url.database,
                username=self.test_url.username or "postgres",
                password=raw_pw,
                owner_id=self.test_user_id,
            )

            self.assertIsNotNone(conn.id)
            self.assertNotEqual(conn.encrypted_password, raw_pw)
            self.assertNotIn(raw_pw, conn.encrypted_password)
            self.assertNotIn(raw_pw, repr(conn))
            self.assertEqual(conn.status, "untested")

            items = list_connections(session)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].id, conn.id)

            fetched = get_connection(session, conn.id)
            self.assertEqual(fetched.name, "test-warehouse")

            # Duplicate name rejected
            with self.assertRaises(ConnectionConflictError):
                create_connection(
                    db=session,
                    name="test-warehouse",
                    host="localhost",
                    port=5432,
                    database_name=self.test_url.database,
                    username=self.test_url.username or "postgres",
                    password=raw_pw,
                    owner_id=self.test_user_id,
                )

    def test_connectivity_success_and_failure_categories(self):
        raw_pw = self.test_url.password or ""
        with self.TestingSessionLocal() as session:
            # 1. Valid connection
            valid_conn = create_connection(
                db=session,
                name="valid-pg",
                host=self.test_url.host or "localhost",
                port=self.test_url.port or 5432,
                database_name=self.test_url.database,
                username=self.test_url.username or "postgres",
                password=raw_pw,
            )
            res = run_test_connection(session, valid_conn.id)
            self.assertTrue(res.success)
            self.assertEqual(res.status, "connected")
            self.assertIsNone(res.error_category)
            self.assertIsNotNone(res.server_version)

            refreshed = get_connection(session, valid_conn.id)
            self.assertEqual(refreshed.status, "connected")
            self.assertIsNotNone(refreshed.last_tested_at)

            # 2. Invalid credentials
            bad_pw_conn = create_connection(
                db=session,
                name="bad-pw-pg",
                host=self.test_url.host or "localhost",
                port=self.test_url.port or 5432,
                database_name=self.test_url.database,
                username=self.test_url.username or "postgres",
                password="definitely_wrong_password_123",
            )
            res_bad_pw = run_test_connection(session, bad_pw_conn.id)
            self.assertFalse(res_bad_pw.success)
            self.assertEqual(res_bad_pw.status, "failed")
            self.assertEqual(res_bad_pw.error_category, "authentication_failed")
            self.assertNotIn("definitely_wrong_password_123", res_bad_pw.message)

            # 3. Unknown database
            bad_db_conn = create_connection(
                db=session,
                name="bad-db-pg",
                host=self.test_url.host or "localhost",
                port=self.test_url.port or 5432,
                database_name="nonexistent_datapilot_db_xyz",
                username=self.test_url.username or "postgres",
                password=raw_pw,
            )
            res_bad_db = run_test_connection(session, bad_db_conn.id)
            self.assertFalse(res_bad_db.success)
            self.assertEqual(res_bad_db.error_category, "unknown_database")

            # 4. Unavailable port (connection refused)
            bad_port_conn = create_connection(
                db=session,
                name="bad-port-pg",
                host="127.0.0.1",
                port=59999,
                database_name=self.test_url.database,
                username=self.test_url.username or "postgres",
                password=raw_pw,
            )
            res_bad_port = run_test_connection(session, bad_port_conn.id, connect_timeout=2)
            self.assertFalse(res_bad_port.success)
            self.assertIn(res_bad_port.error_category, ("server_unavailable", "connection_failed"))

            # 5. Corrupt encrypted password
            valid_conn.encrypted_password = "corrupted-ciphertext"
            session.commit()
            res_corrupt = run_test_connection(session, valid_conn.id)
            self.assertFalse(res_corrupt.success)
            self.assertEqual(res_corrupt.error_category, "credential_decryption_failed")

    def test_credential_rotation_and_deletion(self):
        raw_pw = self.test_url.password or ""
        with self.TestingSessionLocal() as session:
            conn = create_connection(
                db=session,
                name="rotate-pg",
                host=self.test_url.host or "localhost",
                port=self.test_url.port or 5432,
                database_name=self.test_url.database,
                username=self.test_url.username or "postgres",
                password="initial_wrong_password",
            )
            res1 = run_test_connection(session, conn.id)
            self.assertFalse(res1.success)
            self.assertEqual(conn.status, "failed")

            # Rotate to valid password
            old_cipher = conn.encrypted_password
            updated = update_connection(session, conn.id, password=raw_pw)
            self.assertNotEqual(updated.encrypted_password, old_cipher)
            self.assertEqual(updated.status, "untested")
            self.assertIsNone(updated.last_error_category)

            res2 = run_test_connection(session, conn.id)
            self.assertTrue(res2.success)
            self.assertEqual(res2.status, "connected")

            # Delete connection and verify cleanup
            delete_connection(session, conn.id)
            with self.assertRaises(ConnectionNotFoundError):
                get_connection(session, conn.id)


if __name__ == "__main__":
    unittest.main()
