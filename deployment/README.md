# Local or VPS deployment

This is an adapted Compose deployment for the current repository, not a claim
that a public host has been provisioned. It runs PostgreSQL, the API, one
durable worker, and Caddy for TLS termination.

1. Copy `.env.production.example` to `.env.production` and replace every
   placeholder. Generate the Fernet key with `uv run python -c
   "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
2. Keep `GYM_BOOKING_DRY_RUN=true` until provider permission and live
   integration have been reviewed.
3. Validate the rendered configuration:
   `docker compose --env-file .env.production -f compose.yaml config`.
4. Start it with `docker compose --env-file .env.production -f compose.yaml up -d`.
5. Check `/health` and `/ready`; inspect API and worker logs separately.

The database has no public port. Back up PostgreSQL and the encryption key
separately before upgrades. Restore into an isolated database and run the test
suite before changing the production connection. Do not reuse the SQLite file
as a production database without an explicit migration/export procedure.

Public release remains blocked until identity/provider authorization, HTTPS
configuration, secret management, backup restore, and live integration checks
are independently verified.
