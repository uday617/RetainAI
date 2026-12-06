# Production deployment and operations

This guide is a deployment checklist, not evidence that a production environment has been provisioned or tested. The checked-in Compose stack is for local development. PostgreSQL, TLS termination, backups, SMTP delivery, monitoring, and restore procedures must be validated in the target environment before launch.

## Ready-to-configure production Compose profile

`docker-compose.production.yml` adds Caddy automatic TLS and removes public host ports from PostgreSQL and the application containers. It explicitly runs the Compose-managed PostgreSQL service; it does not switch to a managed external database based on the URL. Copy `production.env.example` to a protected environment file, replace every `__REPLACE_ME__` marker with reviewed values, then validate and start it with:

```powershell
docker compose --env-file production.env --file docker-compose.production.yml config
docker compose --env-file production.env --file docker-compose.production.yml up --build -d
```

This profile is not live until DNS for `RETAINAI_DOMAIN` points to the server and ports 80/443 are reachable. The public edge serves the frontend and only `/api/*` plus `/health/*`; FastAPI documentation routes are disabled by `APP_ENV=production`.

## Deployment boundary

Use a managed PostgreSQL service or a deliberately operated PostgreSQL cluster. Put the web service behind a maintained TLS reverse proxy or load balancer, and allow inbound traffic only to that edge. Do not publish the API port or PostgreSQL port publicly. The development Compose file binds API port `8000` and web port `8080` only to localhost, and the web Nginx configuration listens on plain HTTP; neither is a production edge configuration.

The backend Docker command runs `alembic upgrade head` before starting Uvicorn. This is convenient for a single local Compose instance, but multiple replicas must not race to migrate the same database. For production, run migrations once as a release job, verify the result, then start or roll the application replicas using a reviewed deployment configuration.

## Required configuration

Set values through the hosting platform's secret manager or protected environment configuration. Never use the development defaults in `.env.example` or `docker-compose.yml`.

| Setting | Production requirement |
|---|---|
| `APP_ENV` | Set to `production`; this enables the refresh cookie's `Secure` flag and validates production secrets. |
| `DATABASE_MODE` | The checked-in production Compose file fixes this to `compose`. Use `managed` only in a separately reviewed deployment definition that omits the Compose `db` service. |
| `JWT_SECRET_KEY` | Generate a unique high-entropy secret of at least 32 characters. Keep it private and define a rotation/revocation plan. |
| `DATABASE_URL` | Use the host and credentials for the explicitly selected database mode; use TLS and a dedicated least-privilege role for managed PostgreSQL. |
| `POSTGRES_PASSWORD` | Required only for Compose mode. It must match the decoded password in `DATABASE_URL`; URL-encode reserved characters in the URL. Never supply it in managed mode. |
| `RETAINAI_DOMAIN` | Set a real public hostname; it must match the canonical `FRONTEND_URL` host. |
| `CORS_ORIGINS` | Replace the local origins with the exact HTTPS frontend origins. Do not use wildcard origins with credentials. |
| `FRONTEND_URL` | Set the canonical HTTPS origin used in email links. |
| `SMTP_*` | Leave all SMTP credentials blank to keep email unconfigured. If configuring delivery, set host, sender, username, password and a supported secure port; use STARTTLS on 587 or implicit TLS on 465. |
| AI settings | Keep disabled unless the provider, data flow, retention policy, and access controls have been reviewed. Do not send customer records to an unapproved provider. |

### PostgreSQL

Choose exactly one database mode; production settings reject missing/ambiguous mode configuration and do not rewrite database hosts.

**Compose-managed PostgreSQL:** The checked-in `docker-compose.production.yml` supports this mode. It sets `DATABASE_MODE=compose`, uses the service hostname `db`, and requires `POSTGRES_PASSWORD` to match the URL-decoded password in `DATABASE_URL`. Keep the URL username and database name `retainai`; percent-encode reserved characters in the URL password (for example, `@` as `%40`) while leaving `POSTGRES_PASSWORD` as the raw secret. Quote raw values containing Compose interpolation/comment characters using Compose's supported single-quoted env-file syntax. The Compose database volume is persistent. Treat this as a deliberately operated database service, not as a managed provider database.

