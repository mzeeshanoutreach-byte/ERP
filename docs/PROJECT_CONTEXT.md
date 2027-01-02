# Integrated ERP - engineering context

## Product boundary

This repository is for Project 1 in the supplied allocation document: an integrated ERP for an engineering/construction contractor that undertakes civil, mechanical and electrical works. It is not the Final Year Project (FYP) management system described as Project 2 in the same allocation document.

## Current architecture (as supplied and reviewed)

- **Runtime/framework:** Python + Flask, server-rendered Jinja templates and Flask blueprints.
- **Database:** MySQL 8.x using `mysql-connector-python`; schema uses InnoDB, `utf8mb4`, MySQL 8 collations and a CHECK constraint.
- **Application entry:** `app.py`; `wsgi.py` is the WSGI entry point for Gunicorn.
- **Authentication:** `routes/auth_routes.py` handles login, profile, dashboard, password setup and user-role/status actions. Passwords are checked/created with Werkzeug password hashing.
- **Administration:** `routes/admin_routes.py` owns user administration, roles/permissions, employee/department, client/consultant, supplier, projects/contracts, finance, invoices, accounts, procurement, store, report metadata, audit/security, backup-log and settings screens.
- **Operations:** `routes/operational_overview_routes.py` serves `/operations/*` dashboards and APIs for contracts/variations, schedule tasks/progress, material requests, inventory and quality/safety logs.
- **Shared helpers:** `utils/auth_helpers.py`, `utils/rbac_setup.py`, `utils/ops_access_guard.py`, `utils/audit_helpers.py`, `utils/dashboard_metrics.py` and `utils/user_admin_helpers.py`.
- **Templates:** `templates/admin/`, `templates/operations/`, `templates/partials/` plus login/dashboard/profile templates. Shared CSS references were present in templates but the stylesheet was absent; a baseline stylesheet is now present at `static/css/styles.css`.
- **Database bootstrap:** `database/schema.sql` is a schema-only snapshot of 35 tables. It intentionally omits every row from the supplied dump.

## Current route surfaces

- `/login`, `/logout`, `/profile`, `/dashboard`, `/admin/users/*`, `/change-password`, `/set-password/<token>`
- `/admin/user-management`, `/admin/employees`, `/admin/roles`, `/admin/departments`, `/admin/clients-consultants`, `/admin/contractors-suppliers`, `/admin/projects-contracts`, `/admin/finance-management`, `/admin/invoices-billing`, `/admin/accounts-management`, `/admin/procurement`, `/admin/store-management`, `/admin/reports-analytics`, `/admin/audit-logs`, `/admin/security-access`, `/admin/backup-restore`, `/admin/system-settings`
- `/operations/dashboard`, `/operations/work-dashboard`, `/operations/contracts`, `/operations/scheduling`, `/operations/procurement`, `/operations/inventory`, `/operations/quality-safety` and their `/operations/api/*` mutation endpoints.

This is the observed code surface, not a claim that each workflow has passed runtime verification. The login-page password-reset request and administrator approval routes were repaired during setup; approval generates a one-time password setup URL for the administrator to deliver through a trusted channel. Email delivery remains unimplemented. Dependencies and a MySQL service were unavailable in this review environment, so the application could not be launched against a live database here.

## Data model at a glance

The 35 schema tables fall into these groups:

- Identity/RBAC: `users`, `roles`, `permissions`, `role_permissions`, `password_setup_tokens`, `password_reset_requests`, `user_project_assignments`.
- Company and master data: `company_settings`, `departments`, `employees`, `clients_consultants`, `contractors_suppliers`.
- Admin-facing projects and finance: `projects_contracts`, `finance_transactions`, `invoices_billing`, `accounts_management`, `procurement_requests`, `store_inventory`, `reports_analytics`, `system_settings`.
- Operations: `ops_overview_projects`, `ops_overview_activities`, `ops_overview_alerts`, `ops_overview_requests`, `ops_project_assignments`, `ops_contracts`, `ops_variation_orders`, `ops_schedule_tasks`, `ops_material_requests`, `ops_inventory_items`, `ops_quality_safety_logs`, `ops_audit_logs`.
- Oversight: `audit_logs`, `security_monitoring_events`, `backup_restore_logs`.

