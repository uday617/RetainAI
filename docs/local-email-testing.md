# Local email testing with Mailpit

Mailpit is a local SMTP capture service. It lets developers inspect messages without sending them to real recipients. **A message shown in Mailpit was captured locally, not delivered to its recipient.** Do not use this setup for production.

## Start the local stack with Mailpit

From the project root:

```powershell
docker compose -f docker-compose.yml -f docker-compose.mailpit.yml up -d --build
```

Open the Mailpit inbox at [http://localhost:8025](http://localhost:8025). The SMTP listener is bound to `127.0.0.1:1025`; the API container connects to it over the Compose network using the hostname `mailpit`.

The Mailpit overlay configures only the development API with:

- SMTP host `mailpit`, port `1025`
- STARTTLS disabled for Mailpit’s local SMTP listener
- No SMTP username or password
- A local sender address (`retainai@localhost` by default)
- `CAMPAIGN_EMAIL_MODE=mailpit`, which enables only bounded local campaign test batches

Ports are bound to loopback, not exposed to the LAN. Do not put real customer addresses or data in local test messages.

## Test password reset, invitations, and notifications

The dedicated integration tests send messages through SMTP and inspect Mailpit without printing message bodies or one-time tokens:

```powershell
Set-Location backend
$env:MAILPIT_URL = "http://127.0.0.1:8025"
.\.venv\Scripts\python.exe -m pytest tests\test_mailpit_integration.py -q
Remove-Item Env:\MAILPIT_URL
```

The tests cover a usable password-reset link, a usable organization invitation, an opted-in workspace notification, and an opted-in campaign email with a scoped unsubscribe link. Without `MAILPIT_URL`, these integration tests are skipped; the regular backend test suite does not require Mailpit.

To queue an email campaign, its customers must have explicitly confirmed consent. The campaign page shows a **Send Mailpit test batch** action only when the API confirms the local Mailpit configuration is enabled. Each batch is limited to 10 recipients. SMTP acceptance is recorded separately from delivery; Mailpit does not deliver messages to recipients. Local campaign messages include a `List-Unsubscribe` link using a URL fragment. One-click `List-Unsubscribe-Post` is intentionally omitted until a secure HTTPS deployment is available.

To stop the local stack, run the matching Compose project command:

```powershell
docker compose -f docker-compose.yml -f docker-compose.mailpit.yml down
```

This stops services but does not remove PostgreSQL volumes. The separate production Compose file does not include Mailpit and retains SMTP STARTTLS by default.

## Production SMTP

Production SMTP remains configured through `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_FROM_EMAIL`. `CAMPAIGN_EMAIL_MODE` is disabled by default and explicitly disabled in the production Compose configuration. Production configuration rejects enabling campaign delivery. `SMTP_STARTTLS` defaults to `true`, preserving the existing STARTTLS behavior for ports such as 587; port 465 continues to use implicit TLS. Keep credentials in protected environment configuration, not source control. The application logs only that the SMTP server accepted a message; SMTP acceptance alone does not confirm final delivery.

SMTP connection failures are handled without logging message bodies or one-time links. Password reset and invitation endpoints return safe errors; optional workspace notification email failures are logged without undoing the underlying notification/business action.