**Managed external PostgreSQL:** Use a separately reviewed deployment definition that sets `DATABASE_MODE=managed`, points `DATABASE_URL` at the provider's actual hostname, and does not start the Compose `db` service or pass `POSTGRES_PASSWORD`. Configure the provider's TLS, certificate verification, private networking/IP allowlists, encryption at rest, automated point-in-time recovery, and connection limits. The checked-in Compose production profile is not an external-database mode; changing only `DATABASE_URL` is insufficient and is rejected.

For either mode, use a dedicated least-privilege application role, a non-default password and a production secret manager. Do not use the development database. Review migrations before release; the API container currently applies migrations at startup, so production deployments must serialize startup to one migration-capable instance or use a reviewed release-job override before scaling.

### SMTP configuration

SMTP is unconfigured when `SMTP_HOST`, `SMTP_FROM_EMAIL`, `SMTP_USERNAME`, and `SMTP_PASSWORD` are all blank. If any is supplied, production validation requires all four, rejects example/default placeholders, and requires a secure supported transport: port 587 with `SMTP_STARTTLS=true`, or port 465 with implicit TLS. The production Compose file passes `SMTP_STARTTLS` (default true); port 465 continues to use implicit TLS in the email client. Provider authentication, sender-domain authentication, bounce verification, and delivery tests remain separate release gates. `CAMPAIGN_EMAIL_MODE` is forced to `disabled` by production Compose and production settings reject attempts to enable campaign delivery.

### DNS and HTTPS

Create the production DNS A/AAAA records for `RETAINAI_DOMAIN` and confirm they resolve to the intended edge before launch. Allow inbound 80/443 only to Caddy, with 80 available for ACME challenges/HTTP redirect; keep PostgreSQL, API and worker ports private. Verify Caddy certificate issuance, renewal, HTTPS redirect, hostname validation, HSTS/security headers, and proxy behavior using a non-customer test account. Confirm `CORS_ORIGINS` and `FRONTEND_URL` use the exact canonical HTTPS origin. Do not represent a valid Compose config as proof that DNS, certificate issuance, or TLS is working.

### SMTP and bounce verification

Choose a provider with authenticated TLS submission, configure sender-domain SPF, DKIM and DMARC, and use a dedicated production sender identity. Verify password reset, invitation, opted-in workspace alerts, delivery errors and redacted logs using controlled test accounts. The campaign delivery path is intentionally disabled in production; do not enable it as part of this release. The Campaigns page supports holdout setup, assignment review, outcome-coverage attestation, and retention reporting. Retention intervals and p-values use the experiment report's stated safeguards; revenue remains a point estimate without inferential statistics. Validate these controls in a non-production environment before relying on results.

No public provider bounce webhook or provider-signature verifier currently exists. No provider or signed event format has been selected, so this project does not accept provider bounce/complaint callbacks; do not expose the internal bounce processor as an HTTP endpoint or accept unsigned production events. After selecting a provider, implement only its documented signature/timestamp scheme with replay protection, idempotent event IDs, strict payload bounds, tenant/recipient/attempt correlation, and hard/soft/invalid/complaint suppression tests. Confirm unsubscribe and complaint events update suppression before any subsequent send. SMTP acceptance is not final delivery.

### Marketing consent release gate

Before any marketing delivery is enabled, obtain legal/compliance approval for the relevant jurisdictions and channel, consent wording and purpose, evidence and retention requirements, unsubscribe/withdrawal behavior, suppression-list handling, sender identity, and complaint processing. Confirm every recipient has current, affirmative, channel-specific marketing consent and a valid address; do not infer consent from account registration, an existing customer record, or transaction history. Perform a dry-run that reports eligible/suppressed counts without sending, then test only internal addresses. The current production configuration forces campaign email mode off; do not remove that gate until provider authentication, bounce/complaint webhooks, unsubscribe, rate limits, suppression, and a separately approved release are verified. No campaign email should be sent during this task.

