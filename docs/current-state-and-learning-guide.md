# RetainAI: build guide and current state

This guide explains the implemented slices in simple terms. The project was built in pieces so each part has an understandable boundary. The companion [checklist](development-checklist.md) records what works and what still needs real infrastructure or product data.

## How the application fits together

Think of the frontend as a shop counter, the API as the staff member who checks each request, and PostgreSQL as the locked stockroom. A browser asks the API to do something; the API checks the signed-in user and organization role; SQLAlchemy makes a parameterized database query; the API returns only the fields the page needs.

```mermaid
flowchart LR
  Browser[React and TypeScript] -->|HTTPS JSON with access token| API[FastAPI routes]
  API --> Auth[JWT and organization role checks]
  API --> DB[(PostgreSQL via SQLAlchemy)]
  API --> ML[Trusted model artifact]
  API --> Ollama[Optional local intent classifier]
  ML --> DB
  Ollama -. returns an allowlisted intent only .-> API
```

An organization ID in a URL is only a label. The backend also checks that the authenticated user belongs to that organization, then includes the organization ID in each business-data query. The frontend organization switcher changes which ID it requests; it is not a security boundary.

## Folders

| Folder | What belongs there |
|---|---|
| `frontend/src` | Pages, authentication context, API client, and reusable styling. |
| `backend/app/api/v1` | Versioned HTTP endpoints. These functions validate permissions and coordinate work. |
| `backend/app/models` | SQLAlchemy table definitions and constraints. |
| `backend/app/schemas` | Pydantic request and response validation. |
| `backend/app/ml` | Feature calculation, artifact registration, and prediction integration. |
| `backend/app/ai` | Intent providers and fixed, tenant-scoped data tools. |
| `backend/migrations` | Alembic scripts that change database tables in order. |
| `backend/tests` | API, tenancy, business-rule, and ML integration checks. |
| `ml/training` | Offline training command. It never runs automatically against customer data. |
| `ml/datasets`, `ml/models` | Local-only data and model artifacts; Git ignores their contents. |
| `docs`, `docker` | Architecture, learning notes, environment, and local deployment files. |

## A request from browser to database

1. `frontend/src/services/api.ts` attaches the short-lived access token held in memory. The refresh token is an HttpOnly cookie, so page JavaScript cannot read it.
2. A page requests an endpoint such as `GET /api/v1/organizations/{id}/segments`.
3. `backend/app/api/deps.py` validates the JWT and looks up the user's membership and role.
4. The route combines the authorized organization ID with the record ID in a SQLAlchemy `select`. Bound parameters keep user input separate from SQL syntax.
5. A Pydantic schema validates incoming values and shapes the response. The React page displays loading, empty, error, or data states.

## Authentication and organizations

**What:** accounts, organizations, roles, invitations, access tokens, refresh-token rotation, password reset, and password change.

**Why:** many businesses can use one RetainAI service while each business's information stays separate. A role is like a key card: a viewer can look at records, while an analyst can also change business data; only admins manage the organization, and owner-only actions stay restricted.

**How:** passwords are stored as Argon2 hashes. The access JWT is short-lived. The refresh token is random, stored only as a hash in `auth_sessions`, and sent to the browser in a secure HttpOnly cookie. Logout and password change revoke refresh sessions. Access tokens can remain valid until their short expiry, so password change signs the current UI out.

**Code tour:** `core/security.py` creates and validates tokens and hashes. `api/v1/auth.py` owns register/login/refresh/logout/profile/password routes. `api/v1/organizations.py` owns settings, team, invitations, roles, and audit history. `api/deps.py` is the shared membership gate.

**Practice:** add a user as a viewer to a second organization and confirm their request to the first organization's customer endpoint returns 404.

**Check yourself:** Why is hiding a navigation link in React insufficient to protect another organization's data?

## Customers, transactions, and activity

**What:** customer CRUD/archive and search; CSV import/export with a customer-page workflow; purchase records; explicit refunds; and a customer event timeline API.

**Why:** churn analysis needs a trustworthy record of who purchased, what was returned, and when customers interacted.

**How:** money is stored as integer minor units (for USD, cents). Failed, pending, and cancelled transactions do not count as revenue. A refund increases `refunded_cents`; net transaction value is `amount_cents - refunded_cents`. Customer archive is a soft change because transaction and event history can still refer to that customer. CSV import enforces a 5 MB and 5,000-row limit, checks required headers, and reports row errors and duplicates.

