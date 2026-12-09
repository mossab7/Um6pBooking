from __future__ import annotations

from datetime import date, timedelta

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from gym_booking.app import create_app
from gym_booking.config import Settings
from gym_booking.security import decrypt_secret


def make_settings(path, key: str | None = None) -> Settings:
    return Settings(
        database_path=str(path),
        encryption_key=key or Fernet.generate_key().decode(),
        registration_enabled=True,
        campus_auth_enabled=False,
    )


def register_and_login(client: TestClient, email: str) -> str:
    password = "correct horse battery"
    assert (
        client.post("/api/auth/register", json={"email": email, "password": password}).status_code
        == 201
    )
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def test_health_and_registration_are_local_and_dry_run(tmp_path) -> None:
    app = create_app(
        Settings(
            database_path=str(tmp_path / "app.sqlite3"),
            registration_enabled=True,
            campus_auth_enabled=False,
        )
    )

    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["dry_run"] is True

        registered = client.post(
            "/api/auth/register",
            json={"email": "person@example.test", "password": "correct horse battery"},
        )
        assert registered.status_code == 201
        assert registered.json()["user"]["email"] == "person@example.test"
        assert client.get("/").status_code == 200
        assert "Booking" in client.get("/").text


def test_unreadable_credentials_are_not_reported_as_invalid_date(tmp_path) -> None:
    app = create_app(make_settings(tmp_path / "app.sqlite3"))
    with TestClient(app) as client:
        token = register_and_login(client, "connection@example.test")
        headers = {"Authorization": f"Bearer {token}"}
        user = client.get("/api/auth/me", headers=headers).json()["user"]
        from gym_booking.security import encrypt_secret

        old_key = Fernet.generate_key().decode()
        app.state.database.save_gym_account(
            user["id"],
            "better-campus",
            encrypt_secret("student@example.test", old_key),
            encrypt_secret("password-for-fixture", old_key),
        )
        response = client.post(
            "/api/availability", headers=headers, json={"date": date.today().isoformat()}
        )
        assert response.status_code == 409
        assert "Reconnect" in response.json()["detail"]
        invalid = client.post("/api/availability", headers=headers, json={"date": "08/12/2026"})
        assert invalid.status_code == 422


def test_ineligible_provider_requests_are_rejected_before_authentication(tmp_path) -> None:
    app = create_app(make_settings(tmp_path / "window.sqlite3"))
    with TestClient(app) as client:
        token = register_and_login(client, "window@example.test")
        headers = {"Authorization": f"Bearer {token}"}
        target = date.today() + timedelta(days=15)
        while target.weekday() == 6:
            target += timedelta(days=1)
        future = client.post(
            "/api/availability", headers=headers, json={"date": target.isoformat()}
        )
        assert future.status_code == 409
        assert future.json()["detail"]["opening_date"] == (
            target - timedelta(days=14)
        ).isoformat()
        sunday_delta = (6 - date.today().weekday()) % 7 or 7
        sunday = client.post(
            "/api/availability",
            headers=headers,
            json={"date": (date.today() + timedelta(days=sunday_delta)).isoformat()},
        )
        assert sunday.status_code == 422
        assert sunday.json()["detail"] == "weekday is not bookable"


def test_login_returns_session_and_scopes_me(tmp_path) -> None:
    app = create_app(
        Settings(
            database_path=str(tmp_path / "app.sqlite3"),
            registration_enabled=True,
            campus_auth_enabled=False,
        )
    )

    with TestClient(app) as client:
        client.post(
            "/api/auth/register",
            json={"email": "person@example.test", "password": "correct horse battery"},
        )
        login = client.post(
            "/api/auth/login",
            json={"email": "person@example.test", "password": "correct horse battery"},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]

        me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["user"]["email"] == "person@example.test"

        denied = client.get("/api/auth/me")
        assert denied.status_code == 401


def test_duplicate_registration_and_bad_login_are_rejected(tmp_path) -> None:
    app = create_app(
        Settings(
            database_path=str(tmp_path / "app.sqlite3"),
            registration_enabled=True,
            campus_auth_enabled=False,
        )
    )

    with TestClient(app) as client:
        payload = {"email": "person@example.test", "password": "correct horse battery"}
        assert client.post("/api/auth/register", json=payload).status_code == 201
        assert client.post("/api/auth/register", json=payload).status_code == 409
        assert (
            client.post(
                "/api/auth/login",
                json={"email": payload["email"], "password": "wrong password"},
            ).status_code
            == 401
        )


def test_registration_is_disabled_by_default(tmp_path) -> None:
    app = create_app(Settings(database_path=str(tmp_path / "app.sqlite3")))
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/register",
            json={"email": "student@student.1337.ma", "password": "correct horse battery"},
        )
        assert response.status_code == 403