### Data model caveats

There is no normalized `projects` table in the supplied schema. Project-like records are split between `projects_contracts` and `ops_overview_projects`, while operational contracts and schedules use project codes. The user-management assignment logic has been made to read project choices from `ops_overview_projects` where available, but the broader project/contract/finance model still needs a single canonical project identity and explicit foreign-key relationships.

`ops_schedule_tasks.wbs_code` stores a WBS code but there is no parent/child WBS table or phase-weight table. Do not mistake this for the full hierarchical, weighted WBS described by the specification.

## Development conventions

1. Treat `docs/PROJECT_1_REFERENCE.md` as the product target and `docs/REQUIREMENTS_TRACEABILITY.md` as the reviewed implementation baseline.
2. Do not check in `.env`, credentials, password hashes, private user data, virtual environments, `.git` folders from copied archives or bytecode.
3. Make schema changes through versioned SQL migrations after the initial `database/schema.sql` baseline. Keep migrations additive and review data-retention/rollback implications.
4. Add authorization at the server route/service boundary; a hidden UI control is not access control.
5. Write audit records using the actual `audit_logs` column contract: `actor_user_id`, `action`, `module_name`, `target_record`, `details`, `ip_address`.
6. Exercise database-backed workflows with a disposable MySQL 8 test database. Static tests are not a substitute for integration tests.
7. Document any external integration honestly, including tested formats, fields, authentication, refresh behavior and limitations.

## Imported archive provenance

The uploaded nested source ZIP contained a separate `.git` repository whose remote pointed at `neondiary331-beep/erp-system`, not this target repository. That copied Git metadata was intentionally discarded. Only the source files needed for this project are being placed into `mzeeshanoutreach-byte/ERP`.


## Deployment target: Vercel

The repository exports the Flask application as `app` from root-level `app.py`. Vercel's Python runtime can run this WSGI app directly; `wsgi.py` remains the Gunicorn entry point for Docker/container hosting. Vercel configuration is held in root-level `vercel.json`. Browser assets are copied to `public/static/` so Vercel can serve them under `/static/` while Flask templates continue using `url_for('static', ...)`.

A Vercel deployment requires an external persistent MySQL 8-compatible database, shared `FLASK_SECRET_KEY`, HTTPS cookies and verified database TLS. Use separate database credentials and records for Preview and Production. Function-local files are not durable storage. The application currently uses direct per-operation MySQL connections, so production scale should use a provider-supported connection proxy/pool and sensible DB connection limits. See [VERCEL_DEPLOYMENT.md](VERCEL_DEPLOYMENT.md).

The current backup create/restore endpoints are deliberately disabled (HTTP 501); the former UI actions only wrote backup metadata and did not create or restore a database snapshot. Use managed database backups until a real external backup integration is delivered.


## Latest end-to-end audit notes

The current review branch adds server-enforced project filtering to every operational page and project ownership checks before update/status mutations. It also adds module-specific role gates, synchronizer-token CSRF protection, single-use locked password-setup redemption, finite numeric/date validation and inventory row locking. These are source changes on the review branch; they are not part of `main` until the open pull request is merged.

The authorization model still needs a single permission service. The role maps in `utils/ops_access_guard.py` and the DB permission rows seeded by `utils/rbac_setup.py` are separate mechanisms. Many administrator actions continue to use the shared `users.manage` permission rather than the corresponding module/action key.

The schema still contains overlapping project and inventory models and has only sparse foreign-key coverage. No migration framework or canonical project table currently exists. Do not add WBS, finance or procurement features by extending the duplicate models; first design and migrate the canonical project/contract identity.

For system-wide gaps, test evidence, risk priorities and the next delivery phases, see [PRODUCTION_AUDIT.md](PRODUCTION_AUDIT.md), [SECURITY_REVIEW.md](SECURITY_REVIEW.md), [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md) and [ROADMAP.md](ROADMAP.md).