**Code tour:** `models/business.py` defines the tables and tenant-aware customer foreign keys. `api/v1/customers.py` performs customer queries and CSV processing; `frontend/src/App.tsx` provides permission-aware CSV upload/download and reports accepted, duplicate, and rejected rows. `api/v1/transactions.py` checks customer ownership, currency, status transitions, and refund limits. `api/v1/activity.py` validates event writes; `GET .../customers/{id}/events` reads the timeline.

**Practice:** record a 2,000-cent transaction, refund 500 cents, and confirm customer net spend is 1,500 cents.

**Check yourself:** Why does a `failed` payment have a `net_amount_cents` of zero for revenue reporting even if it has a positive amount?

## Analytics and churn definitions

The summary endpoint is database-backed: `GET /api/v1/organizations/{id}/analytics/summary`.

- **Eligible customer:** active and registered at least the chosen inactivity window ago.
- **Inactivity churn:** eligible customers with no successful purchase in that window divided by all eligible customers.
- **Retention:** one minus that inactivity-based churn rate for the same group.
- **Revenue at risk:** trailing 365-day net spend multiplied by each customer's latest stored model score, grouped by currency.
- **Average recorded lifetime value:** historical net successful spend divided by all stored customers, including customers without a purchase. This describes past spend and does not forecast future value.

These are operational definitions, not universal definitions. The overview shows KPI cards, latest risk distribution, monthly growth/revenue charts, and historical churn/retention charts. A dedicated worker records one daily organization-level snapshot using that organization's configured inactivity window. Each monthly point uses the latest snapshot in that month. Collection starts at deployment and never fabricates earlier values. Segment-filtered trends intentionally omit churn history because segment membership at past dates is not inferred.

**Practice:** compare the summary with a manually counted set of five eligible customers. Explain the denominator before calculating a percentage.

**Check yourself:** Why does RetainAI return `null` churn rate when no customer is old enough to be eligible?

## Segmentation

**What:** reusable customer groups built from an allowlisted rule language.

**Why:** a team can target understandable groups such as inactive customers or high-spend customers without writing SQL.

**How:** Pydantic rejects unknown rule keys. The backend maps each supported key to a fixed SQL expression. Refresh compares the current matches with the last snapshot; it sets `exited_at` on customers who leave and creates a new membership interval for customers who join. This keeps a simple history of membership changes.

**Code tour:** `schemas/segment.py` defines the supported rule vocabulary. `api/v1/segments.py::_candidate_query` builds only fixed expressions; `refresh_segment` records the membership difference; `segment_members` returns organization-scoped current members.

**Practice:** make a segment with `inactive_days_at_least: 60`, refresh it, add a recent successful purchase for one member, then refresh and confirm that member exits.

**Check yourself:** Why should a segment rule reject an extra key called `sql` instead of ignoring or executing it?

## Churn model

**Target definition:** the training documentation defines churn as no successful transaction in the 90 days after `observed_at`. Rows without a complete future observation window should be excluded before creating the CSV. This prevents the model from learning from information that would not have been available on prediction day.

**Features:** days since most recent successful purchase; successful purchase count and net spend over 365 days; average order value; all activity events over 90 days; and support requests over 90 days. `backend/app/ml/features.py` calculates these features with bulk organization-scoped queries.

**Training:** `ml/training/train.py` checks the required columns, handles missing numeric values with median imputation, and compares Logistic Regression and Random Forest on a selection partition. With `observed_at`, it creates distinct chronological fit, selection, calibration, and final-test partitions, keeps same-date rows together, and purges the full label horizon between periods. The final test is evaluated only after model selection and calibration. Without `observed_at`, it uses seeded stratified random partitions and marks that limitation in the manifest. The JSON report records the input SHA-256, runtime/library versions, seed, split protocol, selection metrics, final-test Precision, Recall, F1, PR-AUC, ROC-AUC, confusion matrix, and baseline. Reports state that metrics are limited to the supplied dataset and do not establish RetainAI business-customer performance. A real-data registration manifest must include a sidecar metadata JSON that explicitly states `"demonstration_only": false`; this is an operator attestation, not automatic verification of data approval.

