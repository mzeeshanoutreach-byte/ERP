# Vercel deployment guide

## Deployment model

This is a server-rendered Flask application. Root-level `app.py` exports a Flask instance named `app`, and `requirements.txt` declares Flask. Vercel's native Python runtime supports Flask WSGI applications, so deploy the app directly from `app.py`; do not add an `api/index.py` wrapper or replace Flask with FastAPI only for hosting.

The repository includes `vercel.json` (Python function configuration), `.python-version` (Python 3.12), `app.py` (Flask app with `/healthz` and `/readyz` probes), `db.py` (production MySQL configuration and verified TLS), and `public/static/` (static assets served by Vercel at `/static/`). Docker and Compose remain for local or container hosting; Vercel uses its native Python runtime, not the Dockerfile/Gunicorn command.

## Request routing, application files and static paths

Vercel's Flask framework preset recognizes the root `app.py` entrypoint and its top-level `app` object. It sends application URLs to Flask, so routes such as `/login`, `/dashboard`, `/operations/...`, `/admin/...`, `/healthz` and `/readyz` remain normal Flask routes. Do not add a `/api/index.py` wrapper, a rewrite to `/app.py`, or a catch-all rewrite: those workarounds are not needed for the framework preset and can interfere with route handling.

Static assets are served by Vercel from `public/` at the project root. This repository keeps a byte-identical local copy under `static/` for the Flask development server and local test client, while the Vercel function excludes `static/**` and Vercel serves the matching `public/static/**` files from the CDN. Existing Jinja `url_for('static', filename=...)` references therefore resolve to the same public URL, for example `/static/css/erp-refinement.css` and `/static/js/csrf.js`. Every asset referenced by a template must have a matching file under `public/static/`.

The function bundles `templates/**` because Jinja loads those files at request time. Python application modules under `routes/` and `utils/` are included through the runtime's dependency tracing. `database/`, `scripts/`, `tests/` and `docs/` are deliberately excluded from the web function: migrations and administrator bootstrap are run as controlled commands from a trusted checkout, not from a user request or Vercel build.

CI checks all of these paths: exact parity between `static/` and `public/static/`, every template's static asset references, the login/static smoke paths, the Flask entrypoint and runtime files, and the Vercel function bundle configuration.

## Required external services

### Persistent MySQL 8 database

Vercel does not run the MySQL service from `compose.yaml`. Provision a managed MySQL 8-compatible database separately. Import `database/schema.sql` into a new empty database, then create the first administrator from a trusted workstation or secure administration environment:

```bash
python -m pip install -r requirements-dev.txt
python -m scripts.migrate
python -m scripts.bootstrap_admin
```

The bootstrap script prompts for the administrator's name, email and password and does not create a shared default password. Run it with the database connection variables intended for the deployment.

Use separate database identities for schema administration/migrations and normal runtime access. For an existing database, take and verify a backup, configure the target `DB_*` variables in a trusted workstation or deployment environment, then run `python -m scripts.migrate`. The runner applies migrations 0002–0011 in order, seeds the RBAC catalogue before permission backfills, serializes migration execution with a MySQL advisory lock, and records each applied file's SHA-256 checksum in `schema_migrations`. It refuses edits to already-applied migration files; add a new numbered migration instead. The runner is intended for a controlled release/bootstrap operation, not a Vercel request or build hook. `python -m scripts.bootstrap_admin` also runs outstanding migrations before creating the first administrator. Migration 0006 converts the legacy `users.role` ENUM to `VARCHAR(100)`; migrations 0008 and 0009 add the project-scoped sourcing/receiving and supplier-invoice finance link. Migration 0011 enforces same-project WBS parent, task assignment and predecessor relationships in MySQL.

### Persistent files and backups

Do not store database backups, user uploads, generated reports or other durable data on the Vercel function filesystem. Function instances can be replaced and their local files are not shared. Use managed database backups/PITR and external object storage for durable files.

The backup screen is metadata-only. The create and restore API actions return HTTP 501 because the previous implementation only wrote metadata and did not create or restore a database snapshot. Implement and test an external backup integration before enabling those actions.

### Database connections

The app creates and closes direct MySQL connections for individual operations; it does not maintain an application-level pool. Vercel can handle concurrent requests across multiple function instances. Prefer a database provider with a serverless connection proxy/pool where available, set database quotas for expected concurrency and place the Vercel Function Region near the database. Confirm that network policy allows connections from the deployed runtime. Production connections require TLS with certificate and hostname verification.

## Create the Vercel project

1. Import `muhammadzeeshan-root/ERP` from GitHub in Vercel.
2. Set Root Directory to the repository root (`.`).
3. Let Vercel detect the Flask/Python framework. Do not set a custom Build Command or Output Directory.
4. Set `main` as the Production Branch. The repository's `vercel.json` enables automatic deployments only for `main` and the dedicated `vercel-preview` branch; ordinary feature/fix branches are intentionally skipped to conserve the team's daily deployment quota. Push the tested commit to `vercel-preview` to produce a Vercel Preview, then merge the accepted commit to `main` for Production.
5. Select a Function Region near the managed MySQL database.
6. Add the environment variables below before exposing the deployment.
7. Deploy and test `/healthz`, `/readyz` and `/login`.

**First-deployment warning:** Vercel sends the first deployment of a new project to Production. Configure and review the production database target, secrets and domains before triggering that first deployment. Later deployments from non-production branches are Preview deployments by default.

