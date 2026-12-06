# RetainAI development checklist

Items are marked complete only when implemented and locally verified. “Blocked by environment” means the code is ready for that check, but this workstation cannot run the required service.

## Phase 0 — Planning

- [x] Product specification, architecture, data model, API outline, ER diagram, and sequence plan.
- [x] Metric definitions and initial security boundaries.

## Phase 1 — Environment

- [x] Check Python, Node.js, npm, Git, Docker CLI, and PostgreSQL availability.
- [x] Install Python 3.13.17 and create `backend/.venv`.
- [x] Install pinned backend dependencies including the ML extra.
- [x] Install frontend dependencies from its lockfile.
- [x] Record actual versions in `docs/environment.md`.
- [x] Start the Compose stack with a local ignored `.env` and generated development secrets; verify PostgreSQL health, API/database readiness, and frontend response.

## Phase 2 — Backend foundation

- [x] FastAPI app, validated settings, SQLAlchemy session lifecycle, Alembic, request IDs, common error bodies, and health/readiness endpoints.
- [x] Apply all migrations to SQLite and run Alembic schema-drift check.
- [x] PostgreSQL Compose migrations and API readiness verification.

## Phase 3 — Authentication and organizations

- [x] User, organization, membership, session, invitation, reset, audit, and organization settings models/migrations.
- [x] Registration/login, Argon2 password hashing, JWT access, rotated HttpOnly refresh cookies, logout, password reset/change, and profile edit.
- [x] Role checks, invitations, membership management, organization switcher, and tenant-isolation tests.
- [x] Local Mailpit tests for password-reset and organization-invitation mail; production SMTP delivery still requires provider configuration.

## Phase 4 — Frontend foundation

- [x] React, TypeScript, Vite, Tailwind, routing, shared layout, API client, auth context, organization switching, and protected routes.
- [x] Loading, error, empty, and responsive states on implemented pages.
- [x] Frontend tests and production build.

## Phase 5 — Customer management

- [x] Create/list/detail/update/archive API, search/sort/pagination, spend metrics, CSV import/export, validation, and duplicate reporting.
- [x] Customer details page with purchase history and activity timeline.
- [x] CSV import/export controls with upload size guidance, row/duplicate feedback, and focused UI/API tests.

## Phase 6 — Transactions and activity

- [x] Record/list/status/refund routes, currency rules, tenant constraints, and refund-safe revenue.
- [x] Activity write/list and customer event timeline API; feature aggregation for model input.
- [x] Transaction create/list/status/refund UI and customer purchase/activity detail views.

## Phase 7 — Analytics

- [x] Live database summary and monthly customer/revenue trends with explicit inactivity churn, retention, net revenue, and revenue-at-risk definitions.
- [x] Responsive customer-growth and net-revenue charts with a 3/6/12/24 month period selector and current-segment filter.
- [x] Descriptive average historical spend per stored customer and latest risk-band distribution.
- [x] Segment-filtered summary and trends scoped to current organization membership, with cross-tenant validation and explicit historical interpretation.
- [x] Daily organization-level churn/retention snapshots and monthly trend chart; starts collection now, does not backfill, and omits history for segment-filtered views.
- [x] Descriptive offer-redemption-linked net revenue attribution; counts successful net transactions once, excludes cross-campaign ambiguous transactions, and never implies causality.
- [x] Persisted deterministic, tenant-scoped campaign holdout assignments; controls are never queued or delivered, and treatment assignment/delivery requires current marketing-email eligibility.
- [x] Added randomized experiment reporting with a fixed follow-up window, explicit transaction/refund-coverage attestation, null outcomes until complete data exists, and separate offer-attributed versus incremental metrics.
- [x] Campaign page supports experiment setup, treatment/control assignment review, outcome-coverage attestation, pending/null results, and separate offer-attributed and incremental revenue views.
- [x] Retention outcomes include Newcombe-Wilson confidence intervals and guarded two-sided significance reporting; p-values are withheld for expected counts below five. Added assumption-driven, approximate sample-size planning for 80% power.

## Phase 8 — Machine learning