The development Compose file uses local CORS origins and loopback-only host port bindings; it is not the production edge. The production Compose profile takes CORS and canonical origin values from its protected environment, keeps API/database ports private, and sets `APP_ENV=production` to disable public API documentation. Validate these properties in the rendered production configuration before deployment.

## TLS, proxying, and request limits

Terminate TLS at a trusted edge and redirect HTTP to HTTPS. Configure the edge with a valid certificate, automatic renewal, modern TLS settings, request/body limits, timeouts, and security headers. Keep the application and database on private networks. Configure forwarded headers only when the application can trust the proxy source; do not trust arbitrary client-supplied forwarding headers.

The checked-in Nginx config has an edge limit on `/api/v1/auth/`, but the production Compose profile uses Caddy. The API therefore also enforces application-level limits for login (10 per normalized email per 15 minutes; 30 per source IP per minute), password-reset initiation (3 per email per hour; 30 per IP per minute), and marketing opt-in initiation (3 per organization/email per hour; 30 per IP per minute). Password-reset completion, invitation acceptance, opt-in confirmation, unsubscribe, and refresh endpoints also have per-IP limits. Rejections return `429` and `Retry-After`.

The limiter stores a bounded number of rolling-window buckets in process memory; identity keys are HMACed and raw email addresses are not retained in limiter keys. In production it uses the rightmost valid `X-Forwarded-For` address. The checked-in Caddyfile overwrites that header with its connected client address, and production Compose keeps the API private behind Caddy. Do not expose the API port directly or add an upstream proxy without revisiting trusted-client-IP handling. Buckets reset on process restart and are not shared across replicas. Keep a single API process or add a shared/distributed limiter before scaling horizontally. Monitor 429 responses and tune limits against legitimate traffic.

Confirm upload limits at both proxy and API layers; customer import supports at most 5 MB and 5,000 rows.

## Database release and migration procedure

`backend/alembic.ini` intentionally leaves `sqlalchemy.url` blank. An explicitly configured Alembic URL takes precedence; otherwise migrations use the validated application setting `DATABASE_URL` (including the protected local `.env` fallback). This prevents the environment from silently replacing a URL supplied for an isolated migration test. Always verify the target database name before applying migrations; never use the development database for migration validation.

1. Review the migration diff and ensure the migration is backward-compatible with the rollout strategy.
2. Take and verify a restorable backup before schema changes.
3. Run `alembic upgrade head` once using the production release job and the intended database URL.
4. Run `alembic check` in a controlled environment where supported, then start the application.
5. Verify `/health/live`, `/health/ready`, authentication, tenant-scoped reads, and representative writes.
6. Monitor error rates and database connections during rollout. Keep a rollback plan; schema downgrades are not a substitute for restoring data.

## Backups and restore drills

Choose and document recovery point and recovery time objectives with the business owner. Enable provider-managed automated backups and point-in-time recovery where available. Encrypt backup data in transit and at rest; for exported dumps, use an approved authenticated encryption method (for example age or GPG with a key held in a separate secret manager), never store the key beside the dump. Copy encrypted backups to a separate account/provider or region with access controls, immutability/object lock where available, and a documented retention policy. Restrict restore permissions and audit access.

For a logical backup, use a secured host with PostgreSQL client tools and a protected connection string (for example `PG_DUMP_URL`). Stream or stage the archive only on encrypted ephemeral storage, encrypt it with an approved tool before writing to persistent storage or uploading, and transfer it directly to the approved off-site destination. Do not put database URLs or encryption passphrases in command-line arguments, logs, scripts, or source control. The local helper in `docs/database-backups.md` creates an unencrypted development dump and is not a production backup procedure.

