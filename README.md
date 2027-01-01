# Integrated ERP for Engineering & Construction

A Flask + MySQL foundation for Project 1: an ERP for a contractor executing civil, mechanical and electrical works. The current repository contains the supplied semi-developed web application plus a clean setup baseline. It is **not yet a complete ERP**; see the traceability matrix for implemented, partial and missing requirements.

## Project context

- [Project 1 reference requirements](docs/PROJECT_1_REFERENCE.md)
- [Architecture and data-model context](docs/PROJECT_CONTEXT.md)
- [Requirements traceability / current status](docs/REQUIREMENTS_TRACEABILITY.md)
- [Database schema and setup](docs/DATABASE.md)
- [Security review and deployment gates](docs/SECURITY_REVIEW.md)
- [Development roadmap](docs/ROADMAP.md)
- [Production audit and release gates](docs/PRODUCTION_AUDIT.md)
- [Vercel deployment guide](docs/VERCEL_DEPLOYMENT.md)

## Stack

- Python 3.12+ (source syntax is compatible with the supported standard library features)
- Flask 3.x and Jinja templates
- MySQL 8.0+
- `mysql-connector-python`, `python-dotenv`, Gunicorn

## Fastest local setup with Docker Compose

1. Copy the sample environment file and generate a new application secret:

   ```bash
   cp .env.example .env
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

2. Put the generated value into `FLASK_SECRET_KEY` in `.env`. Replace all sample database passwords with strong, unique values. Keep `.env` private; it is ignored by Git.

3. Build and start the MySQL and web services:

   ```bash
   docker compose up --build -d
   ```

   The MySQL container imports `database/schema.sql` automatically when its data volume is first created. It does not re-import the schema into an existing volume. For an existing database, take and verify a backup, then apply numbered migrations in order as documented in [Database setup](docs/DATABASE.md); this branch requires migrations 0002, 0003 and 0004 before it can report ready.

4. Seed RBAC and create the first System Administrator interactively:

   ```bash
   docker compose exec web python -m scripts.bootstrap_admin
   ```

   The script creates no shared/default password. Enter a unique administrator password of at least 12 characters when prompted.

5. Open [http://localhost:8000](http://localhost:8000).

To stop the stack, run `docker compose down`. To also delete the local database volume, use `docker compose down -v` only when you intentionally want to destroy that database.

## Local Python setup (without Docker)

1. Install MySQL 8, create an empty `integrated_erp` database and import the schema as described in [Database setup](docs/DATABASE.md).
2. Create and activate a virtual environment, then install dependencies:

   ```bash
   python -m venv .venv
   # Windows PowerShell: .venv\\Scripts\\Activate.ps1
   # macOS/Linux: source .venv/bin/activate
   pip install -r requirements-dev.txt
   ```

3. Copy `.env.example` to `.env`, set `FLASK_SECRET_KEY` and the `DB_*` connection values, and keep `SESSION_COOKIE_SECURE=false` only for local HTTP development.
4. Initialize roles and the first administrator:

   ```bash
   python -m scripts.bootstrap_admin
   ```

5. Run the app:

   ```bash
   python app.py
   ```

   For local interactive debugging only, set `FLASK_DEBUG=true` in `.env`.

## Tests and checks

```bash
python -m compileall -q app.py db.py routes utils scripts tests
pytest -q
```

GitHub Actions runs compilation and the full automated suite against an ephemeral MySQL 8 service, including selected database-backed CRUD/workflow/concurrency tests and a simulated upgrade-path migration check. The latest verified complete-code run passed 87 tests in 6.11 seconds. Do not use production data for development or test fixtures. CI does not replace managed Preview, browser, security or representative load testing.

## Deployment

**Target hosting: Vercel.** The root-level `app.py` exports the Flask WSGI application, which Vercel's native Python runtime supports. The deployment config is in `vercel.json`. A hosted persistent MySQL 8-compatible database is required; Vercel's function filesystem is not durable storage.

Follow [Vercel deployment and environment setup](docs/VERCEL_DEPLOYMENT.md) before connecting the Git repository or creating the first deployment. Configure Production and Preview variables separately, and never point Preview deployments at production data.

Static assets are copied to `public/static/` and served at `/static/`; Flask templates continue using `url_for('static', ...)`. Docker Compose remains available for local development and compatible container hosts. Never enable Flask debug mode in production.

## Important status warning

**Do not deploy real operational data yet.** The review branch adds project-level filters and record ownership checks across operational pages/mutations, CSRF protection, module role gates, safer transaction/input handling, transactional operational audit writes, inventory movement history and database-backed session revocation. A MySQL 8 CI acceptance suite covers selected CRUD/workflow/concurrency paths. The latest CI result must be green and a separate managed-MySQL/Vercel Preview verification is still required. Centralized permissions, shared rate limiting and several core ERP workflows remain incomplete. See [Security review](docs/SECURITY_REVIEW.md) and [Production audit](docs/PRODUCTION_AUDIT.md).

The initial code already contains administration and operational screens, but the core differentiators in the reference - hierarchical weighted WBS/progress, Primavera P6 exchange, Power BI integration, end-to-end procurement, certified billing/profitability and real Excel/CSV/PDF data transfer - still need implementation. The [traceability matrix](docs/REQUIREMENTS_TRACEABILITY.md) is the handoff point for development.
