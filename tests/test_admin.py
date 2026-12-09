from fastapi.testclient import TestClient

from gym_booking.app import create_app
from gym_booking.config import Settings


def test_admin_bootstrap_is_configured_and_regular_users_are_denied(tmp_path) -> None:
    app = create_app(
        Settings(
            database_path=str(tmp_path / "app.sqlite3"),
            admin_email="admin@example.test",
            registration_enabled=True,
            campus_auth_enabled=False,
        )
    )
    with TestClient(app) as client:
        payload = {"email": "admin@example.test", "password": "correct horse battery"}
        assert client.post("/api/auth/register", json=payload).status_code == 201
        admin_login = client.post("/api/auth/login", json=payload).json()["access_token"]
        assert (
            client.get(
                "/api/admin/users", headers={"Authorization": f"Bearer {admin_login}"}
            ).status_code
            == 200
        )
        regular = {"email": "regular@example.test", "password": "correct horse battery"}
        client.post("/api/auth/register", json=regular)
        regular_login = client.post("/api/auth/login", json=regular).json()["access_token"]
        assert (
            client.get(
                "/api/admin/users", headers={"Authorization": f"Bearer {regular_login}"}
            ).status_code
            == 403
        )