- [x] Labeled CSV trainer, numeric feature schema, missing-value imputation, separate fit/selection/calibration/final-test partitions, logistic regression/random forest comparison, and saved metrics/artifact manifest.
- [x] Report precision, recall, F1, ROC-AUC, PR-AUC, confusion matrix, Brier score, and calibration bins.
- [x] Per-organization trusted model registration, feature generation, batch inference, prediction history, default risk bands, and prediction completion notifications.
- [x] UCI Online Retail II benchmark preparation with full 365-day features, fully observed 90-day labels, source attribution, and removed customer IDs; benchmark is demonstration-only.
- [x] Chronological evaluation splits by distinct observation dates and purges the complete label horizon between fit, selection, calibration, and final test.
- [x] Reproducible evaluation manifest records data SHA-256, runtime/library versions, seed, split protocol, metrics, and test baseline.
- [ ] Produce a valid public benchmark: the ranked research comparison found no dataset verified to satisfy the unchanged 365-day lookback, 90-day label horizon, four chronological partitions, and 90-day purges. UCI Online Retail II yields only 10 eligible monthly snapshots; KKBox requires sign-in/rule acceptance and its actual terms remain unverified. Dunnhumby, Complete Journey, and Olist are too short; Olist is also CC BY-NC-SA 4.0. OULAD and Yelp do not provide customer purchase churn. See [the dataset research report](./public-dataset-ml-evaluation.json); no metrics were fabricated.
- [x] Fit calibration only after selecting the model, and block demonstration-only artifacts from organization registration.
- [ ] Train and externally validate against real customer history and monitor live drift.

## Phase 9 — Explainability and assistant

- [x] Model sensitivity explanations labelled as non-causal; calibration status is always explicit.
- [x] Fixed organization-scoped data tools, conversation history, user isolation, usage limit, assistant UI, and optional Ollama intent-classifier adapter. No generated SQL.
- [x] Typed local Ollama outage fallback; database/tool failures are not disguised as provider outages.
- [ ] Broader question understanding and operational provider testing.

## Phase 10 — Campaigns and offers

- [x] Campaign draft/schedule/launch, segment recipient queue, separate delivery state, and observed recipient analytics.
- [x] Deterministic offer eligibility, date/currency/customer/transaction/audience checks, limits, redemption UI, and audit record.
- [x] Consent-gated Mailpit-only campaign batch delivery, unsubscribe header/link, bounded SMTP retry, delivery-attempt history, idempotent bounce foundations, and bounce analytics. Production marketing sends remain disabled.
- [ ] Provider-specific production delivery/bounce verification, SMS, campaign costs/ROI, revenue confidence intervals/significance, and cross-campaign exposure controls. Retention interval/significance reporting and approximate assumption-based power planning are implemented.
- [x] Added Alembic migration `e2f6a91c4b73` for persistent campaign experiments and assignments; verified the complete migration chain on a disposable SQLite database during the 2026-12-06 application check. The configured application database was not changed by that check.

## Phase 11 — Notifications and quality

- [x] Read/unread notification list, prediction completion/high-risk event notifications, and audit events.
- [x] Per-user/per-organization notification preferences in settings; prediction and CSV row-failure notifications honor opt-outs.
- [x] Explicit per-user email-alert opt-in; prediction and import alert emails also honor event preferences and require SMTP configuration.
- [x] Full verification on 2026-12-07: backend 95 passed, 4 Mailpit integration tests skipped; frontend 29 tests passed across 4 files; TypeScript no-emit check and production build passed. Backend tests use isolated in-memory SQLite.
- [x] Emit campaign launch/cancellation system events and campaign completion notifications, honoring per-user preference settings.
- [x] Focused UI tests cover login, dashboard/segment filters, customer CSV, segment/campaign/offer creation, transactions, predictions, assistant responses, notification read state, and settings preferences.
- [x] Expanded UI tests cover validation/error paths, invitations/password flows, campaign lifecycle, offer redemption, and transaction refunds.
- [x] Static security review and bounded in-process throttles for login, password reset, and public marketing opt-in; identity keys are HMACed and limits return `Retry-After`.
- [ ] Security review with deployed proxy, PostgreSQL, SMTP, and load/rate-limit tests.

## Phase 12 — Deployment and operations

- [x] Dockerfiles, Compose services, persistent PostgreSQL/model volumes, local frontend/API routing, optional Ollama profile, and CI workflow.
- [x] `docker compose config` (validated in the earlier Compose verification; Docker CLI was unavailable during the 2026-12-06 application check, so Compose was not rechecked then).
- [x] Production Compose profile with private application/database ports, Caddy automatic TLS, CORS/secret placeholders, and production-disabled API docs.
- [x] Provider-agnostic production operations guide with TLS, secrets, migration, backup/restore, monitoring, and release-gate instructions.
- [x] Full Compose startup and local HTTP/API readiness checks.
- [x] Require explicit local secrets, bind development ports to loopback, and run a daily analytics snapshot worker.
- [ ] Configure and validate production TLS/proxy/rate limits, secret rotation, backups, restore drills, and monitoring in a target environment.
