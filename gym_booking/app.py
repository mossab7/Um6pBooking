from __future__ import annotations

import json
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .config import Settings
from .db import Database
from .eligibility import BookingEligibilityPolicy
from .plans import preview_plan, validate_plan
from .providers import BetterCampusProvider, ProviderError
from .scheduler import encode_schedule, parse_schedule
from .security import (
    decrypt_secret,
    encrypt_secret,
    hash_password,
    hash_session_token,
    new_session_token,
    verify_password,
)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)


class GymAccountInput(BaseModel):
    provider: str = Field(min_length=1, max_length=64)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class BookingIntentInput(BaseModel):
    provider: str = Field(min_length=1, max_length=64)
    service_id: str = Field(default="1370", min_length=1, max_length=64)
    allowance_id: str = Field(default="8", min_length=1, max_length=64)
    selected_date: str | None = None
    weekday: int | None = Field(default=None, ge=0, le=6)
    preferred_starts: list[str] = Field(min_length=1, max_length=24)
    opening_time: str | None = None
    timezone: str | None = None
    interval_seconds: int = Field(default=60, ge=10, le=86400)
    max_attempts: int = Field(default=0, ge=0, le=1000)


class BookingIntentUpdate(BaseModel):
    selected_date: str | None = None
    weekday: int | None = Field(default=None, ge=0, le=6)
    preferred_starts: list[str] = Field(min_length=1, max_length=24)
    opening_time: str | None = None
    timezone: str | None = None
    interval_seconds: int = Field(default=60, ge=10, le=86400)
    max_attempts: int = Field(default=0, ge=0, le=1000)


class BookingPlanInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    service_id: str = Field(default="1370", min_length=1, max_length=64)
    allowance_id: str = Field(default="8", min_length=1, max_length=64)
    recurrence_mode: str
    start_date: str
    end_date: str | None = None
    timezone: str | None = None
    weekly_template: dict[str, list[str]]
    selected_weeks: list[str] = Field(default_factory=list, max_length=1000)
    excluded_weeks: list[str] = Field(default_factory=list, max_length=1000)
    excluded_dates: list[str] = Field(default_factory=list, max_length=5000)
    overrides: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    monitoring_enabled: bool = False
    replacement_enabled: bool = False


class PlanStatusInput(BaseModel):
    status: str


class PlanDuplicateInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class MonitoringInput(BaseModel):
    date: str
    start: str = Field(min_length=5, max_length=5)
    service_id: str = Field(default="1370", min_length=1, max_length=64)
    allowance_id: str = Field(default="8", min_length=1, max_length=64)


class AvailabilityInput(BaseModel):
    date: str
    service_id: str = Field(default="1370", min_length=1, max_length=64)
    allowance_id: str = Field(default="8", min_length=1, max_length=64)


class ManualBookingInput(BaseModel):
    date: str
    slot_id: str = Field(min_length=1, max_length=256)
    service_id: str = Field(default="1370", min_length=1, max_length=64)
    allowance_id: str = Field(default="8", min_length=1, max_length=64)
    intent_id: int | None = None
    confirm: bool = False


