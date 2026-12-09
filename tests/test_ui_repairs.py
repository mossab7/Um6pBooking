from datetime import date

from fastapi.testclient import TestClient
from test_app import make_settings, register_and_login

from gym_booking.app import create_app
from gym_booking.providers import BetterCampusProvider


def test_definitions_do_not_require_availability_fields():
    provider = BetterCampusProvider(
        "fixture",
        "fixture",
        transport=lambda *args: (
            200,
            {},
            b'{"id":"1","resource":"gym","start":"18:00","end":"20:00"}',
        ),
    )
    assert provider.session_definitions(date(2026, 12, 8)) == [{"start": "18:00", "end": "20:00"}]


def test_notifications_and_resume_are_user_scoped(tmp_path):
    app = create_app(make_settings(tmp_path / "test.sqlite3"))
    with TestClient(app) as client:
        a = {"Authorization": "Bearer " + register_and_login(client, "a@example.test")}
        b = {"Authorization": "Bearer " + register_and_login(client, "b@example.test")}
        uid = client.get("/api/auth/me", headers=a).json()["user"]["id"]
        app.state.database.record_reservation(
            uid, None, "fixture", "fixture", "2026-12-08", "18:00", "20:00", "confirmed"
        )
        notes = client.get("/api/notifications", headers=a).json()["notifications"]
        assert len(notes) == 1
        assert client.get("/api/notifications", headers=b).json()["notifications"] == []
        client.post(f"/api/notifications/{notes[0]['id']}/read", headers=b)
        assert (
            client.get("/api/notifications", headers=a).json()["notifications"][0]["read_at"]
            is None
        )
        client.post("/api/notifications/read-all", headers=a)
        assert client.get("/api/notifications", headers=a).json()["notifications"][0]["read_at"]
        client.post("/api/automation/pause", headers=a)
        assert app.state.database.get_pause(uid) is not None
        client.delete("/api/automation/pause", headers=b)
        assert app.state.database.get_pause(uid) is not None
        client.delete("/api/automation/pause", headers=a)
        assert app.state.database.get_pause(uid) is None


def test_plan_edits_require_ownership_and_pause(tmp_path):
    app = create_app(make_settings(tmp_path / "plans.sqlite3"))
    with TestClient(app) as client:
        a = {"Authorization": "Bearer " + register_and_login(client, "a@example.test")}
        b = {"Authorization": "Bearer " + register_and_login(client, "b@example.test")}
        payload = {
            "name": "Routine",
            "recurrence_mode": "date_range",
            "start_date": "2026-12-07",
            "end_date": "2026-12-20",
            "weekly_template": {"0": ["18:00", "20:00"]},
            "excluded_weeks": ["2026-W51"],
        }
        created = client.post("/api/booking-plans", headers=a, json=payload).json()
        assert len(created["preview"]) == 1
        path = "/api/booking-plans/" + str(created["plan"]["id"])
        assert client.put(path, headers=b, json=payload).status_code == 404
        client.post(path + "/status", headers=a, json={"status": "active"})
        assert client.put(path, headers=a, json=payload).status_code == 409
        client.post(path + "/status", headers=a, json={"status": "paused"})
        payload["weekly_template"] = {"2": ["10:00"]}
        assert client.put(path, headers=a, json=payload).status_code == 200
        preview = client.get(path + "/preview", headers=a).json()["preview"]
        assert preview[0]["date"] == "2026-12-09"
        assert preview[0]["preferred_starts"] == ["10:00"]