Restore an encrypted backup into a new isolated database first, never over the only production copy. Decrypt only into a restricted encrypted temporary volume, validate the archive, and use `pg_restore` against the isolated target. Handle temporary plaintext staging copies under the approved storage-lifecycle policy; never remove or overwrite any retained backup archive.

Store backup encryption keys separately from the backup files. Verify restore integrity, migrations, login, organization isolation, customer/transaction totals, and model metadata. Record the restore duration and any data loss against the agreed objectives. A successful backup job without a successful restore drill is not verified recovery.

Run and record a restore drill before launch and on a scheduled cadence: restore to a fresh isolated database, validate checksums, schema/migration state, representative tenant isolation and business totals, then securely dispose of only that temporary restored copy under the approved retention policy. Never restore over the only production database as a test.

## Monitoring and incident readiness

Collect structured application and proxy logs with request IDs; exclude access tokens, refresh cookies, passwords, reset tokens, and unnecessary customer data. Alert on:

- Readiness failures, elevated 5xx/429 responses, latency, and process restarts.
- Database storage, connection saturation, failed backups, and failed restore drills.
- SMTP delivery failures and repeated authentication failures.
- Unexpected prediction/model errors and model freshness/calibration status.

Define an owner and runbook for incidents, secret rotation, account/session revocation, data access requests, and recovery. Keep audit logs available to authorized organization administrators, while applying a documented retention policy.

For production, select an external monitoring/alerting destination with an approved zero-cost tier or self-hosted alternative; do not assume one is configured. Alert on service readiness, HTTP 5xx/429 rates, latency, container restarts, CPU/memory/disk, database connections/storage, snapshot-worker freshness, backup completion/age, SMTP failures, and bounce/complaint rates. Use request IDs and structured logs, centralize them with access controls and retention limits, and redact credentials, cookies, tokens, message bodies, and unnecessary customer data. Test alert delivery and escalation ownership before release; record how to pause campaigns and revoke provider credentials during an incident.

## Deployment and rollback

1. Prepare a release from reviewed source and pinned dependencies; record the source revision, image identifiers, configuration version, and release owner.
2. Verify production secrets and DNS/TLS configuration through the approved secret manager without printing secret values. Confirm the campaign email kill switch remains off.
3. Take a verified encrypted off-site backup and confirm a restore point exists.
4. Review the migration and compatibility plan. Run migrations once as a serialized release action; do not start multiple migration-capable replicas concurrently. Do not use destructive downgrades as rollback.
5. Deploy the new API/web/worker images with a staged or rolling strategy. Verify readiness, authentication, tenant isolation, read/write smoke tests, snapshot-worker progress, and redacted logs.
6. Monitor error, latency, database, backup, SMTP, and security alerts during the agreed observation period. Do not activate production marketing delivery without its separate consent/provider release approval.
7. If checks fail, stop rollout and route traffic back to the last known-good application images only if they remain compatible with the applied schema. For incompatible schema/data changes, use the reviewed forward-fix or restore plan against a separately verified copy; never delete volumes or overwrite the only database.
8. Record the decision, impact, recovery point, and follow-up actions. Re-run smoke tests after rollback.

The Compose profile is a starting point, not a fully automated blue/green deployment or tested rollback system. Validate these procedures in the target provider before production.

## Release gates not verifiable from this workstation

- Start PostgreSQL and apply migrations against the target PostgreSQL version.
- Run the full Compose stack and browser workflows behind the production-like proxy.
- Verify TLS, proxy trust, auth rate limits, secure cookies, upload limits, SMTP delivery, and secret rotation.
- Restore a recent backup into an isolated environment and record measured recovery results.
- Add deployment-specific monitoring, alert routing, and incident ownership.
- Train/evaluate a model using organization-approved labeled data; do not register the synthetic test model as a business model.
