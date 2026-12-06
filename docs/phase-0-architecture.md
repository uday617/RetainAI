# RetainAI architecture — Phase 0

## 1. Architecture overview

RetainAI uses a browser client, a versioned FastAPI service, PostgreSQL, and isolated ML/AI service modules within the backend at first. Keeping ML and AI behind backend interfaces makes it possible to run locally or change providers without exposing credentials to the browser. A background worker/queue is a later addition if imports, training, or campaign delivery become too long for a request; it is not introduced before a measured need.

```mermaid
flowchart LR
  U[Business user] -->|HTTPS, access token| FE[React + TypeScript SPA]
  FE -->|JSON /api/v1| API[FastAPI]
  API --> AUTH[Auth + tenant authorization]
  AUTH --> SVC[Domain services]
  SVC --> DB[(PostgreSQL)]
  SVC --> ML[ML prediction interface]
  ML --> MODEL[Versioned model artifact]
  SVC --> AI[AI provider interface]
  AI --> LLM[Optional hosted provider or local Ollama]
  SVC --> FILE[Validated CSV import/export]
```

The API is the trust boundary. The browser sends an organization context, but the backend verifies that the authenticated user is a member and has the required role. Database access is always scoped through the authorized organization. The organization identifier from a URL or request body is never sufficient authorization by itself.

## 2. Technology choices and why

| Area | Choice | Reason |
|---|---|---|
| Frontend | React, TypeScript, Vite | Component UI, typed contracts, fast local development. |
| UI | Tailwind CSS, Lucide React, Recharts | Consistent responsive styling, icons, and charts without inventing a design system from scratch. |
| Routing/data/forms | React Router, TanStack Query, Axios, React Hook Form, Zod | Clear page navigation, server-state caching, HTTP client, and validated forms. |
| Backend | Python, FastAPI, Pydantic | Python supports ML/data work; FastAPI provides typed HTTP APIs and validation. |
| Data layer | SQLAlchemy, Alembic, PostgreSQL | Relational integrity, explicit query layer, and versioned schema changes. |
| Auth | JWT access tokens plus revocable refresh sessions; maintained password hashing library | Stateless API access paired with a way to revoke long-lived sessions. Exact cookie/token details are specified before auth implementation. |
| ML | pandas, NumPy, scikit-learn; SHAP or validated alternative | Practical data preparation, baseline models, evaluation, and feature-level explanation. |
| Optional LLM | Provider interface, optional Ollama adapter | Allows controlled assistant tools and local experimentation without coupling domain logic to one vendor. |
| Verification | pytest/HTTPX, Vitest/React Testing Library | API and UI behavior checks at the appropriate layers. |
| Operations | Git, Docker Compose, GitHub Actions | Reproducible local services and repeatable CI/deployment steps. |

This section records the Phase 0 plan. The project is now implemented with pinned dependency versions; see `docs/environment.md` and the current-state guide for the actual workspace and verification status.

## 3. Proposed folder structure

```text
retainai/
  frontend/
    src/{components,pages,layouts,hooks,services,context,types,utils,routes}/
  backend/
    app/
      api/v1/       # HTTP routes and dependency wiring
      core/         # settings, security, logging, errors
      models/       # SQLAlchemy table mappings
      schemas/      # Pydantic request/response contracts
      services/     # business rules
      repositories/ # database query operations
      middleware/   # request-level concerns
      ml/           # prediction interface and inference
      ai/           # provider interface and authorized tools
    migrations/     # Alembic revisions
    tests/
  ml/
    datasets/       # ignored local data; no real customer data in Git
    notebooks/      # exploratory work, if useful
    training/       # reproducible training entry points
    evaluation/     # metrics and reports
    models/         # generated local artifacts, normally ignored
  docs/             # product, architecture, data/API, operations docs
  docker/           # service Dockerfiles/configuration
  docker-compose.yml
  .env.example
  .gitignore
  README.md
```

At the time this Phase 0 plan was written, the workspace contained only Git metadata. The current repository layout is documented in `docs/current-state-and-learning-guide.md`.

## 4. Request and data flow

1. A user signs in; the server verifies the password hash and creates a short-lived access token plus a revocable refresh session.
2. The frontend sends the access token and selected organization context with API requests.
3. FastAPI authenticates the token, loads membership, checks role, and constructs a trusted tenant context.
4. The route validates input with Pydantic and calls a domain service.
5. The service applies business rules and uses tenant-scoped repository operations to read/write PostgreSQL.
6. The response schema returns only authorized, intentionally exposed fields.
7. For prediction/assistant tasks, a service calls an isolated model/provider interface. Assistant tools accept structured parameters and use the same tenant authorization context.

## 5. Security and operational boundaries

- Store configuration in environment variables; commit only a safe `.env.example`.
- Hash passwords using a maintained algorithm. Access tokens expire; refresh sessions are rotated/revocable and logout revokes the session.
- Enforce authorization server-side on every route and query. Add tests proving cross-tenant access is denied.
- Use parameterized ORM queries; validate inputs, uploaded file size/type/columns/rows, and output encoding.
- Configure explicit CORS origins, request limits, rate limits for sensitive routes, and generic external errors with internal structured logs.
- Keep provider keys and model files off the frontend. Never pass arbitrary SQL or Python from an LLM to execution.
- Record auditable administrative actions, but exclude passwords, tokens, and unnecessary sensitive fields.
- Back up PostgreSQL and document restore steps before production deployment.

## 6. Deployment shape

Local development: frontend dev server, FastAPI server, and PostgreSQL via Docker Compose or an existing local PostgreSQL installation. Production: TLS-terminated frontend/API hosting, managed or backed-up PostgreSQL, migrations during controlled release, secret manager/environment injection, health checks, logs, and CI. A cloud provider is intentionally undecided until deployment scope is confirmed.