**Public benchmark:** `ml/training/prepare_uci_online_retail_ii.py` converts UCI Online Retail II into customer snapshots with a complete prior 365-day feature window and future 90-day label window. UCI identifies this actual transaction history as spanning 2009-12-01 to 2011-12-09 and licenses it CC BY 4.0. It removes customer IDs from the derived CSV and leaves event/support features missing because the source has no such data. The prepared file has 43,010 rows but only ten eligible monthly observation dates, from 2010-12-01 to 2011-09-01. The current strict split has zero selection rows and zero calibration rows after the 90-day purges, so no model or metrics were produced. See [public-dataset-ml-evaluation.json](./public-dataset-ml-evaluation.json) for the source/license, hashes, split dates and blocked status. The KKBox competition landing page was reachable, but anonymous access did not expose data or rules/license terms; it was not downloaded or used. Previously saved benchmark metrics selected using the final test period remain invalid and demonstration artifacts remain blocked from organization registration.

**Registration and inference:** `python -m app.ml.register_model` associates a trusted local artifact with one organization only when its manifest includes dataset metadata explicitly marked `demonstration_only: false`. UCI/demo and unclassified legacy artifacts are rejected. The organization owner must use an approved, de-identified real dataset and retain its provenance before training/registration. The prediction API accepts only that organization's registered model and active customers, writes each score to `predictions`, and creates completion/high-risk notifications. It explains a score with one-feature-at-a-time replacement by the training median. This is a model sensitivity check, not a cause or proof about a customer.

The test suite uses a small synthetic fixture to verify the mechanics. No synthetic artifact is included in the project or presented as a trained business model. Real scoring stays unavailable until real labeled history is provided and registered.

**Practice:** train using an approved, de-identified historical dataset with a time column and a complete set of purged time partitions. Compare final-test PR-AUC with the test positive-rate baseline. The included UCI dataset cannot meet the required 90-day purges across four periods, so the trainer intentionally rejects it instead of emitting a misleading evaluation.

**Check yourself:** What data leakage can happen if a customer's later cancellation is included in a feature measured before the prediction date?

## Assistant

The assistant supports questions about inactivity churn, high-risk scores, inactive customers, high spending, and campaign recipient statuses. It selects an intent from an allowlist, then Python runs a fixed SQLAlchemy query scoped to the current organization. User text never becomes SQL. Responses include their supporting figures and limits.

Conversation and message history belong to both an organization and a user. The API limits a user to 30 messages per hour. The default intent router is keyword-based. Optional Ollama support classifies an intent only; it receives no customer result rows, and its JSON is validated against a fixed schema before a backend tool runs. A typed local-provider outage falls back to keyword classification, while database/tool errors are not mislabeled as provider outages. It is not a general-purpose chatbot yet.

**Practice:** ask “Show customers who have not purchased in 60 days,” then inspect the supporting data. Try an unrelated question and observe the assistant explain which data tools it supports.

**Check yourself:** If an Ollama response contains SQL text, what happens? (Answer: it fails the intent schema and no query is run.)

## Campaigns, offers, and measurement

Campaign launch snapshots current segment members into a recipient queue. `queued` means no email or message was sent. Delivery statuses must come from a real integration before RetainAI can say something was delivered. Campaign analytics report net revenue only for explicitly offer-redemption-linked transactions; ambiguous transactions linked to offers from multiple campaigns are excluded. This descriptive attribution is not incremental revenue, ROI, or proof of campaign-caused retention. Email campaigns can now persist randomized treatment/control assignments and report intention-to-treat retention and net-revenue point estimates only after full follow-up and an authorized transaction/refund-coverage attestation. Controls have no recipient rows and delivery guards reject controls/unassigned customers; campaign treatments require valid marketing-email consent at assignment and again at delivery. Lift is kept separate from offer-attributed revenue and remains unavailable without valid outcome coverage. See [campaign workflow](campaign-workflow.md).

Offers use fixed rules. The backend checks current dates, organization currency, transaction status, customer/transaction ownership, minimum spend, and per-customer/total limits each time it validates or redeems. Percentage discounts use whole percentages; fixed discounts use minor currency units. Redemption is written with an audit event. A database row lock serializes limit checks on PostgreSQL.

**Code tour:** `api/v1/campaigns.py` owns campaign lifecycle and recipient queueing; `api/v1/offers.py::_evaluate` is the shared eligibility function for validate and redeem. The UI says queueing is not delivery.

**Practice:** create a 10% offer and try redeeming it twice for a customer whose per-customer limit is one.

**Check yourself:** Why is a 5% observed response rate not proof that the campaign caused five percent of customers to stay?

## Notifications, settings, and audit trail

Notifications are organization/user scoped, listable, filterable to unread, and markable as read. Settings persist per-user, per-organization preferences for prediction completion, high-risk customers, campaign completion, import failures, and system events. Prediction completion, high-risk results, customer CSV row-import failures, campaign launch/cancellation events, and campaign completion honor their event preferences. Email delivery is separately opt-in, respects each event preference, and requires configured SMTP; SMTP failures are logged without undoing the business operation.

