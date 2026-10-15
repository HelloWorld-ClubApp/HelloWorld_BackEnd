import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import dependencies
from app.core.database import get_async_db, get_db


class DatabaseDependencyTests(unittest.TestCase):
    def test_authentication_and_route_share_one_sync_session(self):
        self.assertIs(dependencies.get_db, get_db)
        self.assertIs(dependencies.get_async_db, get_async_db)

        app = FastAPI()
        created_sessions = []
        closed_sessions = []
        authentication_sessions = []

        def override_get_db():
            session = object()
            created_sessions.append(session)
            try:
                yield session
            finally:
                closed_sessions.append(session)

        def fake_get_user_from_access_token(db, token):
            authentication_sessions.append(db)
            return SimpleNamespace(id=1, is_deleted=False)

        @app.get("/session-check")
        def session_check(
            db=Depends(get_db),
            current_user=Depends(dependencies.get_current_user),
        ):
            return {
                "same_session": db is authentication_sessions[0],
                "user_id": current_user.id,
            }

        app.dependency_overrides[get_db] = override_get_db
        with patch.object(
            dependencies,
            "get_user_from_access_token",
            side_effect=fake_get_user_from_access_token,
        ):
            with TestClient(app) as client:
                response = client.get(
                    "/session-check",
                    headers={"Authorization": "Bearer test-token"},
                )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"same_session": True, "user_id": 1})
        self.assertEqual(len(created_sessions), 1)
        self.assertEqual(authentication_sessions, created_sessions)
        self.assertEqual(closed_sessions, created_sessions)


if __name__ == "__main__":
    unittest.main()
