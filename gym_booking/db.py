from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);
CREATE TABLE IF NOT EXISTS gym_accounts (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    provider TEXT NOT NULL,
    email_ciphertext TEXT NOT NULL,
    password_ciphertext TEXT NOT NULL,
    session_ciphertext TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gym_accounts_user_id ON gym_accounts(user_id);
CREATE TABLE IF NOT EXISTS booking_intents (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    plan_id INTEGER,
    kind TEXT NOT NULL DEFAULT 'automation' CHECK (kind IN ('automation', 'monitoring')),
    provider TEXT NOT NULL,
    service_id TEXT NOT NULL,
    allowance_id TEXT NOT NULL,
    schedule_json TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL DEFAULT 60 CHECK (interval_seconds >= 10),
    max_attempts INTEGER NOT NULL DEFAULT 0 CHECK (max_attempts >= 0),
    enabled INTEGER NOT NULL DEFAULT 1,
    next_run_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_booking_intents_user_id ON booking_intents(user_id);
CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    intent_id INTEGER REFERENCES booking_intents(id) ON DELETE SET NULL,
    provider TEXT NOT NULL,
    provider_reservation_id TEXT,
    selected_date TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'confirmed', 'cancelled', 'uncertain', 'failed')
    ),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, provider, selected_date, start)
);
CREATE INDEX IF NOT EXISTS idx_reservations_user_id ON reservations(user_id);
CREATE TABLE IF NOT EXISTS automation_pauses (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    paused_until TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS booking_attempts (
    id INTEGER PRIMARY KEY,
    intent_id INTEGER NOT NULL REFERENCES booking_intents(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL,
    status TEXT NOT NULL,
    error_kind TEXT,
    message TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(intent_id, attempt_number)
);
CREATE INDEX IF NOT EXISTS idx_booking_attempts_intent_id ON booking_attempts(intent_id);
CREATE TABLE IF NOT EXISTS booking_plans (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    service_id TEXT NOT NULL DEFAULT '1370',
    allowance_id TEXT NOT NULL DEFAULT '8',
    status TEXT NOT NULL DEFAULT 'draft' CHECK (
        status IN ('draft', 'active', 'paused', 'archived')
    ),
    recurrence_mode TEXT NOT NULL CHECK (
        recurrence_mode IN ('selected_weeks', 'date_range', 'indefinite')
    ),
    start_date TEXT NOT NULL,
    end_date TEXT,
    timezone TEXT NOT NULL,
    weekly_template_json TEXT NOT NULL,
    selected_weeks_json TEXT NOT NULL DEFAULT '[]',
    excluded_weeks_json TEXT NOT NULL DEFAULT '[]',
    excluded_dates_json TEXT NOT NULL DEFAULT '[]',
    overrides_json TEXT NOT NULL DEFAULT '{}',
    monitoring_enabled INTEGER NOT NULL DEFAULT 0,
    replacement_enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_booking_plans_user_id ON booking_plans(user_id);
CREATE INDEX IF NOT EXISTS idx_booking_plans_status ON booking_plans(status);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, id);
CREATE TRIGGER IF NOT EXISTS reservation_notification_insert AFTER INSERT ON reservations BEGIN
    INSERT INTO notifications(user_id,type,message,created_at)
    VALUES(NEW.user_id,'reservation',
        NEW.selected_date || ' ' || NEW.start || ': ' || NEW.status,NEW.updated_at);
END;
CREATE TRIGGER IF NOT EXISTS reservation_notification_update AFTER UPDATE OF status ON reservations
WHEN OLD.status != NEW.status BEGIN
    INSERT INTO notifications(user_id,type,message,created_at)
    VALUES(NEW.user_id,'reservation',
        NEW.selected_date || ' ' || NEW.start || ': ' || NEW.status,NEW.updated_at);
END;
CREATE TRIGGER IF NOT EXISTS plan_notification_update AFTER UPDATE OF status ON booking_plans
WHEN OLD.status != NEW.status BEGIN
    INSERT INTO notifications(user_id,type,message,created_at)
    VALUES(NEW.user_id,'plan',NEW.name || ': ' || NEW.status,NEW.updated_at);
END;
"""

POSTGRES_SCHEMA = re.sub(r"(?m)^PRAGMA[^;]+;\s*", "", SCHEMA).split(
    "CREATE TRIGGER IF NOT EXISTS reservation_notification_insert", 1
)[0]
POSTGRES_SCHEMA = POSTGRES_SCHEMA.replace(
    "INTEGER PRIMARY KEY", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"
)
POSTGRES_SCHEMA += """
CREATE OR REPLACE FUNCTION reservation_notification_insert_fn() RETURNS trigger AS $$
BEGIN
  INSERT INTO notifications(user_id,type,message,created_at)
  VALUES(NEW.user_id,'reservation',NEW.selected_date || ' ' || NEW.start || ': ' || NEW.status,
         NEW.updated_at);
  RETURN NEW;
END; $$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION reservation_notification_update_fn() RETURNS trigger AS $$
BEGIN
  IF OLD.status <> NEW.status THEN
    INSERT INTO notifications(user_id,type,message,created_at)
    VALUES(NEW.user_id,'reservation',NEW.selected_date || ' ' || NEW.start || ': ' || NEW.status,
           NEW.updated_at);
  END IF;
  RETURN NEW;
END; $$ LANGUAGE plpgsql;
CREATE OR REPLACE FUNCTION plan_notification_update_fn() RETURNS trigger AS $$
BEGIN
  IF OLD.status <> NEW.status THEN
    INSERT INTO notifications(user_id,type,message,created_at)
    VALUES(NEW.user_id,'plan',NEW.name || ': ' || NEW.status,NEW.updated_at);
  END IF;
  RETURN NEW;
END; $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS reservation_notification_insert ON reservations;
CREATE TRIGGER reservation_notification_insert AFTER INSERT ON reservations
FOR EACH ROW EXECUTE FUNCTION reservation_notification_insert_fn();
DROP TRIGGER IF EXISTS reservation_notification_update ON reservations;
CREATE TRIGGER reservation_notification_update AFTER UPDATE OF status ON reservations
FOR EACH ROW EXECUTE FUNCTION reservation_notification_update_fn();
DROP TRIGGER IF EXISTS plan_notification_update ON booking_plans;
CREATE TRIGGER plan_notification_update AFTER UPDATE OF status ON booking_plans
FOR EACH ROW EXECUTE FUNCTION plan_notification_update_fn();
"""


def utc_now() -> datetime:
    return datetime.now(UTC)


class Database:
    def __init__(self, path: str) -> None:
        self.is_postgres = path.startswith(("postgres://", "postgresql://"))
        self.path = Path(path) if not self.is_postgres else path

    def initialize(self) -> None:
        if self.is_postgres:
            with self.connection() as connection:
                connection.executescript(POSTGRES_SCHEMA)
            return
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript(SCHEMA)
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(booking_intents)")
            }
            if "plan_id" not in columns:
                connection.execute("ALTER TABLE booking_intents ADD COLUMN plan_id INTEGER")
            if "kind" not in columns:
                connection.execute(
                    "ALTER TABLE booking_intents ADD COLUMN kind TEXT NOT NULL DEFAULT 'automation'"
                )
            plan_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(booking_plans)")
            }
            if "service_id" not in plan_columns:
                connection.execute(
                    "ALTER TABLE booking_plans ADD COLUMN service_id TEXT NOT NULL DEFAULT '1370'"
                )
            if "allowance_id" not in plan_columns:
                connection.execute(
                    "ALTER TABLE booking_plans ADD COLUMN allowance_id TEXT NOT NULL DEFAULT '8'"
                )

    def ping(self) -> None:
        with self.connection() as connection:
            connection.execute("SELECT 1").fetchone()

    @staticmethod
    def _returned_id(cursor) -> int:
        """Read an INSERT ... RETURNING id row from SQLite or psycopg."""
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("insert did not return an id")
        if isinstance(row, dict):
            return int(row["id"])
        return int(row[0])

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            raw = psycopg.connect(self.path, autocommit=True, row_factory=dict_row)

            class PostgresConnection:
                def execute(self, query, params=()):
                    return raw.execute(query.replace("?", "%s"), params)

                def executescript(self, script):
                    statements = re.split(r";(?=\\s*(?:CREATE|DROP|ALTER|INSERT|UPDATE))", script)
                    for statement in statements:
                        statement = statement.strip()
                        if statement:
                            raw.execute(statement)

            try:
                yield PostgresConnection()
            finally:
                raw.close()
            return
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
        finally:
            connection.close()

    def create_user(self, email: str, password_hash: str) -> sqlite3.Row:
        now = utc_now().isoformat()
        with self.connection() as connection:
            cursor = connection.execute(
                "INSERT INTO users(email, password_hash, created_at) VALUES (?, ?, ?) RETURNING id",
                (email, password_hash, now),
            )
            row = connection.execute(
                "SELECT id, email, role, is_active, created_at FROM users WHERE id = ?",
                (self._returned_id(cursor),),
            ).fetchone()
            if row is None:
                raise RuntimeError("new user was not persisted")
            return row

    def get_user_by_email(self, email: str) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

    def get_user_by_id(self, user_id: int) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                "SELECT id, email, role, is_active, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()

    def update_user_password(self, user_id: int, password_hash: str) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
            )

    def list_users(self) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT id, email, role, is_active, created_at FROM users ORDER BY id"
                )
            )

    def create_session(self, token_hash: str, user_id: int, ttl_seconds: int) -> datetime:
        now = utc_now()
        expires = now + timedelta(seconds=ttl_seconds)
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO sessions(token_hash, user_id, expires_at, created_at)
                   VALUES (?, ?, ?, ?)""",
                (token_hash, user_id, expires.isoformat(), now.isoformat()),
            )
        return expires

    def get_session_user(self, token_hash: str) -> sqlite3.Row | None:
        now = utc_now().isoformat()
        with self.connection() as connection:
            row = connection.execute(
                """SELECT users.id, users.email, users.role, users.is_active, users.created_at
                   FROM sessions JOIN users ON users.id = sessions.user_id
                   WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
                (token_hash, now),
            ).fetchone()
            return row

    def save_gym_account(
        self,
        user_id: int,
        provider: str,
        email_ciphertext: str,
        password_ciphertext: str,
        session_ciphertext: str | None = None,
    ) -> sqlite3.Row:
        now = utc_now().isoformat()
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO gym_accounts(
                    user_id, provider, email_ciphertext, password_ciphertext,
                    session_ciphertext, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    provider=excluded.provider,
                    email_ciphertext=excluded.email_ciphertext,
                    password_ciphertext=excluded.password_ciphertext,
                    session_ciphertext=excluded.session_ciphertext,
                    updated_at=excluded.updated_at""",
                (
                    user_id,
                    provider,
                    email_ciphertext,
                    password_ciphertext,
                    session_ciphertext,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                """SELECT id, user_id, provider, created_at, updated_at
                   FROM gym_accounts WHERE user_id = ?""",
                (user_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("gym account was not persisted")
            return row

    def get_gym_account(self, user_id: int) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                "SELECT * FROM gym_accounts WHERE user_id = ?", (user_id,)
            ).fetchone()

    def delete_gym_account(self, user_id: int) -> bool:
        with self.connection() as connection:
            result = connection.execute("DELETE FROM gym_accounts WHERE user_id = ?", (user_id,))
            return result.rowcount == 1

    def create_booking_intent(
        self,
        user_id: int,
        provider: str,
        service_id: str,
        allowance_id: str,
        schedule_json: str,
        interval_seconds: int,
        max_attempts: int,
        next_run_at: str | None,
        plan_id: int | None = None,
        kind: str = "automation",
    ) -> sqlite3.Row:
        now = utc_now().isoformat()
        with self.connection() as connection:
            cursor = connection.execute(
                """INSERT INTO booking_intents(
                    user_id, plan_id, kind, provider, service_id, allowance_id, schedule_json,
                    interval_seconds, max_attempts, next_run_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                (
                    user_id,
                    plan_id,
                    kind,
                    provider,
                    service_id,
                    allowance_id,
                    schedule_json,
                    interval_seconds,
                    max_attempts,
                    next_run_at,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM booking_intents WHERE id = ?", (self._returned_id(cursor),)
            ).fetchone()
            if row is None:
                raise RuntimeError("booking intent was not persisted")
            return row

    def list_plan_intents(self, user_id: int, plan_id: int) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM booking_intents WHERE user_id = ? AND plan_id = ? ORDER BY id",
                    (user_id, plan_id),
                )
            )

    def list_monitoring_intents(self, user_id: int) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM booking_intents WHERE user_id = ? AND kind = 'monitoring' "
                    "ORDER BY id DESC",
                    (user_id,),
                )
            )

    def set_plan_intents_enabled(self, user_id: int, plan_id: int, enabled: bool) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE booking_intents SET enabled = ?, updated_at = ? "
                "WHERE user_id = ? AND plan_id = ? AND NOT EXISTS "
                "(SELECT 1 FROM booking_attempts "
                "WHERE booking_attempts.intent_id = booking_intents.id)",
                (int(enabled), utc_now().isoformat(), user_id, plan_id),
            )

    def create_booking_plan(
        self,
        user_id: int,
        name: str,
        service_id: str,
        allowance_id: str,
        status: str,
        recurrence_mode: str,
        start_date: str,
        end_date: str | None,
        timezone: str,
        weekly_template_json: str,
        selected_weeks_json: str,
        excluded_weeks_json: str,
        excluded_dates_json: str,
        overrides_json: str,
        monitoring_enabled: bool,
        replacement_enabled: bool,
    ) -> sqlite3.Row:
        now = utc_now().isoformat()
        with self.connection() as connection:
            cursor = connection.execute(
                """INSERT INTO booking_plans(
                    user_id, name, service_id, allowance_id, status, recurrence_mode,
                    start_date, end_date,
                    timezone, weekly_template_json, selected_weeks_json,
                    excluded_weeks_json, excluded_dates_json, overrides_json,
                    monitoring_enabled, replacement_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                (
                    user_id,
                    name,
                    service_id,
                    allowance_id,
                    status,
                    recurrence_mode,
                    start_date,
                    end_date,
                    timezone,
                    weekly_template_json,
                    selected_weeks_json,
                    excluded_weeks_json,
                    excluded_dates_json,
                    overrides_json,
                    int(monitoring_enabled),
                    int(replacement_enabled),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM booking_plans WHERE id = ?", (self._returned_id(cursor),)
            ).fetchone()
            if row is None:
                raise RuntimeError("booking plan was not persisted")
            return row

    def get_booking_plan(self, user_id: int, plan_id: int) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                "SELECT * FROM booking_plans WHERE id = ? AND user_id = ?",
                (plan_id, user_id),
            ).fetchone()

    def list_booking_plans(self, user_id: int) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM booking_plans WHERE user_id = ? AND status != 'archived' "
                    "ORDER BY created_at DESC",
                    (user_id,),
                )
            )

    def list_active_booking_plans(self) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM booking_plans WHERE status = 'active' "
                    "AND recurrence_mode = 'indefinite' ORDER BY id"
                )
            )

    def update_booking_plan_status(self, user_id: int, plan_id: int, status: str) -> bool:
        with self.connection() as connection:
            result = connection.execute(
                "UPDATE booking_plans SET status = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (status, utc_now().isoformat(), plan_id, user_id),
            )
            return result.rowcount == 1

    def archive_booking_plan(self, user_id: int, plan_id: int) -> bool:
        return self.update_booking_plan_status(user_id, plan_id, "archived")

    def duplicate_booking_plan(self, user_id: int, plan_id: int, name: str) -> sqlite3.Row | None:
        source = self.get_booking_plan(user_id, plan_id)
        if source is None:
            return None
        return self.create_booking_plan(
            user_id,
            name,
            source["service_id"],
            source["allowance_id"],
            "draft",
            source["recurrence_mode"],
            source["start_date"],
            source["end_date"],
            source["timezone"],
            source["weekly_template_json"],
            source["selected_weeks_json"],
            source["excluded_weeks_json"],
            source["excluded_dates_json"],
            source["overrides_json"],
            bool(source["monitoring_enabled"]),
            bool(source["replacement_enabled"]),
        )

    def list_booking_intents(self, user_id: int) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM booking_intents WHERE user_id = ? ORDER BY id", (user_id,)
                )
            )

    def get_booking_intent(self, user_id: int, intent_id: int) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                "SELECT * FROM booking_intents WHERE id = ? AND user_id = ?",
                (intent_id, user_id),
            ).fetchone()

    def update_booking_intent(
        self,
        user_id: int,
        intent_id: int,
        schedule_json: str,
        interval_seconds: int,
        max_attempts: int,
        next_run_at: str | None,
    ) -> bool:
        with self.connection() as connection:
            result = connection.execute(
                """UPDATE booking_intents SET schedule_json=?, interval_seconds=?,
                   max_attempts=?, next_run_at=?, updated_at=?
                   WHERE id=? AND user_id=? AND enabled=1""",
                (
                    schedule_json,
                    interval_seconds,
                    max_attempts,
                    next_run_at,
                    utc_now().isoformat(),
                    intent_id,
                    user_id,
                ),
            )
            return result.rowcount == 1

    def set_intent_enabled(self, user_id: int, intent_id: int, enabled: bool) -> bool:
        with self.connection() as connection:
            result = connection.execute(
                """UPDATE booking_intents SET enabled = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (int(enabled), utc_now().isoformat(), intent_id, user_id),
            )
            return result.rowcount == 1

    def list_reservations(self, user_id: int) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM reservations WHERE user_id = ? ORDER BY selected_date, start",
                    (user_id,),
                )
            )

    def record_reservation(
        self,
        user_id: int,
        intent_id: int | None,
        provider: str,
        provider_reservation_id: str | None,
        selected_date: str,
        start: str,
        end: str | None,
        reservation_status: str,
    ) -> sqlite3.Row:
        now = utc_now().isoformat()
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO reservations(
                    user_id, intent_id, provider, provider_reservation_id,
                    selected_date, start, end, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, provider, selected_date, start) DO UPDATE SET
                    provider_reservation_id=excluded.provider_reservation_id,
                    end=excluded.end, status=excluded.status, updated_at=excluded.updated_at""",
                (
                    user_id,
                    intent_id,
                    provider,
                    provider_reservation_id,
                    selected_date,
                    start,
                    end,
                    reservation_status,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                """SELECT * FROM reservations WHERE user_id = ? AND provider = ?
                   AND selected_date = ? AND start = ?""",
                (user_id, provider, selected_date, start),
            ).fetchone()
            if row is None:
                raise RuntimeError("reservation was not persisted")
            return row

    def reservation_exists(self, user_id: int, provider: str, selected_date: str) -> bool:
        with self.connection() as connection:
            row = connection.execute(
                """SELECT 1 FROM reservations WHERE user_id = ? AND provider = ?
                   AND selected_date = ? AND status IN ('pending', 'confirmed', 'uncertain')""",
                (user_id, provider, selected_date),
            ).fetchone()
            return row is not None

    def set_pause(self, user_id: int, paused_until: str | None) -> None:
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO automation_pauses(user_id, paused_until, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET paused_until=excluded.paused_until,
                   updated_at=excluded.updated_at""",
                (user_id, paused_until, utc_now().isoformat()),
            )

    def edit_plan(self, user_id: int, plan_id: int, plan: dict) -> bool:
        import json

        with self.connection() as connection:
            cursor = connection.execute(
                """UPDATE booking_plans SET name=?, service_id=?, allowance_id=?, recurrence_mode=?,
                start_date=?, end_date=?,
                timezone=?, weekly_template_json=?, selected_weeks_json=?, excluded_weeks_json=?,
                excluded_dates_json=?, overrides_json=?, monitoring_enabled=?,
                replacement_enabled=?,
                updated_at=? WHERE user_id=? AND id=? AND status IN ('draft','paused')""",
                (
                    plan["name"],
                    plan["service_id"],
                    plan["allowance_id"],
                    plan["recurrence_mode"],
                    plan["start_date"],
                    plan["end_date"],
                    plan["timezone"],
                    json.dumps(plan["weekly_template"]),
                    json.dumps(plan["selected_weeks"]),
                    json.dumps(plan["excluded_weeks"]),
                    json.dumps(plan["excluded_dates"]),
                    json.dumps(plan["overrides"]),
                    plan["monitoring_enabled"],
                    plan["replacement_enabled"],
                    utc_now().isoformat(),
                    user_id,
                    plan_id,
                ),
            )
            if cursor.rowcount:
                connection.execute(
                    "UPDATE booking_intents SET plan_id=NULL WHERE user_id=? AND plan_id=? "
                    "AND enabled=0",
                    (user_id, plan_id),
                )
            return bool(cursor.rowcount)

    def clear_pause(self, user_id: int) -> None:
        with self.connection() as connection:
            connection.execute("DELETE FROM automation_pauses WHERE user_id = ?", (user_id,))

    def list_notifications(self, user_id: int) -> list[sqlite3.Row]:
        with self.connection() as connection:
            return list(
                connection.execute(
                    "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 500",
                    (user_id,),
                )
            )

    def create_notification(self, user_id: int, notification_type: str, message: str) -> None:
        """Insert one user notification, suppressing duplicate worker alerts."""
        with self.connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM notifications WHERE user_id=? AND type=? AND message=? LIMIT 1",
                (user_id, notification_type, message),
            ).fetchone()
            if exists is None:
                connection.execute(
                    "INSERT INTO notifications(user_id,type,message,created_at) VALUES (?,?,?,?)",
                    (user_id, notification_type, message, utc_now().isoformat()),
                )

    def read_notifications(self, user_id: int, notification_id: int | None = None) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL "
                "AND (? IS NULL OR id = ?)",
                (utc_now().isoformat(), user_id, notification_id, notification_id),
            )

    def monitoring_activity(self, user_id: int, intent_id: int) -> dict:
        with self.connection() as connection:
            rows = list(
                connection.execute(
                    "SELECT a.* FROM booking_attempts a JOIN booking_intents i ON i.id=a.intent_id "
                    "WHERE i.user_id=? AND i.id=? ORDER BY a.id DESC",
                    (user_id, intent_id),
                )
            )
        return {"checks": len(rows), "last_check": dict(rows[0]) if rows else None}

    def get_pause(self, user_id: int) -> sqlite3.Row | None:
        with self.connection() as connection:
            return connection.execute(
                "SELECT * FROM automation_pauses WHERE user_id = ?", (user_id,)
            ).fetchone()

    def list_due_intents(self, now: datetime) -> list[sqlite3.Row]:
        now_text = now.isoformat()
        with self.connection() as connection:
            return list(
                connection.execute(
                    """SELECT * FROM booking_intents WHERE enabled = 1
                   AND (next_run_at IS NULL OR next_run_at <= ?) ORDER BY id""",
                    (now_text,),
                )
            )

    def reschedule_intent(self, intent_id: int, next_run_at: str | None, enabled: bool) -> None:
        with self.connection() as connection:
            connection.execute(
                """UPDATE booking_intents SET next_run_at = ?, enabled = ?, updated_at = ?
                   WHERE id = ?""",
                (next_run_at, int(enabled), utc_now().isoformat(), intent_id),
            )

    def update_intent_schedule(self, intent_id: int, schedule_json: str) -> None:
        with self.connection() as connection:
            connection.execute(
                "UPDATE booking_intents SET schedule_json = ?, updated_at = ? WHERE id = ?",
                (schedule_json, utc_now().isoformat(), intent_id),
            )

    def record_attempt(
        self,
        intent_id: int,
        attempt_number: int,
        attempt_status: str,
        error_kind: str | None = None,
        message: str | None = None,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """INSERT INTO booking_attempts(
                    intent_id, attempt_number, status, error_kind, message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(intent_id, attempt_number) DO NOTHING""",
                (
                    intent_id,
                    attempt_number,
                    attempt_status,
                    error_kind,
                    message,
                    utc_now().isoformat(),
                ),
            )

    def attempt_count(self, intent_id: int) -> int:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM booking_attempts WHERE intent_id = ?", (intent_id,)
            ).fetchone()
            return int(row["total"])
