"""Durable background worker entry point for local and container deployment.

The API process remains request/response only. Run this module as one worker
per database so due intents are claimed and processed from a single loop.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime

from .config import Settings
from .db import Database
from .eligibility import BookingEligibilityPolicy
from .providers import BetterCampusProvider
from .security import decrypt_secret, encrypt_secret
from .worker import BookingWorker

LOGGER = logging.getLogger("gym_booking.worker")


def build_worker(settings: Settings | None = None) -> BookingWorker:
    current = settings or Settings()
    database = Database(current.database_url or current.database_path)
    database.initialize()
    if not current.encryption_key:
        raise RuntimeError("GYM_BOOKING_ENCRYPTION_KEY is required for the worker")
    key = current.encryption_key

    def provider_factory(user_id: int, provider_name: str) -> BetterCampusProvider:
        if provider_name != "better-campus":
            raise ValueError(f"unsupported provider: {provider_name}")
        account = database.get_gym_account(user_id)
        if account is None:
            raise ValueError("gym account is not configured")
        provider = BetterCampusProvider(
            decrypt_secret(account["email_ciphertext"], key),
            decrypt_secret(account["password_ciphertext"], key),
            service_id="1370",
            allowance_id="8",
            cookie=(decrypt_secret(account["session_ciphertext"], key)
                    if account["session_ciphertext"] else None),
        )
        if not provider.cookie:
            provider.authenticate(provider.email, provider.password)
            if provider.cookie:
                database.save_gym_account(
                    user_id,
                    account["provider"],
                    account["email_ciphertext"],
                    account["password_ciphertext"],
                    encrypt_secret(provider.cookie, key),
                )
        return provider

    return BookingWorker(
        database,
        provider_factory,
        dry_run=current.dry_run,
        eligibility=BookingEligibilityPolicy(timezone=current.timezone),
    )


def run_forever(settings: Settings | None = None) -> None:
    current = settings or Settings()
    interval = current.worker_interval_seconds
    worker = build_worker(current)
    LOGGER.info("booking worker started; polling every %ss", interval)
    while True:
        try:
            processed = worker.run_once(datetime.now(UTC))
            if processed:
                LOGGER.info("processed %s due booking intents", processed)
        except Exception:  # keep the durable loop alive; details go to logs
            LOGGER.exception("worker iteration failed")
        time.sleep(interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run_forever()