## Required environment variables

Enable Vercel System Environment Variables so the runtime receives `VERCEL` and `VERCEL_ENV`. The app forces production security mode for deployed `production` and `preview` environments; `vercel dev` with `VERCEL_ENV=development` keeps local mode. Add these in Project Settings → Environment Variables. Mark credentials and the Flask signing key as Secret. Set `APP_ENV=production` for both Production and Preview as an explicit setting. The runtime marker is a second fail-safe. Use a separate database and signing key for Preview.

| Variable | Production value / purpose |
|---|---|
| `APP_ENV` | `production` |
| `FLASK_SECRET_KEY` | Unique random secret; generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `SESSION_COOKIE_SECURE` | `true` |
| `SESSION_LIFETIME_HOURS` | `8` or approved policy |
| `DB_HOST` | Hosted MySQL hostname; required |
| `DB_PORT` | Hosted MySQL port, usually `3306` |
| `DB_NAME` | Hosted application database |
| `DB_USER` | Restricted application database username |
| `DB_PASSWORD` | Secret for the application DB user |
| `DB_CONNECT_TIMEOUT` | `10` |
| `DB_SSL_ENABLED` | `true` |
| `DB_SSL_VERIFY_CERT` | `true` |
| `DB_SSL_VERIFY_IDENTITY` | `true` |
| `DB_SSL_CA` | Optional CA bundle path only when required and included in the function bundle |
| `MAX_CONTENT_LENGTH` | `16777216` (16 MiB request limit) |

**Email-delivery limitation:** the source contains a legacy SMTP STARTTLS helper, but the current password-reset request/approval flow does not call it. The current flow queues an administrator review request; approval returns a single-use setup URL for the administrator to deliver through a trusted channel. Adding `MAIL_*` variables alone does not enable invitation or reset email. Implement and test a provider-backed delivery workflow, delivery audit, retries, bounce handling and rate limits before relying on email delivery.

Do not add `MYSQL_ROOT_PASSWORD`, `MYSQL_PASSWORD` or other Compose bootstrap variables to Vercel. They belong to the local Docker MySQL service, not the hosted runtime. Vercel applies environment variable changes to new deployments, not deployments already running; redeploy after changing a variable.

## Local development with Vercel variables

Install the Vercel CLI, link this project and pull Development variables:

```bash
vercel link
vercel env pull .env.local
vercel dev
```

The app loads `.env.local` before `.env`. Keep both files out of Git. Docker setup remains:

```bash
cp .env.example .env
docker compose up --build -d
docker compose exec web python -m scripts.bootstrap_admin
```

## Post-deployment smoke checks

- `GET /healthz` returns `200 {"status":"ok"}` without opening a database connection.
- `GET /readyz` returns `200` only when MySQL accepts a connection and the session, inventory, purchase-order and supplier-invoice schema checks pass; otherwise it returns a generic `503`.
- `GET /login` renders and the stylesheet loads from `/static/css/erp-refinement.css`.
- Test login/logout, password reset, one-time setup links and key workflows with non-production accounts and data.
- Inspect Vercel runtime logs for TLS, connection limits, template/static-file and runtime errors. Never log environment variables or credentials.



## Current Vercel integration checkpoint — 2 January 2027

The GitHub integration identifies an existing Vercel project named `erp` and reported a branch Preview deployment as Ready at `erp-git-audit-vercel-deployment-readiness-combo-s-dev.vercel.app` (reported 14:12 UTC). A later deployment attempt for a newer commit reported `api-deployments-free-per-day` / more than 100 deployments and was blocked by the account's daily deployment quota. This means the existence of a Ready Preview artifact does not prove the current branch head was deployed. Re-trigger a Preview build after the quota resets or the account limit is increased, then verify `/healthz`, `/readyz`, login, static assets, database TLS and representative workflows. Do not treat the Preview artifact as a Production release.

## Production readiness warning

A successful Vercel deployment does not make this ERP safe for business use. Open blockers remain in `SECURITY_REVIEW.md`:

1. Project-level authorization is not yet consistently enforced across every operational page/API and every legacy administrator data action. The operations guard now resolves module and action permissions from the database catalogue and denies unmapped writes by default. Administrator and operations route policies are still separate resolver modules; consolidate them into a shared policy service and finish the route-by-route negative-path review.
2. Login and password-reset request rate limiting, lockout policy consistency, and abuse monitoring still require a complete security pass. CSRF synchronizer tokens are present on server-rendered POST forms, and the shared browser fetch helper adds the token to same-origin mutation requests; this does not replace endpoint-specific authorization.
3. Administrator routes now use a database-backed, deny-by-default module/action permission resolver. Some sensitive legacy operations remain System Administrator-only, and several modules still need end-to-end authorization and negative-path acceptance tests.
4. Backup/restore is disabled pending a real external provider integration and a verified restore drill.
5. Core Project 1 workflows remain incomplete in several areas: canonical projects/contracts, weighted hierarchical WBS/progress, full P6 exchange, multi-line/multi-stage procurement controls, certified billing/retention/profitability, Power BI and complete document import/export. A private Preview deployment and disaster-recovery verification have not yet been completed.

Deploy a private Preview for technical verification first. Verify the selected MySQL instance, environment isolation, migrations, backups and restoration, access-control negative cases, and real browser workflows before a Production release. Do not put operational users or real business records on a public Production deployment until the remaining blockers have been fixed and tested.
