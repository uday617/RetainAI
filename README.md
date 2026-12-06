# RetainAI

RetainAI is a multi-tenant customer retention workspace. It stores customer, purchase, and activity data; builds rule-based segments; trains a churn model from labeled historical data; scores customers; and helps teams manage retention campaigns.

## Current status

RetainAI includes authentication and organization roles, customer/transaction/activity APIs, database-backed analytics, segmentation, consent management, campaigns and offers, notifications, a constrained data assistant, and churn-model training/prediction. The frontend includes consent pages and campaign holdout setup, treatment/control assignment review, outcome reporting, confidence intervals, significance safeguards, and assumption-based sample-size planning. Daily organization snapshots start collecting history when enabled; they do not backfill earlier periods. See the [campaign workflow](docs/campaign-workflow.md) for metric definitions and limitations.

The stack has previously been started locally with Docker Compose, and PostgreSQL, API readiness, and frontend HTTP checks passed in that run. This historical result is not a current health check; see [the environment record](docs/environment.md) for the latest Docker availability. The daily snapshot worker records organization-level churn/retention snapshots without inventing backdated history. Local environment files are ignored by Git; the app/API ports bind only to localhost. Backend tests use in-memory SQLite. The ML integration test uses a synthetic fixture and is not a production model. Real customer predictions need a labeled dataset and a model registered to that organization. See [current status and learning guide](docs/current-state-and-learning-guide.md) and [environment record](docs/environment.md).

## Run with Docker Compose

1. Install Python 3.13, Node.js 24, and Docker Desktop with its Linux engine enabled.
2. Copy `.env.example` to `.env`. Replace the placeholder database password and set a unique random `JWT_SECRET_KEY`. Keep `.env` out of Git.
3. Before using an existing local database, verify its target and take a backup. The API container runs `alembic upgrade head` at startup, so startup may modify the database schema. Do not remove the database volume to troubleshoot.
4. Run `docker compose up --build` from the project root.
5. Open the app at [http://localhost:8080](http://localhost:8080). API docs are at [http://localhost:8080/docs](http://localhost:8080/docs).

Compose is configured for local development and requires `POSTGRES_PASSWORD` and `JWT_SECRET_KEY` in the ignored `.env`; there are no insecure Compose fallbacks. API port 8000 and web port 8080 bind to localhost. Production campaign email remains disabled. Production deployments need a separately reviewed configuration with managed secrets, TLS, rate limits, backups, and monitoring.

## Run backend checks

```powershell
cd backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ml,test]"
.\.venv\Scripts\python.exe -m pytest
```

To run the API directly, configure `DATABASE_URL` for a reachable PostgreSQL instance and run `.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload` from `backend/`.

## Run frontend checks

```powershell
cd frontend
npm ci
npm test
npm run build
```

## Train and register a churn model

Training requires a labeled CSV with `churned` (0/1) and these numeric features: `recency_days`, `purchase_count_365d`, `spend_cents_365d`, `avg_order_cents_365d`, `event_count_90d`, and `support_events_90d`. Include `observed_at` for the chronological fit, selection, calibration, and final-test partitions; the configured protocol purges the 90-day label horizon between adjacent partitions. The target must represent the documented next-90-day churn window; remove rows without a full observation window to prevent leakage.

```powershell
cd backend
.\.venv\Scripts\python.exe ..\ml\training\train.py ..\ml\datasets\your_labeled_data.csv --output ..\ml\models
.\.venv\Scripts\python.exe -m app.ml.register_model --organization-id YOUR_ORGANIZATION_UUID --manifest ..\ml\models\MODEL_MANIFEST.json
```

The command compares logistic regression and random forest, fits calibration after model selection, and writes a model artifact plus a metrics manifest. The currently researched public datasets do not satisfy the required temporal protocol, so the public benchmark remains blocked and no performance metrics are claimed. Public benchmark artifacts are demonstration-only and cannot be registered for an organization. Real customer deployment still requires organization-approved labeled data and external validation. Keep datasets and artifacts out of Git. See the [ML learning guide](docs/current-state-and-learning-guide.md#churn-model).

## Documentation

- [Build status, explanations, practice tasks, and known limitations](docs/current-state-and-learning-guide.md)
- [Product specification](docs/phase-0-specification.md)
- [Architecture](docs/phase-0-architecture.md)
- [Data model and API outline](docs/phase-0-data-and-api.md)
- [Environment versions](docs/environment.md)
- [Local email testing with Mailpit](docs/local-email-testing.md)
- [Campaign workflow, consent, attribution, and holdout statistics](docs/campaign-workflow.md)
- [Database backup and restore guide](docs/database-backups.md)
- [Development checklist](docs/development-checklist.md)
- [Production deployment and operations checklist](docs/production-operations.md)
