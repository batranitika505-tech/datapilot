import unittest
import uuid
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.database import get_db
from app.main import app
from app.models.auth import User


class TestEvaluationAndObservabilityAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app, raise_server_exceptions=False)

    def _override_user(self, role: str):
        u = User(
            id=uuid.uuid4(),
            email=f"{role}_eval@example.com",
            display_name=f"{role} User",
            password_hash="x",
            role=role,
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: u

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_evaluation_reports_list_detail_and_compare(self):
        self._override_user("analyst")
        res = self.client.get("/api/evaluation/reports")
        self.assertEqual(res.status_code, 200, res.text)
        reports = res.json()["reports"]
        self.assertGreaterEqual(len(reports), 2)
        run_ids = [r["report"]["run_id"] for r in reports]
        detail = self.client.get(f"/api/evaluation/reports/{run_ids[0]}")
        self.assertEqual(detail.status_code, 200)
        comp = self.client.get(
            "/api/evaluation/compare",
            params={"baseline_id": run_ids[-1], "current_id": run_ids[0]},
        )
        self.assertEqual(comp.status_code, 200, comp.text)
        self.assertIn("summary_note", comp.json())

    def test_observability_requires_admin_and_returns_counts(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.all.return_value = []
        mock_db.execute.return_value.scalar.return_value = 0
        app.dependency_overrides[get_db] = lambda: mock_db

        self._override_user("analyst")
        forbidden = self.client.get("/api/system/observability")
        self.assertEqual(forbidden.status_code, 403)

        self._override_user("admin")
        ok = self.client.get("/api/system/observability")
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertEqual(body["database"], "connected")
        self.assertIn("investigations_by_status", body)
        self.assertIn("documents_by_status", body)
        self.assertIn("automation_executions_by_status", body)


if __name__ == "__main__":
    unittest.main()
