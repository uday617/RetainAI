# Development environment

Tool versions below are the versions used for local development and recent checks. Use the pinned direct dependencies in `backend/pyproject.toml` and the frontend lockfile as the source of truth.

| Tool | Version / requirement |
|---|---|
| Python | 3.13 (backend requires `>=3.13,<3.14`) |
| FastAPI | 0.163.1 |
| Pydantic / Settings | 2.14.4 / 2.12.0 |
| SQLAlchemy / Alembic | 2.0.45 / 1.17.2 |
| PostgreSQL driver | psycopg 3.3.2 |
| ML | pandas 2.3.3, NumPy 2.3.5, scikit-learn 1.8.0, SHAP 0.50.0, joblib 1.5.2, openpyxl 3.1.5 |
| Pytest | 9.0.2; HTTPX2 2.17.0; pytest-cov 7.0.0 |
| Node.js / npm | 24.13.0 / 11.6.2 |
| React / TypeScript | 19.2.1 / 5.9.3 |
| Vite / Vitest | 7.3.8 / 5.1.2 |
| Tailwind CSS | 4.3.5 |
| Docker Desktop / Compose | Linux engine required; Docker CLI 29.8.2 and Compose 5.6.0 were used for the local smoke check. |
| PostgreSQL | Compose uses PostgreSQL 17; daily snapshot worker is a separate Compose service. |

The frontend lockfile is `frontend/package-lock.json`. Rollup is aliased to its WebAssembly Node build for compatibility with Windows hosts.

## Local setup

- For Compose, start Docker Desktop's Linux engine, create `.env` from `.env.example`, replace the secret placeholders, then run `docker compose up --build -d` from the project root.
- For frontend-only development, run `npm ci` and `npm run dev` from `frontend/`; the backend must be available at the API URL configured by the frontend client.
- For backend checks, create `backend/.venv`, install `-e ".[ml,test]"` from `backend/`, then run `python -m pytest`.
- Backend tests use isolated in-memory SQLite. Mailpit integration tests require the optional Mailpit Compose service.

## Database and migration safety

Local database contents, customer counts, and workstation-specific database revisions are intentionally not documented here. The API container runs `alembic upgrade head` before starting Uvicorn; starting or restarting it may change the database schema. Verify the target database and create a restorable backup before starting against data you need to keep. Do not delete the Compose volume to troubleshoot.

The Compose database volume is persistent. The PostgreSQL and snapshot-worker setup is for local development, not evidence of production backup, restore, availability, or monitoring. See the [database backup guide](database-backups.md) and [production operations guide](production-operations.md).

## Local verification record

A local Compose run on 2026-12-07 started the API and `/health/ready` returned HTTP 200 after the API migration step. This is a local smoke check only; it does not verify a production deployment or replace the tests in CI.
