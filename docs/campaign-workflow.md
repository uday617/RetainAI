# Campaign eligibility and delivery

## Current behavior

Launching an email campaign records one recipient row for each current segment member. Only customers with an active status, a valid email address, explicit email-marketing consent, and no invalid, bounced, or unsubscribed suppression are queued. Other email recipients are recorded as `suppressed` with a reason. Consent and customer lookups are scoped to the campaign organization.

Manual and in-app campaigns retain their existing queue behavior. They do not send customer emails; this email-consent check applies to the email channel.

The campaign analytics endpoint reports targeted, eligible, excluded, queued, and suppressed-by-reason counts. A stable campaign/customer idempotency key and a database uniqueness constraint prevent duplicate recipient rows.

The delivery service provides an atomic PostgreSQL claim using `FOR UPDATE SKIP LOCKED` and a fresh eligibility check that returns the customer's current email address. It re-checks consent immediately before SMTP submission. The authenticated `POST /api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver` endpoint processes a bounded local test batch. The `CAMPAIGN_EMAIL_MODE=mailpit` setting is enabled only by the Mailpit Compose overlay; it is disabled by default and production configuration rejects enabling it.

Each attempt is stored with a tenant-scoped recipient foreign key. It stores a keyed HMAC fingerprint of the destination address, not the address itself; the fingerprint lets a future trusted bounce adapter ignore a delayed event for an old address after an email change. Keep the JWT signing secret stable while bounce events for prior attempts may still arrive. Known transient SMTP 4xx rejections are retried with bounded exponential delay. An ambiguous connection failure is recorded as `outcome_unknown` and is not retried automatically, because the server may already have accepted the email. Each message uses a stable Message-ID, but SMTP does not guarantee deduplication.

Messages include a scoped unsubscribe link and `List-Unsubscribe` header. The local link uses a URL fragment so the bearer token is not sent in HTTP requests or access logs. `List-Unsubscribe-Post` is omitted in local development: one-click POST requires a secure HTTPS URL carrying an opaque token, which is not appropriate for the current localhost HTTP setup.

## Database migration

Migration `b6e2d9a14c37` adds suppression, claim, retry, and SMTP-acceptance fields to campaign recipients. Migration `c4d8f1a2e609` adds tenant-scoped delivery attempt history. Migration `d34a6c2f918e` adds keyed email fingerprints, bounce-event idempotency records, and the `bounced` recipient state. These follow the customer-consent migration. The development database is currently at `d34a6c2f918e`; a read-only check found no customer, campaign-recipient, delivery-attempt, or bounce-event rows. The additive schema is being left in place; do not downgrade or make further database changes without explicit approval. The API container can apply migrations on startup, so do not restart or recreate it during this work.

## Bounce suppression foundation

The internal `record_campaign_bounce` service accepts normalized `soft_bounce`, `hard_bounce`, or `invalid_email` events from a trusted provider adapter. Events are scoped to the organization and campaign attempt, deduplicated by provider/event ID, and store no raw address or provider payload. Events for a prior email fingerprint are retained as stale but do not suppress the customer's new address. Hard bounces and invalid addresses suppress immediately; soft bounces increment a counter and suppress at `CUSTOMER_SOFT_BOUNCE_THRESHOLD` (default `3`). Changing the customer's email resets bounce state, consistent with the consent policy.

No email provider has been selected, and there is deliberately no public bounce webhook or provider-signature implementation yet. Do not expose this service through an unauthenticated route. A future adapter must validate the provider's authenticity, map provider message metadata to the exact tenant/recipient/attempt, and only then call the internal service. The UI distinguishes bounced recipient counts from SMTP acceptance; SMTP acceptance is not delivery confirmation.

## Revenue attribution and experiment design

Campaign analytics reports **offer-attributed net revenue** only when a recorded `OfferRedemption` links a transaction to an offer whose `campaign_id` is the campaign being viewed. The event is the offer redemption/transaction link; no time-window or view-through attribution is inferred. Only successful, partially refunded, or refunded transactions with positive remaining net value count, using `amount_cents - refunded_cents`. A transaction counts once within a campaign even if it has multiple offer-redemption rows for offers in that campaign. If the same transaction is explicitly linked to offers from multiple campaigns, it is excluded from all of those campaigns' attributed revenue and reported as ambiguous. Failed, pending, cancelled, fully refunded, and unlinked purchases are not counted.