Settings allow profile name changes, organization name/currency/inactivity-window changes (subject to role and currency-lock rules), team invitations/role changes/removals, and password change. Invitation and password-reset email require SMTP. Audit logs record important organization, customer, transaction, segment, campaign, offer, prediction, and security changes; secrets are excluded.

## API groups currently available

All routes are under `/api/v1`. Business routes require authentication and organization membership; mutating routes apply role rules.

| Group | Main routes |
|---|---|
| Auth | `/auth/register`, `/login`, `/refresh`, `/logout`, `/forgot-password`, `/reset-password`, `/change-password`, `/me` |
| Organizations | `/organizations`, `/organizations/{id}`, `/{id}/members`, `/{id}/members/invitations`, `/{id}/audit-logs` |
| Customers | `/{id}/customers`, `/{id}/customers/import`, `/{id}/customers/export`, `/{id}/customers/{customer_id}/events`, `.../transactions` |
| Transactions/activity | `/{id}/transactions`, `/{id}/customers/{customer_id}/events` (read timeline), `/{id}/events` |
| Analytics | `/{id}/analytics/summary`, `/{id}/analytics/trends` (both support current `segment_id`) |
| Segments | `/{id}/segments`, `/{id}/segments/{segment_id}/refresh`, `.../members` |
| Predictions | `/{id}/predictions/run`, `/`, `/metrics`, `/model-versions`, `/customers/{customer_id}` |
| Campaigns/offers | `/{id}/campaigns`, `.../{campaign_id}/launch`, `.../analytics`, `/{id}/offers`, `.../{offer_id}/validate`, `.../redeem` |
| Assistant | `/{id}/ai/chat`, `/{id}/ai/conversations`, `.../{conversation_id}/messages` |
| Notifications/settings | `/{id}/notifications`, `/{id}/notifications/{notification_id}/read`, `/{id}/notifications/preferences`, `/auth/me`, `/organizations/{id}` |

## Run and verify

From the workspace root, run `backend\.venv\Scripts\python.exe -m pytest`, or from `backend/` run `\.venv\Scripts\python.exe -m pytest`. From `frontend/`, run `npm run test` and `npm run build`. Alembic can be checked with `python -m alembic upgrade head` after setting `DATABASE_URL` to a reachable database.

Current run verification: 88 backend tests pass and 4 Mailpit integration tests are skipped because the local Mailpit service is unavailable; 26 frontend tests pass; standalone TypeScript checks and the frontend production build pass; and development, Mailpit-overlay, and production Compose configurations validate. These application tests use in-memory SQLite and do not verify production infrastructure. No services were started in the current run, and live container health was not checked. The UCI trainer requires separate fit, selection, calibration, and final-test partitions with complete label-horizon purges; the checked-in 10-date benchmark is too short and is rejected. Previously generated UCI metrics selected a model using the final test period and are not valid evaluation evidence.

**Development database status:** The Compose development database is at Alembic revision `d34a6c2f918e`. A read-only check found one organization and no customers, campaign recipients, delivery attempts, or bounce events. The consent/campaign migrations reached this database unintentionally; the user chose to leave the additive schema in place. The API was not restarted afterward, and no new readiness or drift check has been claimed. Do not downgrade or make further database changes without explicit approval.

## Important unfinished work

- Obtain organization-approved labeled history with enough time coverage for fit, model selection, calibration, and final testing. The public UCI benchmark is demonstration-only, too short for the strict split, and not customer data; do not use its historical metrics for decisions.
- Allow the daily churn/retention snapshot series to accumulate. The dashboard shows organization-level history only and explicitly does not backfill or imply historical segment membership.
- Select and configure a production SMTP provider for transactional email. Campaign email remains disabled in production; the current send path is Mailpit-only, and no provider-specific bounce webhook or signature validation exists.
- Collect campaign costs and define ROI, confidence-interval/power analysis, and cross-campaign exposure controls before using experiment point estimates for decisions. The new holdout migration has not been applied to any database.
- Complete deployment-specific TLS/proxy configuration, secret rotation, backup/restore drills, monitoring, and a shared rate-limit backend before horizontal scaling, following the [production operations guide](production-operations.md). Local rate limits are process-memory based and reset on process restart.
- The static security review found and addressed missing rate limits for login, password reset, and public opt-in. Deployment CORS values, proxy trust, and real provider behavior still require environment-specific verification. GitHub Actions CI does not validate production infrastructure.