def test_gym_account_is_encrypted_and_never_returned(tmp_path) -> None:
    key = Fernet.generate_key().decode()
    app = create_app(make_settings(tmp_path / "app.sqlite3", key))

    with TestClient(app) as client:
        token = register_and_login(client, "person@example.test")
        headers = {"Authorization": f"Bearer {token}"}
        payload = {
            "provider": "better-campus",
            "email": "campus@example.test",
            "password": "campus secret",
        }
        saved = client.put("/api/gym-account", json=payload, headers=headers)
        assert saved.status_code == 200
        assert saved.json()["account"]["email"] == "ca***"
        assert "password" not in saved.text

        configured = client.get("/api/gym-account", headers=headers)
        assert configured.status_code == 200
        assert configured.json()["account"]["configured"] is True
        assert "ciphertext" not in configured.text
        row = app.state.database.get_gym_account(1)
        assert row is not None
        assert row["email_ciphertext"] != payload["email"]
        assert row["password_ciphertext"] != payload["password"]
        assert decrypt_secret(row["email_ciphertext"], key) == payload["email"]
        assert decrypt_secret(row["password_ciphertext"], key) == payload["password"]


def test_gym_accounts_are_isolated_between_users(tmp_path) -> None:
    app = create_app(make_settings(tmp_path / "app.sqlite3"))

    with TestClient(app) as client:
        first = register_and_login(client, "one@example.test")
        second = register_and_login(client, "two@example.test")
        assert (
            client.put(
                "/api/gym-account",
                json={"provider": "campus", "email": "one@campus.test", "password": "secret"},
                headers={"Authorization": f"Bearer {first}"},
            ).status_code
            == 200
        )
        second_headers = {"Authorization": f"Bearer {second}"}
        assert client.get("/api/gym-account", headers=second_headers).json() == {"account": None}
        assert client.delete("/api/gym-account", headers=second_headers).json() == {
            "deleted": False
        }


