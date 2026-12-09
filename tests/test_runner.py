from gym_booking.config import Settings
from gym_booking.runner import build_worker


def test_build_worker_initializes_shared_database(tmp_path) -> None:
    settings = Settings(
        database_path=str(tmp_path / "worker.sqlite3"),
        encryption_key="invalid-until-a-provider-is-used",
        campus_auth_enabled=False,
        dry_run=True,
    )

    worker = build_worker(settings)

    assert worker.database.path == tmp_path / "worker.sqlite3"
    assert worker.run_once() == 0
