import os
import subprocess
import sys
import unittest

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

try:
    from tests.fixtures import get_test_database_url
except ImportError:
    from fixtures import get_test_database_url


class TestPhase4MigrationDowngradeSafety(unittest.TestCase):
    """
    Isolated scratch-database tests verifying that Phase 4 Alembic downgrade
    removes Phase 4 metadata objects while preserving imported user tables in datapilot_data.
    """

    @classmethod
    def setUpClass(cls):
        base_test_url = make_url(get_test_database_url())
        cls.scratch_db_name = "datapilot_mig_downgrade_test"
        cls.admin_url = base_test_url.set(database="postgres")
        cls.scratch_url = base_test_url.set(database=cls.scratch_db_name)

        cls.admin_engine = create_engine(cls.admin_url, isolation_level="AUTOCOMMIT")
        with cls.admin_engine.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {cls.scratch_db_name}"))
            conn.execute(text(f"CREATE DATABASE {cls.scratch_db_name}"))

        cls.scratch_engine = create_engine(cls.scratch_url, pool_pre_ping=True)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "scratch_engine") and cls.scratch_engine is not None:
            cls.scratch_engine.dispose()
        if hasattr(cls, "admin_engine") and cls.admin_engine is not None:
            with cls.admin_engine.connect() as conn:
                conn.execute(text(f"DROP DATABASE IF EXISTS {cls.scratch_db_name}"))
            cls.admin_engine.dispose()

    def _run_alembic(self, *args: str) -> str:
        env = os.environ.copy()
        env["DATABASE_URL"] = self.scratch_url.render_as_string(hide_password=False)
        env["PYTHONPATH"] = "backend"
        alembic_bin = os.path.join(os.path.dirname(sys.executable), "alembic")
        res = subprocess.run(
            [alembic_bin, *args],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return res.stdout + res.stderr

    def test_downgrade_preserves_imported_data_and_reupgrade_succeeds(self):
        # 1. Fresh upgrade to head
        self._run_alembic("upgrade", "head")
        insp = inspect(self.scratch_engine)
        self.assertIn("dataset_imports", insp.get_table_names())
        self.assertIn("datapilot_data", insp.get_schema_names())

        # 2. Simulate user-imported table and data inside datapilot_data
        with self.scratch_engine.begin() as conn:
            conn.execute(text("CREATE TABLE datapilot_data.user_orders (id INTEGER, note TEXT)"))
            conn.execute(text("INSERT INTO datapilot_data.user_orders VALUES (1, 'keep_me'), (2, 'safe')"))

        # 3. Downgrade Phase 4 migration (-1 to 44aa0e9b2789)
        self._run_alembic("downgrade", "-1")

        insp_after = inspect(self.scratch_engine)
        self.assertNotIn("dataset_imports", insp_after.get_table_names())
        self.assertIn("datapilot_data", insp_after.get_schema_names())
        self.assertIn("user_orders", insp_after.get_table_names(schema="datapilot_data"))

        with self.scratch_engine.connect() as conn:
            rows = conn.execute(text("SELECT id, note FROM datapilot_data.user_orders ORDER BY id")).all()
        self.assertEqual(rows, [(1, "keep_me"), (2, "safe")])

        # 4. Upgrade back to head -> dataset_imports recreated, user data intact
        self._run_alembic("upgrade", "head")
        insp_reup = inspect(self.scratch_engine)
        self.assertIn("dataset_imports", insp_reup.get_table_names())
        with self.scratch_engine.connect() as conn:
            rows_after = conn.execute(text("SELECT id, note FROM datapilot_data.user_orders ORDER BY id")).all()
        self.assertEqual(rows_after, [(1, "keep_me"), (2, "safe")])

        # 5. When datapilot_data is empty, downgrade drops the empty schema cleanly
        with self.scratch_engine.begin() as conn:
            conn.execute(text("DROP TABLE datapilot_data.user_orders"))
        self._run_alembic("downgrade", "-1")
        self.assertNotIn("datapilot_data", inspect(self.scratch_engine).get_schema_names())

        # Leave scratch DB at head
        self._run_alembic("upgrade", "head")


if __name__ == "__main__":
    unittest.main()
