# Initial codebase audit (historical baseline)

> This document records the first setup-pass findings. For the latest review-branch fixes and current release blockers, use [PRODUCTION_AUDIT.md](PRODUCTION_AUDIT.md), [SECURITY_REVIEW.md](SECURITY_REVIEW.md) and [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md). and development handoff

## Review scope

This review used the supplied allocation document's **Project 1** as the product authority and inspected the nested source archive, MySQL dump schema, Flask routes, helpers, Jinja templates, setup scripts and repository packaging. Project 2 in the same allocation document is intentionally out of scope.

The imported source ZIP had its own `.git` directory pointing to a different GitHub repository. That history was discarded. The database export contained personal user records and password hashes; only its DDL was retained in `database/schema.sql`.

## Architecture found

- **Web layer:** Flask app with server-rendered Jinja templates and blueprints.
- **Entry points:** `app.py` for local execution and `wsgi.py` for Gunicorn.
- **Blueprints:** `routes/auth_routes.py`, `routes/admin_routes.py`, and `routes/operational_overview_routes.py`.
- **Database:** MySQL 8 using `mysql-connector-python`; the supplied schema contains 35 tables.
- **Shared services:** authentication/session helpers, RBAC seeding, audit logging, dashboard metrics, project-assignment helper and user-administration helpers under `utils/`.
- **UI:** administration and operations templates under `templates/`; a baseline shared stylesheet is now at `static/css/styles.css`.

## Setup and repair work in this baseline

- Replaced hard-coded/fallback database credentials with required environment configuration and made production startup require `FLASK_SECRET_KEY`.
- Added `.env.example`, `.gitignore`, `.dockerignore`, dependency manifests, WSGI/Gunicorn, Dockerfile, Docker Compose, CI and an interactive first-admin bootstrap script.
- Added reproducible setup instructions, Project 1 reference extraction, project context, database notes, traceability and staged roadmap.
- Kept the SQL snapshot schema-only (35 `CREATE TABLE` statements, no `INSERT` data).
- Corrected the user-management Jinja loop and missing/incorrect route references discovered in the supplied code.
- Aligned audit writes/reads and dashboard SQL with the actual supplied schema.
- Revalidated active accounts on each authenticated request, rotated login session data, added current-password changes and a single-use password-setup-token flow for administrator-approved reset requests.
- Fixed the operational dashboard to use assigned-project scope, actual schedule-task records and actual inventory/task KPIs instead of hard-coded demo values. The dashboard no longer defaults to a stale December 2026 period or invents monthly progress history.

## Important model findings

The current system is an early foundation, not a complete ERP. Its key entities are not yet normalized:

- `projects_contracts` and `ops_overview_projects` both represent project-like records; operational child tables mostly link by `project_code`.
- `ops_contracts` and `ops_variation_orders` are separate from the admin contract records.
- `finance_transactions`, `invoices_billing` and `accounts_management` are not consistently connected to canonical project/contract identities.
- `store_inventory` and `ops_inventory_items` are parallel stock models.
- `ops_schedule_tasks.wbs_code` is a text code, not a hierarchical WBS tree; no phase weights exist for weighted progress.
- The schema has no monthly progress snapshots, so a historical planned-vs-actual curve cannot be truthfully generated yet.

Do not add further modules against these duplicated identities. First design a canonical project/contract model and ship it with versioned migrations and a data-migration plan.

## Known release blockers

1. **Project scope is not complete across operations.** The dashboard is now scoped to the server-derived project assignment list, but contracts, scheduling, procurement, inventory, quality/safety pages and their mutation APIs still need project ownership checks on every query and record update. See `SECURITY_REVIEW.md`; operational users should not be given production access until this is resolved.
2. **CSRF protection is not implemented consistently** for browser and AJAX mutations.
3. **Admin permission mapping is broad.** Many admin routes rely on `users.manage` rather than the seeded module/action-specific permission keys.
4. **Notifications lack project/user ownership fields.** The current alert table supports role targeting, not reliable project-level visibility.
5. **Password setup link delivery is manual.** SMTP delivery and secure delivery/expiry operations need finishing; the link is currently surfaced to an administrator for trusted handoff.
6. **Full database-backed and browser integration tests are outstanding.** This environment had no Flask/MySQL Connector runtime packages or MySQL service; only static/source-level checks could be run.
7. **Backup/restore, P6 exchange, Power BI, real CSV/XLSX/PDF transfer, end-to-end procurement and certified billing/profitability remain unverified or unimplemented.**

## Suggested next implementation sequence

1. Complete project-level authorization and CSRF across every route/API; add cross-project negative tests.
2. Create canonical project/contract identities and migrate assignments, schedules, variations, inventory, finance and billing through versioned SQL migrations.
3. Implement hierarchical WBS, phase weights, baseline scheduling and weighted progress.
4. Build P6 XER/XML/CSV import/export with fixtures and explicit field mapping.
5. Connect PR → RFQ → quote comparison → PO → GRN → stores → invoice/payment.
6. Add certified billing, deductions, retention, tax, receivables/payables and tested project/company profitability.
7. Implement real Excel/CSV/PDF transfer and Power BI integration; verify backup/restore and harden release operations.

## Checks run

- `python -m compileall -q app.py db.py routes utils scripts tests` — passed.
- `pytest -q` — 12 passed.
- Jinja parse — 33 templates passed.
- YAML parse — Docker Compose and GitHub Actions workflow passed.
- Database schema scan — 35 `CREATE TABLE`, zero `INSERT INTO` statements.
- Secret/data hygiene — no `.env`, copied `.git`, virtual environment, or raw populated SQL dump included in the prepared baseline.

The checks above do not substitute for running the app against a fresh MySQL 8 database and exercising authentication, permission boundaries, database transactions, exports, backups and browser workflows.
