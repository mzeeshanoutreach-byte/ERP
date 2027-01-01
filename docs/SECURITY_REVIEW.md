# Security review and deployment gates

## Setup-pass changes

- Removed the committed-code fallback database password. `DB_PASSWORD` must be supplied from the runtime environment.
- Removed the fixed Flask secret. Development generates a temporary key with a warning; `APP_ENV=production` now refuses to start without `FLASK_SECRET_KEY`.
- Disabled Flask debug mode by default and made it opt-in with `FLASK_DEBUG=true` for local development.
- Enabled HTTP-only and SameSite=Lax session cookies; secure-cookie behavior is configurable and defaults on in production.
- Added a 16 MiB default request-body limit.
- Added a one-time setup page for password invitations and a current-password-verified password-change route.
- Rotated session data on successful login and aligned the operational username lookup with the email identity stored by login.
- Corrected audit inserts and reads to match the supplied `audit_logs` table schema.
- Replaced the non-existent login-page password-reset API with a pending-request flow; administrator approval now issues a hashed, single-use setup token with a 24-hour expiry. The link is displayed to the administrator for delivery through a trusted channel; outbound invitation email is not yet implemented.
- Fixed temporary login lockout so the account is not deactivated permanently by a failed-login threshold; after the 30-minute lock period the user can retry, and a successful login clears the lock state.
- Standardized newly created and reset passwords on a 12-character minimum.
- Aligned dashboard metrics and activity queries to the real schema table/column names to avoid a guaranteed failure on the supplied reset-request table.
- Excluded `.env`, copied `.git`, virtual environments, bytecode and generated/runtime files from repository setup.
- Excluded all row data from the supplied SQL dump because it contained personal data and password hashes.
- Restricted the operational dashboard's project list, activities, KPIs, task list and selectable project IDs to the server-derived assignment set; direct selection of an unassigned project returns HTTP 403.
- Replaced hard-coded dashboard task examples with real schedule-task rows, removed fabricated monthly progress series (there is no monthly snapshot table), and corrected low-stock/delayed/pending-task KPIs to query their corresponding tables.
- Changed the operations dashboard default period from a stale fixed December 2026 range to the available historical range through the current date.

## Must be completed before public/production use

<aside>
**Release blocker — project-level authorization is incomplete.** Only `/operations/dashboard` now applies `get_allowed_projects()` and rejects an unassigned selected project. The other operations pages (`/operations/contracts`, `/scheduling`, `/procurement`, `/inventory`, `/quality-safety`) and their record mutation APIs are still protected mainly by the role-only `ops_access_required` decorator. They do not consistently scope every SELECT/UPDATE/INSERT to the user's assigned project set or verify that a referenced record belongs to that set. A non-admin operations account may therefore be able to enumerate another project's records or attempt updates by changing project codes/record IDs. Do not expose these routes to untrusted operational users until this is remediated and tested.
</aside>

1. **Complete project-level authorization** on every operations page/API and every admin read/write action. Derive allowed project IDs/codes from the authenticated user on the server; reject unknown/unassigned IDs; include the scope in SQL predicates and record ownership checks. Add tests for horizontal privilege escalation by changing query parameters, project codes and primary keys.
2. Add CSRF protection to all POST/PUT/PATCH/DELETE browser and AJAX requests. Authentication alone does not stop cross-site request forgery.
3. Enforce the seeded module/action RBAC permission keys consistently. Many admin routes still use the broad shared `users.manage` gate, and operations routes do not consistently use the available `module_required()` rules.
4. The current `ops_overview_alerts` schema has no project or per-user recipient key. Alerts are consequently shared/role-targeted rather than project scoped; the “read all” endpoint can affect a shared alert set. Normalize notification ownership before relying on project-level alert visibility.
5. Review user-management, backup/restore, security-event and report APIs for destructive actions, path handling, output leakage and role enforcement.
6. Replace remaining broad exception handling and API responses that expose database exception text with structured server-side logging and generic client-facing errors.
7. Add rate limits and abuse monitoring to login and password-reset requests. Test lockout expiry, token expiry, token single-use and delivery failures; implement SMTP delivery and avoid exposing raw setup links in broad admin flash messages before production.
8. Add upload size/type/content checks before implementing project document uploads.
9. Set `SESSION_COOKIE_SECURE=true` behind HTTPS, terminate TLS correctly, use a dedicated low-privilege database account and rotate credentials.
10. Use the managed database provider's backup/PITR facility until a real encrypted object-storage backup integration is built. The previous backup UI created metadata only; create/restore actions are now disabled with HTTP 501 so they cannot report a metadata row as a successful database backup or restore.
11. Add dependency scanning, secret scanning, security regression tests and a documented incident/credential-rotation process.

## Verification limitation

This is a source-level review, not a penetration test. The execution environment had no Flask or MySQL Connector packages and outbound package installation was unavailable. Python syntax, Jinja syntax and static regression tests pass, but login, permissions, database transactions, backups, database collation/driver behavior and production headers require a provisioned MySQL 8 environment and full integration tests. The project-scope defect above is known and intentionally remains visible as a blocking item rather than being represented as fully resolved.


## Vercel deployment assessment

The Flask WSGI application is compatible with Vercel's native Python runtime, and the repository now includes a Vercel function configuration, production database TLS checks, liveness/readiness endpoints and public static asset mapping. This establishes deployment wiring only; it does **not** close the security release blockers above.

Vercel function files are not persistent storage. The application must use a hosted MySQL database for operational state and an external object-storage/managed-database backup service for files and backups. Do not enable local-disk backup/restore or rely on files written by a function. The backup create/restore endpoints return HTTP 501 until an actual backup provider integration is implemented and tested.

Before allowing real business users onto a public deployment, complete project-level authorization across all operations/admin routes, implement CSRF protection and authentication rate limits, and run database-backed authorization, transaction and workflow tests. Use isolated Preview credentials and data. The current app has no verified P6, Power BI, end-to-end billing/procurement or full engineering WBS workflows.