def test_gym_account_requires_encryption_configuration(tmp_path) -> None:
    app = create_app(
        Settings(
            database_path=str(tmp_path / "app.sqlite3"),
            encryption_key=None,
            registration_enabled=True,
            campus_auth_enabled=False,
        )
    )

    with TestClient(app) as client:
        token = register_and_login(client, "person@example.test")
        response = client.put(
            "/api/gym-account",
            json={"provider": "campus", "email": "a@b.test", "password": "secret"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 503


def test_booking_intents_pause_resume_and_reservations_are_user_scoped(tmp_path) -> None:
    app = create_app(make_settings(tmp_path / "app.sqlite3"))
    with TestClient(app) as client:
        first = register_and_login(client, "one@example.test")
        second = register_and_login(client, "two@example.test")
        first_headers = {"Authorization": f"Bearer {first}"}
        response = client.post(
            "/api/booking-intents",
            headers=first_headers,
            json={
                "provider": "better-campus",
                    "selected_date": date.today().isoformat(),
                "preferred_starts": ["18:00", "19:00"],
                "interval_seconds": 60,
            },
        )
        assert response.status_code == 201
        intent_id = response.json()["intent"]["id"]
        assert len(client.get("/api/booking-intents", headers=first_headers).json()["intents"]) == 1
        assert client.post(
            f"/api/booking-intents/{intent_id}/pause", headers=first_headers
        ).json() == {"paused": True}
        assert client.post(
            f"/api/booking-intents/{intent_id}/resume", headers=first_headers
        ).json() == {"resumed": True}
        second_headers = {"Authorization": f"Bearer {second}"}
        assert client.get("/api/booking-intents", headers=second_headers).json() == {"intents": []}
        assert client.get("/api/reservations", headers=second_headers).json() == {
            "reservations": []
        }


def test_advance_booking_is_persisted_with_opening_estimate_and_can_be_edited_or_cancelled(
    tmp_path,
) -> None:
    app = create_app(make_settings(tmp_path / "advance.sqlite3"))
    target = date.today() + timedelta(days=20)
    while target.weekday() in (5, 6):
        target += timedelta(days=1)
    with TestClient(app) as client:
        token = register_and_login(client, "advance@example.test")
        headers = {"Authorization": f"Bearer {token}"}
        response = client.post(
            "/api/scheduled-bookings",
            headers=headers,
            json={
                "provider": "better-campus",
                "selected_date": target.isoformat(),
                "preferred_starts": ["18:00", "20:00"],
                "interval_seconds": 60,
            },
        )
        assert response.status_code == 201
        intent = response.json()["intent"]
        assert intent["state"] == "waiting_to_open"
        assert intent["target_date"] == target.isoformat()
        assert intent["opening_date"] == (target - timedelta(days=14)).isoformat()
        assert intent["opening_at"]
        assert intent["opening_estimate"] == "estimated"

        duplicate = client.post(
            "/api/scheduled-bookings",
            headers=headers,
            json={
                "provider": "better-campus",
                "selected_date": target.isoformat(),
                "preferred_starts": ["18:00", "20:00"],
            },
        )
        assert duplicate.status_code == 409

        edited = client.put(
            f"/api/scheduled-bookings/{intent['id']}",
            headers=headers,
            json={
                "selected_date": (target + timedelta(days=1)).isoformat(),
                "preferred_starts": ["19:00"],
                "interval_seconds": 120,
                "max_attempts": 3,
            },
        )
        assert edited.status_code == 200
        assert edited.json()["intent"]["preferred_starts"] == ["19:00"]
        assert edited.json()["intent"]["target_date"] == (target + timedelta(days=1)).isoformat()

        cancelled = client.post(
            f"/api/scheduled-bookings/{intent['id']}/cancel", headers=headers
        )
        assert cancelled.status_code == 200
        listed = client.get("/api/booking-intents", headers=headers).json()["intents"]
        assert listed[0]["enabled"] is False


def test_booking_plans_preview_duplicate_and_user_isolation(tmp_path) -> None:
    app = create_app(make_settings(tmp_path / "app.sqlite3"))
    with TestClient(app) as client:
        first = register_and_login(client, "one@example.test")
        second = register_and_login(client, "two@example.test")
        headers = {"Authorization": f"Bearer {first}"}
        payload = {
            "name": "December gym plan",
            "service_id": "1370",
            "allowance_id": "35",
            "recurrence_mode": "selected_weeks",
            "start_date": "2026-12-07",
            "selected_weeks": ["2026-W50", "2026-W52"],
            "weekly_template": {"0": ["18:00", "19:00"], "2": ["20:00"]},
            "monitoring_enabled": True,
        }
        created = client.post("/api/booking-plans", json=payload, headers=headers)
        assert created.status_code == 201
        plan = created.json()["plan"]
        assert plan["status"] == "draft"
        assert plan["service_id"] == "1370"
        assert plan["allowance_id"] == "35"
        assert len(created.json()["preview"]) == 4
        plan_id = plan["id"]

        assert client.get(
            "/api/booking-plans", headers={"Authorization": f"Bearer {second}"}
        ).json() == {"plans": []}
        duplicate = client.post(
            f"/api/booking-plans/{plan_id}/duplicate",
            json={"name": "Copy"},
            headers=headers,
        )
        assert duplicate.status_code == 201
        assert duplicate.json()["plan"]["status"] == "draft"
        assert duplicate.json()["plan"]["id"] != plan_id

        activated = client.post(
            f"/api/booking-plans/{plan_id}/status",
            json={"status": "active"},
            headers=headers,
        )
        assert activated.json()["plan"]["status"] == "active"
        assert len(app.state.database.list_plan_intents(1, plan_id)) == 4
        assert {
            (row["service_id"], row["allowance_id"])
            for row in app.state.database.list_plan_intents(1, plan_id)
        } == {("1370", "35")}
        assert (
            client.post(
                f"/api/booking-plans/{plan_id}/status",
                json={"status": "paused"},
                headers=headers,
            ).status_code
            == 200
        )
        assert not any(
            intent["enabled"] for intent in app.state.database.list_plan_intents(1, plan_id)
        )
        assert (
            client.get(
                f"/api/booking-plans/{plan_id}/preview",
                headers={"Authorization": f"Bearer {second}"},
            ).status_code
            == 404
        )


def test_monitoring_is_persistent_deduplicated_and_cancelable(tmp_path) -> None:
    app = create_app(make_settings(tmp_path / "app.sqlite3"))
    with TestClient(app) as client:
        token = register_and_login(client, "one@example.test")
        headers = {"Authorization": f"Bearer {token}"}
        payload = {"date": date.today().isoformat(), "start": "18:00"}
        first = client.post("/api/monitoring", json=payload, headers=headers)
        assert first.status_code == 201
        assert first.json()["duplicate"] is False
        intent_id = first.json()["monitoring"]["id"]
        second = client.post("/api/monitoring", json=payload, headers=headers)
        assert second.status_code == 201
        assert second.json()["duplicate"] is True
        assert len(client.get("/api/monitoring", headers=headers).json()["monitoring"]) == 1
        cancelled = client.post(f"/api/monitoring/{intent_id}/cancel", headers=headers)
        assert cancelled.json() == {"cancelled": True}
        assert (
            client.get("/api/monitoring", headers=headers).json()["monitoring"][0]["enabled"]
            is False
        )