This is descriptive attribution, not proof the campaign caused a purchase. It is not total customer revenue after receiving a campaign: purchases without a recorded campaign offer redemption are intentionally unattributed. Campaign costs and ROI are not recorded. Offer-attribution fields remain separate from experiment results; `incremental_revenue_cents` in the attribution result is always `null`.

### Randomized holdout

Only email campaigns can be configured for an experiment, before launch, using `POST /api/v1/organizations/{organization_id}/campaigns/{campaign_id}/experiment`. The configuration sets a 1–50% control share (10% default) and a fixed outcome window (30 days by default, configurable from 1–365). At launch, eligible customers must have active status, a valid email address, explicit subscribed marketing-email consent, and no delivery suppression. Customers without consent are excluded from both arms. A persisted per-experiment secret and HMAC-based customer bucket assign each eligible customer deterministically to treatment or control. A unique tenant/campaign/customer constraint prevents duplicate assignment. Treatment assignments create the existing recipient queue; controls have no recipient row and the delivery service independently suppresses any control or unassigned recipient if one is inserted.

The intention-to-treat outcome window begins at assignment. Retention is a proxy defined as at least one successful purchase with positive net value in that window. Revenue is the sum of successful transaction amounts less recorded refunds, including zero for assigned customers without a qualifying purchase. The report requires both randomized arms, elapsed follow-up windows for every assignment, a completed campaign with no queued/sending recipients, and an authorized user attestation that the transaction and refund ledger is complete through the latest outcome window. Record this attestation with `POST .../experiment/outcome-coverage`; it includes the coverage timestamp and a source label. Without these conditions, outcome values and lift remain `null`, not zero. Revenue lift is not calculated when observed transactions span multiple currencies; no conversion is inferred.

Read the tenant-scoped experiment configuration, assignments, and report at `GET .../experiment`, `GET .../experiment/assignments`, and `GET .../experiment/report`. The Campaigns page now configures the experiment before launch, lists assignments, shows pending results as null, and records the required outcome-coverage attestation after completion. Offer-attributed revenue remains a separate descriptive metric from experiment incremental revenue.

Retention reporting includes a Newcombe-Wilson 95% confidence interval for the treatment-control difference. A two-sided pooled two-proportion score test reports a p-value only when every expected cell count is at least five; otherwise significance is explicitly withheld. The UI calls the value an observed retention difference and states that statistical significance alone does not establish causality. `GET .../experiment/report` accepts optional `assumed_control_retention_rate` (0.01–0.99) and `minimum_detectable_effect_percentage_points` (greater than 0 and at most 50) parameters for sample-size planning. No significance test or confidence interval is reported for revenue because the current calculation does not model the skewed customer-level revenue distribution.

Power planning is an approximate two-sided normal-theory calculation (alpha 0.05, target power 80%) for the configured randomization ratio. The operator must supply a baseline control retention assumption and a minimum detectable improvement; the app does not invent a baseline. Results say whether current assignments are below or meet that approximate target. This is a planning aid, not observed power or a guarantee that the study can detect the effect. Costs/ROI, currency conversion, and cross-campaign exposure controls remain unimplemented.

Migration `e2f6a91c4b73` adds persistent experiment and assignment tables and the tenant-scoped campaign key. Do not apply it as part of frontend/reporting work; database rollout remains a separately managed release action.

## Delivery status semantics

- `queued`: eligible for a future delivery attempt.
- `sending`: atomically claimed by a worker.
- `accepted`: the configured SMTP server accepted the message; this does not mean recipient delivery.
- `delivered`: reserved for a future provider-confirmed delivery signal.
- `failed`: an attempt reached a terminal or retry-exhaustion failure.
- `bounced`: an SMTP-accepted recipient later produced a normalized bounce event.
- `suppressed`: the recipient was ineligible; `suppression_reason` explains why.

`POST .../deliver` is available only when the backend reports Mailpit mode enabled. Captured emails are local test artifacts, not messages delivered to customers. Provider-confirmed delivery tracking and a provider-specific bounce adapter are not implemented.