def _public_user(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": row["id"],
        "email": row["email"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    current = settings or Settings()
    database = Database(current.database_url or current.database_path)
    booking_policy = BookingEligibilityPolicy(timezone=current.timezone)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        database.initialize()
        yield

    app = FastAPI(title="Gym Booking Automation", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:8765",
            "http://localhost:8765",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.state.settings = current
    app.state.database = database

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'",
        )
        if request.url.path.startswith("/api/") or request.url.path in {"/health", "/ready"}:
            response.headers["Cache-Control"] = "no-store"
        return response

    web_root = Path(__file__).parent.parent / "web"
    kit_root = Path(__file__).parent.parent / "reservation-ui-kit"
    kit_assets = kit_root / "assets"
    kit_theme = kit_root / "theme" / "tokens.css"
    if (web_root / "index.html").exists():

        @app.get("/", include_in_schema=False)
        def home() -> FileResponse:
            return FileResponse(web_root / "index.html")

        @app.get("/assets/booking-mark.svg", include_in_schema=False)
        def booking_mark() -> FileResponse:
            return FileResponse(kit_assets / "booking-mark.svg", media_type="image/svg+xml")

        @app.get("/assets/um6p-logo.png", include_in_schema=False)
        def um6p_logo() -> FileResponse:
            return FileResponse(web_root / "assets" / "um6p-logo.png", media_type="image/png")

        @app.get("/assets/um6p-logo-compact.png", include_in_schema=False)
        def um6p_logo_compact() -> FileResponse:
            return FileResponse(
                web_root / "assets" / "um6p-logo-compact.png", media_type="image/png"
            )

        @app.get("/assets/header-accent.svg", include_in_schema=False)
        def header_accent() -> FileResponse:
            return FileResponse(kit_assets / "header-accent.svg", media_type="image/svg+xml")

        @app.get("/assets/sidebar-wave.svg", include_in_schema=False)
        def sidebar_wave() -> FileResponse:
            return FileResponse(kit_assets / "sidebar-wave.svg", media_type="image/svg+xml")

        @app.get("/assets/tokens.css", include_in_schema=False)
        def design_tokens() -> FileResponse:
            return FileResponse(kit_theme, media_type="text/css")

        @app.get("/manifest.webmanifest", include_in_schema=False)
        def manifest() -> FileResponse:
            return FileResponse(
                web_root / "manifest.webmanifest", media_type="application/manifest+json"
            )

        @app.get("/sw.js", include_in_schema=False)
        def service_worker() -> FileResponse:
            return FileResponse(web_root / "sw.js", media_type="application/javascript")

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "dry_run": current.dry_run, "timezone": current.timezone}

    @app.get("/ready")
    def ready() -> dict[str, str]:
        try:
            database.ping()
        except Exception as exc:
            raise HTTPException(status_code=503, detail="database is not ready") from exc
        return {"status": "ready"}

    @app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
    def register(credentials: Credentials) -> dict[str, object]:
        if not current.registration_enabled:
            raise HTTPException(status_code=403, detail="registration is disabled")
        email = credentials.email.strip().lower()
        if not EMAIL_RE.fullmatch(email):
            raise HTTPException(status_code=422, detail="invalid email address")
        try:
            row = database.create_user(email, hash_password(credentials.password))
            if current.admin_email and email == current.admin_email.strip().lower():
                with database.connection() as connection:
                    connection.execute("UPDATE users SET role = 'admin' WHERE id = ?", (row["id"],))
                row = database.get_user_by_id(int(row["id"])) or row
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="email is already registered") from exc
        return {"user": _public_user(row)}

    @app.post("/api/auth/login")
    def app_login(credentials: Credentials) -> dict[str, object]:
        email = credentials.email.strip().lower()
        row = database.get_user_by_email(email)
        local_login_valid = (
            row is not None
            and row["is_active"]
            and verify_password(credentials.password, row["password_hash"])
        )
        if current.campus_auth_enabled:
            if not current.encryption_key:
                raise HTTPException(
                    status_code=503, detail="credential encryption is not configured"
                )
            try:
                campus = BetterCampusProvider(email, credentials.password)
                campus.authenticate(email, credentials.password)
            except ProviderError as exc:
                raise HTTPException(
                    status_code=401, detail="invalid gym account credentials"
                ) from exc
            if row is None:
                row = database.create_user(email, hash_password(credentials.password))
            else:
                database.update_user_password(int(row["id"]), hash_password(credentials.password))
            database.save_gym_account(
                int(row["id"]),
                "better-campus",
                encrypt_secret(email, current.encryption_key),
                encrypt_secret(credentials.password, current.encryption_key),
                encrypt_secret(campus.cookie, current.encryption_key) if campus.cookie else None,
            )
        elif not local_login_valid:
            raise HTTPException(status_code=401, detail="invalid credentials")
        token = new_session_token()
        expires = database.create_session(
            hash_session_token(token), row["id"], current.session_ttl_seconds
        )
        return {"access_token": token, "token_type": "bearer", "expires_at": expires.isoformat()}

    def current_user(
        authorization: Annotated[str | None, Header()] = None,
    ) -> sqlite3.Row:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="authentication required")
        token = authorization.removeprefix("Bearer ").strip()
        row = database.get_session_user(hash_session_token(token))
        if row is None or not row["is_active"]:
            raise HTTPException(status_code=401, detail="invalid or expired session")
        return row

    def admin_user(user=Depends(current_user)):  # noqa: B008
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="administrator access required")
        return user

    @app.get("/api/auth/me")
    def me(user=Depends(current_user)) -> dict[str, object]:  # noqa: B008
        return {"user": _public_user(user)}

    @app.get("/api/admin/users")
    def admin_users(user=Depends(admin_user)):  # noqa: B008
        return {"users": [_public_user(row) for row in database.list_users()]}

    def encryption_key() -> str:
        if not current.encryption_key:
            raise HTTPException(status_code=503, detail="credential encryption is not configured")
        return current.encryption_key

    @app.put("/api/gym-account")
    def save_gym_account(
        account: GymAccountInput,
        user=Depends(current_user),  # noqa: B008
    ) -> dict[str, object]:
        key = encryption_key()
        row = database.save_gym_account(
            int(user["id"]),
            account.provider,
            encrypt_secret(account.email.strip(), key),
            encrypt_secret(account.password, key),
        )
        return {
            "account": {
                "id": row["id"],
                "provider": row["provider"],
                "email": f"{account.email[:2]}***",
                "updated_at": row["updated_at"],
            }
        }

    @app.get("/api/gym-account")
    def get_gym_account(
        user=Depends(current_user),  # noqa: B008
    ) -> dict[str, object]:
        row = database.get_gym_account(int(user["id"]))
        if row is None:
            return {"account": None}
        return {
            "account": {
                "id": row["id"],
                "provider": row["provider"],
                "configured": True,
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        }

    @app.delete("/api/gym-account")
    def delete_gym_account(
        user=Depends(current_user),  # noqa: B008
    ) -> dict[str, bool]:
        return {"deleted": database.delete_gym_account(int(user["id"]))}

    def provider_for_user(
        user: sqlite3.Row, *, service_id: str = "1370", allowance_id: str = "8"
    ) -> BetterCampusProvider:
        key = encryption_key()
        account = database.get_gym_account(int(user["id"]))
        if account is None:
            raise HTTPException(status_code=409, detail="configure a gym account first")
        if account["provider"] != "better-campus":
            raise HTTPException(status_code=422, detail="unsupported provider")
        try:
            provider = BetterCampusProvider(
                decrypt_secret(account["email_ciphertext"], key),
                decrypt_secret(account["password_ciphertext"], key),
                service_id=service_id,
                allowance_id=allowance_id,
                cookie=(
                    decrypt_secret(account["session_ciphertext"], key)
                    if account["session_ciphertext"]
                    else None
                ),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=409,
                detail="Stored gym credentials cannot be decrypted. Reconnect your gym "
                "account in Settings and keep the server encryption key stable across restarts.",
            ) from exc
        if not provider.cookie:
            try:
                provider.authenticate(provider.email, provider.password)
            except ProviderError as exc:
                raise HTTPException(
                    status_code=401, detail="gym account session expired or invalid"
                ) from exc
            persist_provider_session(user, provider)
        return provider

    def persist_provider_session(user: sqlite3.Row, provider: BetterCampusProvider) -> None:
        if not provider.cookie:
            return
        key = encryption_key()
        account = database.get_gym_account(int(user["id"]))
        if account is None:
            return
        database.save_gym_account(
            int(user["id"]),
            account["provider"],
            account["email_ciphertext"],
            account["password_ciphertext"],
            encrypt_secret(provider.cookie, key),
        )

    def require_eligible_date(selected_date: date, *, now=None):
        decision = booking_policy.evaluate(selected_date, now or datetime.now(UTC))
        if decision.expired:
            raise HTTPException(status_code=422, detail=decision.reason)
        if not decision.eligible:
            raise HTTPException(
                status_code=409,
                detail={
                    "kind": "booking_window_closed",
                    "message": "This date is not open for booking yet.",
                    "opening_date": decision.opening_date.isoformat(),
                },
            )
        return decision

    @app.post("/api/availability")
    def availability(request: AvailabilityInput, user=Depends(current_user)):  # noqa: B008
        try:
            selected_date = date.fromisoformat(request.date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="date must use YYYY-MM-DD") from exc
        require_eligible_date(selected_date)
        try:
            provider = provider_for_user(
                user, service_id=request.service_id, allowance_id=request.allowance_id
            )
            slots = provider.list_slots(selected_date)
            persist_provider_session(user, provider)
        except ValueError as exc:
            raise HTTPException(status_code=502, detail="Invalid provider session data") from exc
        except ProviderError as exc:
            raise HTTPException(
                status_code=502, detail={"kind": exc.kind, "message": str(exc)}
            ) from exc
        return {
            "slots": [slot.__dict__ | {"available_spots": slot.available_spots} for slot in slots]
        }

    @app.get("/api/config")
    def ui_config():
        return {"platform_name": current.platform_name, "timezone": current.timezone}

    @app.get("/api/sports")
    def sports_catalog(user=Depends(current_user)):  # noqa: B008
        """Return the live Sports Department allocation catalog."""
        try:
            provider = provider_for_user(user)
            allocations = provider.list_allocations()
            persist_provider_session(user, provider)
        except ProviderError as exc:
            raise HTTPException(
                status_code=502, detail={"kind": exc.kind, "message": str(exc)}
            ) from exc
        return {"allocations": [allocation.__dict__ for allocation in allocations]}

    @app.post("/api/session-definitions")
    def session_definitions(request: AvailabilityInput, user=Depends(current_user)):  # noqa: B008
        try:
            selected_date = date.fromisoformat(request.date)
        except ValueError as exc:
            raise HTTPException(422, "date must use YYYY-MM-DD") from exc
        try:
            provider = provider_for_user(
                user, service_id=request.service_id, allowance_id=request.allowance_id
            )
            definitions = provider.session_definitions(selected_date)
            persist_provider_session(user, provider)
            return {"slots": definitions, "verified_date": selected_date.isoformat()}
        except ProviderError as exc:
            raise HTTPException(502, {"kind": exc.kind, "message": str(exc)}) from exc

    @app.post("/api/bookings")
    def manual_booking(request: ManualBookingInput, user=Depends(current_user)):  # noqa: B008
        if not request.confirm:
            raise HTTPException(status_code=400, detail="confirm must be true to book")
        try:
            selected_date = date.fromisoformat(request.date)
            require_eligible_date(selected_date)
            provider = provider_for_user(
                user, service_id=request.service_id, allowance_id=request.allowance_id
            )
            slots = provider.list_slots(selected_date)
            persist_provider_session(user, provider)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="date must use YYYY-MM-DD") from exc
        except ProviderError as exc:
            raise HTTPException(
                status_code=502, detail={"kind": exc.kind, "message": str(exc)}
            ) from exc
        slot = next(
            (candidate for candidate in slots if candidate.provider_slot_id == request.slot_id),
            None,
        )
        if slot is None:
            raise HTTPException(status_code=404, detail="slot not found")
        local_now = booking_policy.local_now(datetime.now(UTC))
        if selected_date == local_now.date() and time.fromisoformat(slot.start) <= local_now.time():
            raise HTTPException(status_code=409, detail="slot has already started")
        if not slot.can_book or slot.available_spots <= 0:
            raise HTTPException(status_code=409, detail="slot is not available")
        if current.dry_run:
            provider_id = "dry-run"
        else:
            try:
                provider_id = provider.book(selected_date, slot)
            except ProviderError as exc:
                raise HTTPException(
                    status_code=502, detail={"kind": exc.kind, "message": str(exc)}
                ) from exc
        row = database.record_reservation(
            int(user["id"]),
            request.intent_id,
            "better-campus",
            provider_id,
            request.date,
            slot.start,
            slot.end,
            "confirmed" if not current.dry_run else "pending",
        )
        return {"reservation": dict(row), "dry_run": current.dry_run}

    @app.post("/api/booking-plans", status_code=status.HTTP_201_CREATED)
    def create_booking_plan(plan: BookingPlanInput, user=Depends(current_user)):  # noqa: B008
        try:
            normalized = validate_plan(plan.model_dump(), current.timezone)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        row = database.create_booking_plan(
            int(user["id"]),
            normalized["name"],
            normalized["service_id"],
            normalized["allowance_id"],
            "draft",
            normalized["recurrence_mode"],
            normalized["start_date"],
            normalized["end_date"],
            normalized["timezone"],
            json.dumps(normalized["weekly_template"], sort_keys=True),
            json.dumps(normalized["selected_weeks"], sort_keys=True),
            json.dumps(normalized["excluded_weeks"], sort_keys=True),
            json.dumps(normalized["excluded_dates"], sort_keys=True),
            json.dumps(normalized["overrides"], sort_keys=True),
            normalized["monitoring_enabled"],
            normalized["replacement_enabled"],
        )
        return {"plan": _public_plan(row), "preview": _plan_preview(row)}

    @app.post("/api/booking-plans/preview")
    def preview_booking_plan(plan: BookingPlanInput, user=Depends(current_user)):  # noqa: B008
        del user
        try:
            normalized = validate_plan(plan.model_dump(), current.timezone)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"preview": preview_plan(normalized, allowed_weekdays=range(6))}

    @app.get("/api/booking-plans")
    def list_booking_plans(user=Depends(current_user)):  # noqa: B008
        return {
            "plans": [_public_plan(row) for row in database.list_booking_plans(int(user["id"]))]
        }

    @app.put("/api/booking-plans/{plan_id}")
    def edit_booking_plan(plan_id: int, plan: BookingPlanInput, user=Depends(current_user)):  # noqa: B008
        row = database.get_booking_plan(int(user["id"]), plan_id)
        if row is None:
            raise HTTPException(404, "plan not found")
        try:
            normalized = validate_plan(plan.model_dump(), current.timezone)
        except (ValueError, KeyError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if not database.edit_plan(int(user["id"]), plan_id, normalized):
            raise HTTPException(409, "Pause the plan before editing")
        return {"updated": True}

    @app.get("/api/booking-plans/{plan_id}/preview")
    def booking_plan_preview(plan_id: int, user=Depends(current_user)):  # noqa: B008
        row = database.get_booking_plan(int(user["id"]), plan_id)
        if row is None:
            raise HTTPException(status_code=404, detail="booking plan not found")
        return {"plan": _public_plan(row), "preview": _plan_preview(row)}

    @app.post("/api/booking-plans/{plan_id}/status")
    def update_booking_plan_status(
        plan_id: int,
        request: PlanStatusInput,
        user=Depends(current_user),  # noqa: B008
    ):
        if request.status not in {"draft", "active", "paused", "archived"}:
            raise HTTPException(status_code=422, detail="invalid plan status")
        if not database.update_booking_plan_status(int(user["id"]), plan_id, request.status):
            raise HTTPException(status_code=404, detail="booking plan not found")
        row = database.get_booking_plan(int(user["id"]), plan_id)
        if row is not None and request.status == "active":
            now = datetime.now(UTC)
            existing_dates = {
                json.loads(intent["schedule_json"]).get("selected_date")
                for intent in database.list_plan_intents(int(user["id"]), plan_id)
            }
            for existing in database.list_plan_intents(int(user["id"]), plan_id):
                if database.attempt_count(int(existing["id"])):
                    continue
                existing_schedule = parse_schedule(json.loads(existing["schedule_json"]))
                if existing_schedule.selected_date is None:
                    continue
                decision = booking_policy.evaluate(existing_schedule.selected_date, now)
                next_run = booking_policy.next_run_at(existing_schedule.selected_date, now)
                state = "scheduled" if decision.eligible else "waiting_to_open"
                updated = parse_schedule(
                    {
                        **json.loads(existing["schedule_json"]),
                        "booking_state": state,
                        "opening_date": decision.opening_date.isoformat(),
                        "opening_time_verified": decision.opening_time_verified,
                    }
                )
                database.update_intent_schedule(int(existing["id"]), encode_schedule(updated))
                database.reschedule_intent(
                    int(existing["id"]),
                    next_run.astimezone(UTC).isoformat() if next_run else None,
                    True,
                )
            for occurrence in _plan_preview(row):
                if occurrence["date"] in existing_dates:
                    continue
                decision = booking_policy.evaluate(date.fromisoformat(occurrence["date"]), now)
                schedule = parse_schedule(
                    {
                        "selected_date": occurrence["date"],
                        "preferred_starts": occurrence["preferred_starts"],
                        "timezone": row["timezone"],
                        "booking_state": ("scheduled" if decision.eligible else "waiting_to_open"),
                        "opening_date": decision.opening_date.isoformat(),
                        "opening_time_verified": decision.opening_time_verified,
                    }
                )
                database.create_booking_intent(
                    int(user["id"]),
                    "better-campus",
                    str(row["service_id"]),
                    str(row["allowance_id"]),
                    encode_schedule(schedule),
                    10,
                    0,
                    (
                        booking_policy.next_run_at(date.fromisoformat(occurrence["date"]), now)
                        .astimezone(UTC)
                        .isoformat()
                        if booking_policy.next_run_at(date.fromisoformat(occurrence["date"]), now)
                        else None
                    ),
                    plan_id,
                )
                existing_dates.add(occurrence["date"])
        elif request.status in {"paused", "archived"}:
            database.set_plan_intents_enabled(int(user["id"]), plan_id, False)
        return {"plan": _public_plan(row)}

    @app.post("/api/booking-plans/{plan_id}/duplicate", status_code=status.HTTP_201_CREATED)
    def duplicate_booking_plan(
        plan_id: int,
        request: PlanDuplicateInput,
        user=Depends(current_user),  # noqa: B008
    ):
        row = database.duplicate_booking_plan(int(user["id"]), plan_id, request.name.strip())
        if row is None:
            raise HTTPException(status_code=404, detail="booking plan not found")
        return {"plan": _public_plan(row), "preview": _plan_preview(row)}

    @app.delete("/api/booking-plans/{plan_id}")
    def archive_booking_plan(plan_id: int, user=Depends(current_user)):  # noqa: B008
        if not database.archive_booking_plan(int(user["id"]), plan_id):
            raise HTTPException(status_code=404, detail="booking plan not found")
        return {"archived": True}

    @app.post("/api/monitoring", status_code=status.HTTP_201_CREATED)
    def create_monitoring(request: MonitoringInput, user=Depends(current_user)):  # noqa: B008
        try:
            selected_date = date.fromisoformat(request.date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="date must use YYYY-MM-DD") from exc
        require_eligible_date(selected_date)
        try:
            schedule = parse_schedule(
                {
                    "selected_date": request.date,
                    "preferred_starts": [request.start],
                    "timezone": current.timezone,
                }
            )
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        schedule = parse_schedule(
            {
                **json.loads(encode_schedule(schedule)),
                "booking_state": "monitoring",
            }
        )
        initial_run = booking_policy.next_run_at(selected_date, datetime.now(UTC))
        existing = database.list_monitoring_intents(int(user["id"]))
        for intent in existing:
            if json.loads(intent["schedule_json"]).get("selected_date") == request.date:
                starts = json.loads(intent["schedule_json"]).get("preferred_starts", [])
                if request.start in starts and intent["enabled"]:
                    return {"monitoring": _public_intent(intent), "duplicate": True}
        row = database.create_booking_intent(
            int(user["id"]),
            "better-campus",
            request.service_id,
            request.allowance_id,
            encode_schedule(schedule),
            10,
            0,
            initial_run.astimezone(UTC).isoformat() if initial_run else None,
            None,
            "monitoring",
        )
        return {"monitoring": _public_intent(row), "duplicate": False}

    @app.get("/api/monitoring")
    def list_monitoring(user=Depends(current_user)):  # noqa: B008
        return {
            "monitoring": [
                _public_intent(row) | database.monitoring_activity(int(user["id"]), int(row["id"]))
                for row in database.list_monitoring_intents(int(user["id"]))
            ]
        }

    @app.post("/api/monitoring/{intent_id}/cancel")
    def cancel_monitoring(intent_id: int, user=Depends(current_user)):  # noqa: B008
        row = next(
            (
                item
                for item in database.list_monitoring_intents(int(user["id"]))
                if int(item["id"]) == intent_id
            ),
            None,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="monitoring job not found")
        database.set_intent_enabled(int(user["id"]), intent_id, False)
        return {"cancelled": True}

    def _create_intent(intent: BookingIntentInput, user: sqlite3.Row):
        now = datetime.now(UTC)
        payload = {**intent.model_dump(), "timezone": intent.timezone or current.timezone}
        try:
            schedule = parse_schedule(payload)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if schedule.selected_date is not None:
            decision = booking_policy.evaluate(schedule.selected_date, now)
            if decision.expired:
                raise HTTPException(status_code=422, detail=decision.reason)
            schedule = parse_schedule(
                {
                    **json.loads(encode_schedule(schedule)),
                    "booking_state": "scheduled" if decision.eligible else "waiting_to_open",
                    "opening_date": decision.opening_date.isoformat(),
                    "opening_time_verified": decision.opening_time_verified,
                }
            )
            initial_run = booking_policy.next_run_at(schedule.selected_date, now)
        else:
            initial_run = None
        # An active intent for the same target and preferred set is a duplicate
        # request, even if the application was restarted between submissions.
        for existing in database.list_booking_intents(int(user["id"])):
            if not existing["enabled"]:
                continue
            existing_schedule = json.loads(existing["schedule_json"])
            if (
                existing_schedule.get("selected_date")
                == (schedule.selected_date.isoformat() if schedule.selected_date else None)
                and existing_schedule.get("preferred_starts") == list(schedule.preferred_starts)
                and existing["service_id"] == intent.service_id
                and existing["allowance_id"] == intent.allowance_id
            ):
                raise HTTPException(
                    status_code=409, detail="an active booking request already exists"
                )
        row = database.create_booking_intent(
            int(user["id"]),
            intent.provider,
            intent.service_id,
            intent.allowance_id,
            encode_schedule(schedule),
            intent.interval_seconds,
            intent.max_attempts,
            initial_run.astimezone(UTC).isoformat() if initial_run else None,
        )
        return {"intent": _public_intent(row, booking_policy)}

    @app.post("/api/booking-intents", status_code=status.HTTP_201_CREATED)
    def create_intent(intent: BookingIntentInput, user=Depends(current_user)):  # noqa: B008
        return _create_intent(intent, user)

    @app.post("/api/scheduled-bookings", status_code=status.HTTP_201_CREATED)
    def create_scheduled_booking(intent: BookingIntentInput, user=Depends(current_user)):  # noqa: B008
        return _create_intent(intent, user)

    @app.get("/api/booking-intents")
    def list_intents(user=Depends(current_user)):  # noqa: B008
        return {
            "intents": [
                _public_intent(row, booking_policy)
                for row in database.list_booking_intents(int(user["id"]))
            ]
        }

    @app.put("/api/booking-intents/{intent_id}")
    @app.put("/api/scheduled-bookings/{intent_id}")
    def edit_scheduled_booking(
        intent_id: int,
        update: BookingIntentUpdate,
        user=Depends(current_user),  # noqa: B008
    ):
        row = database.get_booking_intent(int(user["id"]), intent_id)
        if row is None or not row["enabled"]:
            raise HTTPException(status_code=404, detail="scheduled booking not found")
        existing_schedule = json.loads(row["schedule_json"])
        if database.reservation_exists(
            int(user["id"]), row["provider"], existing_schedule.get("selected_date", "")
        ):
            raise HTTPException(
                status_code=409, detail="a reservation already exists for this date"
            )
        payload = {**update.model_dump(), "timezone": update.timezone or current.timezone}
        try:
            schedule = parse_schedule(payload)
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        now = datetime.now(UTC)
        if schedule.selected_date is not None:
            decision = booking_policy.evaluate(schedule.selected_date, now)
            if decision.expired:
                raise HTTPException(status_code=422, detail=decision.reason)
            schedule = parse_schedule(
                {
                    **json.loads(encode_schedule(schedule)),
                    "booking_state": "scheduled" if decision.eligible else "waiting_to_open",
                    "opening_date": decision.opening_date.isoformat(),
                    "opening_time_verified": decision.opening_time_verified,
                }
            )
            next_run = booking_policy.next_run_at(schedule.selected_date, now)
        else:
            next_run = None
        if not database.update_booking_intent(
            int(user["id"]),
            intent_id,
            encode_schedule(schedule),
            update.interval_seconds,
            update.max_attempts,
            next_run.astimezone(UTC).isoformat() if next_run else None,
        ):
            raise HTTPException(status_code=409, detail="scheduled booking could not be updated")
        return {
            "intent": _public_intent(
                database.get_booking_intent(int(user["id"]), intent_id), booking_policy
            )
        }

    @app.post("/api/booking-intents/{intent_id}/pause")
    def pause_intent(intent_id: int, user=Depends(current_user)):  # noqa: B008
        if not database.set_intent_enabled(int(user["id"]), intent_id, False):
            raise HTTPException(status_code=404, detail="booking intent not found")
        return {"paused": True}

    @app.post("/api/booking-intents/{intent_id}/resume")
    def resume_intent(intent_id: int, user=Depends(current_user)):  # noqa: B008
        if not database.set_intent_enabled(int(user["id"]), intent_id, True):
            raise HTTPException(status_code=404, detail="booking intent not found")
        return {"resumed": True}

    @app.post("/api/booking-intents/{intent_id}/cancel")
    @app.post("/api/scheduled-bookings/{intent_id}/cancel")
    def cancel_scheduled_booking(intent_id: int, user=Depends(current_user)):  # noqa: B008
        if not database.set_intent_enabled(int(user["id"]), intent_id, False):
            raise HTTPException(status_code=404, detail="scheduled booking not found")
        return {"cancelled": True}

    @app.get("/api/reservations")
    def reservations(user=Depends(current_user)):  # noqa: B008
        return {"reservations": [dict(row) for row in database.list_reservations(int(user["id"]))]}

    @app.get("/api/notifications")
    def notifications(user=Depends(current_user)):  # noqa: B008
        return {"notifications": [dict(r) for r in database.list_notifications(int(user["id"]))]}

    @app.post("/api/notifications/read-all")
    def read_all_notifications(user=Depends(current_user)):  # noqa: B008
        database.read_notifications(int(user["id"]))
        return {"read": True}

    @app.post("/api/notifications/{notification_id}/read")
    def read_notification(notification_id: int, user=Depends(current_user)):  # noqa: B008
        database.read_notifications(int(user["id"]), notification_id)
        return {"read": True}

    @app.post("/api/automation/pause")
    def pause_automation(user=Depends(current_user)):  # noqa: B008
        database.set_pause(int(user["id"]), None)
        return {"paused": True}

    @app.delete("/api/automation/pause")
    def resume_automation(user=Depends(current_user)):  # noqa: B008
        database.clear_pause(int(user["id"]))
        return {"paused": False}

    return app


def _public_intent(
    row: sqlite3.Row, policy: BookingEligibilityPolicy | None = None
) -> dict[str, object]:
    schedule = json.loads(row["schedule_json"])
    opening_at = None
    target_value = schedule.get("selected_date")
    if policy is not None and target_value:
        try:
            decision = policy.evaluate(date.fromisoformat(target_value), datetime.now(UTC))
            opening_at = decision.opening_at.isoformat() if decision.opening_at else None
        except (ValueError, KeyError):
            opening_at = None
    return {
        "id": row["id"],
        "plan_id": row["plan_id"],
        "kind": row["kind"],
        "provider": row["provider"],
        "service_id": row["service_id"],
        "allowance_id": row["allowance_id"],
        "schedule": row["schedule_json"],
        "state": schedule.get("booking_state", "scheduled"),
        "opening_date": schedule.get("opening_date"),
        "estimated_opening_date": schedule.get("opening_date"),
        "target_date": target_value,
        "preferred_starts": schedule.get("preferred_starts", []),
        "opening_at": opening_at,
        "estimated_opening_at": opening_at,
        "opening_estimate": (
            "estimated"
            if opening_at and not schedule.get("opening_time_verified")
            else "provider_verified"
        ),
        "opening_time_verified": bool(schedule.get("opening_time_verified", False)),
        "interval_seconds": row["interval_seconds"],
        "max_attempts": row["max_attempts"],
        "enabled": bool(row["enabled"]),
        "next_run_at": row["next_run_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _public_plan(row: sqlite3.Row) -> dict[str, object]:
    return {
        "id": row["id"],
        "name": row["name"],
        "service_id": row["service_id"],
        "allowance_id": row["allowance_id"],
        "status": row["status"],
        "recurrence_mode": row["recurrence_mode"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "timezone": row["timezone"],
        "weekly_template": json.loads(row["weekly_template_json"]),
        "selected_weeks": json.loads(row["selected_weeks_json"]),
        "excluded_weeks": json.loads(row["excluded_weeks_json"]),
        "excluded_dates": json.loads(row["excluded_dates_json"]),
        "overrides": json.loads(row["overrides_json"]),
        "monitoring_enabled": bool(row["monitoring_enabled"]),
        "replacement_enabled": bool(row["replacement_enabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _plan_preview(row: sqlite3.Row) -> list[dict[str, object]]:
    return preview_plan(_public_plan(row), allowed_weekdays=range(7))
