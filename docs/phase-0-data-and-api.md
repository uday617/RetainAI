# RetainAI data model and API outline — Phase 0

## 1. Relationship overview

Every business entity is owned by an organization, directly or through a customer relationship. Membership joins users to organizations and holds the organization-specific role.

```mermaid
erDiagram
  USER ||--o{ MEMBERSHIP : joins
  ORGANIZATION ||--o{ MEMBERSHIP : includes
  ORGANIZATION ||--o{ CUSTOMER : owns
  CUSTOMER ||--o{ TRANSACTION : makes
  CUSTOMER ||--o{ ACTIVITY_EVENT : performs
  CUSTOMER ||--o{ PREDICTION : receives
  MODEL_VERSION ||--o{ PREDICTION : generates
  ORGANIZATION ||--o{ SEGMENT : defines
  SEGMENT ||--o{ SEGMENT_MEMBERSHIP : contains
  CUSTOMER ||--o{ SEGMENT_MEMBERSHIP : belongs
  ORGANIZATION ||--o{ CAMPAIGN : owns
  CAMPAIGN ||--o{ CAMPAIGN_RECIPIENT : targets
  CUSTOMER ||--o{ CAMPAIGN_RECIPIENT : receives
  CAMPAIGN_RECIPIENT ||--o{ OFFER_REDEMPTION : redeems
  USER ||--o{ AUDIT_LOG : performs
  ORGANIZATION ||--o{ AUDIT_LOG : scopes
  USER ||--o{ AUTH_SESSION : owns
```

### Planned entities

- **User:** global identity, unique normalized email, password hash, active state, timestamps.
- **Organization:** tenant name, settings, configured currency/locale, timestamps.
- **Membership:** organization/user pair, role, status, invitation metadata. Unique per organization/user.
- **AuthSession:** hashed refresh-token/session identifier, expiry, rotation/revocation timestamps.
- **PasswordReset:** single-use hashed reset token and expiry; token delivery handled by configured provider.
- **Customer:** organization-scoped external ID (optional), contact fields, status, timestamps, archive state. Email uniqueness policy should be organization-specific and documented.
- **Transaction:** organization and customer IDs, amount in minor units or fixed-precision decimal, currency, status, purchase timestamp, product metadata, refund linkage/status.
- **ActivityEvent:** organization and customer IDs, event type, timestamp, validated JSON metadata.
- **ModelVersion:** organization/global model scope, version, training window, feature/target definitions, metrics, calibration status, artifact reference.
- **Prediction:** organization and customer IDs, model version, probability, risk band, prediction timestamp, explanation payload/feature values.
- **Segment:** organization, name, definition/version, created by; rule-based first.
- **SegmentMembership:** segment/customer pair and effective interval, to retain membership history.
- **Campaign:** organization, name, audience/segment, status, schedule, channel, objective and timestamps.
- **CampaignRecipient:** customer/campaign delivery state and response events; avoid duplicate sends via idempotency key.
- **Offer:** campaign, eligibility rules, discount/cap/expiry and redemption limits.
- **OfferRedemption:** offer/customer/transaction link and redemption time.
- **AuditLog:** organization, actor, action, target type/id, safe metadata, timestamp.
- **Notification:** organization/user, type, read state, safe payload, timestamp.

Foreign keys and uniqueness constraints should include tenant keys where useful (for example `(organization_id, customer_id)`) so accidental cross-tenant relationships are rejected by the database as well as application checks. Soft archive is preferred for customer records referenced by transactions/events.

## 2. API conventions

- Base path: `/api/v1`.
- JSON request/response unless an endpoint explicitly returns a CSV file.
- Pydantic validates request bodies and query values; response schemas avoid exposing internal fields.
- Use consistent error bodies: `{ "error": { "code": "...", "message": "...", "request_id": "..." } }`; validation errors may include safe field-level details.
- List endpoints use `limit` and `cursor` (or documented page/page_size) consistently, with validated sort/filter fields.
- Mutating import, campaign, and redemption operations should accept idempotency keys where retries could duplicate work.
- Organization IDs are not authorization credentials. Every endpoint derives permissions from the authenticated user and membership.

## 3. Planned endpoint groups

| Group | Example routes | Access intent |
|---|---|---|
| Health | `GET /health/live`, `GET /health/ready` | Operational checks; readiness includes database connectivity without revealing secrets. |
| Auth | `POST /auth/register`, `POST /auth/login`, `POST /auth/refresh`, `POST /auth/logout`, `POST /auth/forgot-password`, `POST /auth/reset-password`, `GET /auth/me` | Public routes are rate-limited; account actions return generic responses where needed to prevent account enumeration. |
| Organizations | `POST /organizations`, `GET /organizations`, `GET/PATCH /organizations/{org_id}`, `POST /organizations/{org_id}/members/invitations`, `PATCH/DELETE /organizations/{org_id}/members/{user_id}` | Member roles are checked server-side; Owner/Admin restrictions apply. |
| Customers | `GET/POST /organizations/{org_id}/customers`, `GET/PATCH/DELETE /organizations/{org_id}/customers/{customer_id}`, `POST /organizations/{org_id}/customers/import`, `GET /organizations/{org_id}/customers/export` | Organization-scoped CRUD, search, filters, pagination; delete archives by default. |
| Activity | `GET/POST /organizations/{org_id}/customers/{customer_id}/events`, `GET /organizations/{org_id}/events` | Member read; permitted roles write; event metadata is bounded and validated. |
| Transactions | `GET/POST /organizations/{org_id}/transactions`, `GET/PATCH /organizations/{org_id}/transactions/{transaction_id}`, `POST /organizations/{org_id}/transactions/{transaction_id}/refunds` | Refund is an explicit operation with amount and idempotency validation. |
| Analytics | `GET /organizations/{org_id}/analytics/summary`, `/trends`, `/risk-distribution`, `/segments`, `/campaigns` | Read access; date/currency/activity definitions are explicit in response metadata. |
| Segments | `GET/POST /organizations/{org_id}/segments`, `GET/PATCH/DELETE /organizations/{org_id}/segments/{segment_id}`, `GET .../members` | Rule definitions use an allowlisted filter grammar. |
| Predictions | `POST /organizations/{org_id}/predictions/run`, `GET /organizations/{org_id}/predictions`, `GET /organizations/{org_id}/customers/{customer_id}/predictions/latest` | Authorized users only; model metadata and calibrated status returned. |
| Assistant | `POST /organizations/{org_id}/assistant/conversations`, `GET .../conversations/{id}`, `POST .../conversations/{id}/messages` | Tool calls are fixed, audited, and scoped to caller's tenant and role. |
| Campaigns/offers | CRUD under `/organizations/{org_id}/campaigns` and `/offers`; recipient and redemption subroutes | Role checked; eligibility revalidated on redemption. |
| Audit/notifications | `GET /organizations/{org_id}/audit-logs`, `GET/PATCH /organizations/{org_id}/notifications` | Audit access restricted; no secret values in payloads. |

These are a contract outline, not a claim that endpoints exist. Detailed schemas, status codes, and pagination are written alongside each implementation phase.

## 4. Tenant authorization rule

For every business request, the API must: validate the access token; resolve the organization membership; verify role permission; query by the trusted organization ID and resource ID together; and return not-found or forbidden consistently without revealing another tenant's records. Tests should create two organizations and prove list, detail, update, delete, export, analytics, prediction, and assistant tools cannot cross the boundary.
