# Security review and release gates

## Current review branch changes

The changes below are prepared on `audit/vercel-deployment-readiness` and must pass CI and review before they are merged into `main`.

- **Project isolation:** every operational page now resolves the current user's project list from the database. Contract/variation, schedule, procurement, inventory and quality/safety pages filter all rows by that assignment set; selected project query parameters are checked against it. Create APIs validate submitted project codes. Status/progress/stock mutation APIs resolve each target record's project before mutation.
- **Module access:** operational routes now apply both the broad authenticated operations guard and a module-specific role policy. Managing Director aliases and quality/safety roles are recognized. This is role mapping, not yet full permission-key enforcement.
- **Privilege freshness and revocation:** cached permission/admin flags are not trusted. `login_required` reloads current user state and role and compares a database-backed session version on each protected request. Password, role, account and reset security changes increment the version and invalidate older sessions.
- **CSRF:** unsafe HTTP methods are protected by a session synchronizer token. Full templates expose the token and include the fetch helper; POST forms include a hidden field; AJAX mutations send `X-CSRFToken`. Logout is POST-only.
- **Password setup:** setup links are locked during redemption, account state is checked, and token consumption is conditional on unused/unexpired state with a row-count check inside the same transaction.
- **Input integrity:** project/contract/task dates are validated; progress percentages must be finite and between 0 and 100; finance/quantity fields reject non-finite or invalid values. Inventory changes use exact decimal quantities and row locks, cannot issue more stock than is available, and record movement history.
- **Error disclosure:** authentication, administrator and operations handlers log server-side details and return generic client-facing errors rather than raw database exception text.
- **Deployment defaults:** Vercel runtime markers force the production application mode. Production requires a stable `FLASK_SECRET_KEY` and verified MySQL TLS.
- **Backup safety:** metadata-only create/restore actions are disabled with HTTP 501. The page labels historical entries as unverified metadata; they are not actual snapshots.

## Remaining release blockers

<aside>
**Do not expose the application to real operational users or production records yet.** The review branch has been exercised in GitHub Actions against an ephemeral MySQL 8 service, including selected authorization, CRUD, workflow and concurrency cases. It has not been deployed to a managed Vercel Preview or production environment, tested against the intended hosted database/TLS/network configuration, or subjected to a formal penetration test. The remaining items below are production blockers.
</aside>

1. **Complete the authorization route matrix.** MySQL acceptance tests now use two non-admin users assigned to separate projects and cover selected cross-project page reads and mutation attempts. Extend that matrix to every detail/list/create/update/delete/export/workflow endpoint, including direct-record IDs, forged project codes and every role/module combination.
2. **Align module RBAC with the permission catalogue.** `utils/rbac_setup.py` seeds 21 module/action permission groups, but admin routes frequently use the shared `users.manage` permission, and operations route access uses role sets rather than those database permission keys. Define one authoritative permission service and cover view/create/edit/approve/export per route/action.
3. **Rate-limit authentication and recovery.** Existing account lockout is based on failed attempts against one account. Add shared IP/email throttling for login and reset-request APIs, abuse logging and tests for distributed attempts. Keep the same response for known/unknown reset addresses.
4. **Finish shared business-record domains.** Admin and operations currently have separate procurement request and inventory tables. The admin project record is mirrored into the operations project table transactionally, but these are still duplicate project models. Consolidate them through versioned migrations before treating cross-module counts, stock availability, procurement approvals or project financial rollups as authoritative.
5. **Fix notification ownership.** `ops_overview_alerts` has role targeting but no project or per-user recipient columns. A role's “read all” action therefore affects shared role-targeted alerts. Add explicit recipient/project relationships before treating alerts as private or project-scoped.
6. **Complete session-guard coverage.** Database-backed session-version revocation is implemented for protected Flask requests. Password changes/setup, reset approval, role changes, administrator account edits/status changes and account lockout increment the version. Review every route/API to ensure it uses the shared login wrapper; signed cookies are not a centralized session store, and external tokens or background jobs are outside this mechanism.
7. **Finish invitation and reset delivery.** Admin invitation/setup links are generated for trusted-channel delivery; reliable SMTP/provider delivery, resend cooldown, delivery audit, bounce handling and expiry workflows are not end-to-end complete.
8. **Add a Content Security Policy.** Security headers include frame/content-type/referrer/permissions controls and production HSTS. A tested CSP is still missing; inline legacy scripts/styles need nonce/hash refactoring before a strict policy can be safely enabled.
9. **Complete audit coverage across the remaining domains.** All 13 operational mutation handlers now write audit entries on the same database connection before commit. Project, core user, finance and report export events also have transactional audit paths. Review any remaining admin/domain writes for missing audit events and use a durable outbox if audit delivery later moves to an external service.
10. **Use external operational services.** Backups/PITR must be verified in the managed database service and off-site restore drills documented. User files/reports need persistent object storage; never write durable data to the Vercel function filesystem.
11. **Complete database engineering.** Add versioned migrations, canonical project identity and relational constraints; review unique keys, indexes, foreign keys, decimal precision and delete behavior. The current SQL file is only a clean-install baseline.
12. **Verify production operations.** Add DB-backed integration tests, restore drills, load/connection-limit tests, dependency/security scanning, secret scanning, structured logging/alerts, incident runbooks and monitored error budgets.
13. **Do not mistake a deployment for ERP completeness.** WBS weighting, P6 exchange, full procurement, certified billing/profitability, Power BI and actual document import/export remain partial or missing; see `REQUIREMENTS_TRACEABILITY.md`.

## Scope and verification limits

This is a source-level engineering audit with automated CI checks, not a penetration test or production acceptance test. CI now validates compilation, template parsing, static invariants and selected database behavior against an ephemeral MySQL 8 service, including transactional stock concurrency and session invalidation. It cannot prove the intended hosted database's TLS/network configuration, Vercel runtime behavior, real email delivery, backup restoration, browser rendering or end-to-end business-process acceptance. Those require a provisioned staging environment with synthetic data.


## Additional UI and CRUD caveats

- The finance KPIs and chart now derive from real records with status `Cleared`; the displayed trend is based on dated transactions, not fabricated monthly values.
- Report export produces CSV for supported categories, and formula-leading text is escaped for spreadsheet safety. It is not yet an XLSX/PDF engine or a saved report snapshot system.
- Audit history is read-only from the UI/API; automatic audit coverage is not yet complete for every domain.
- Backup and restore are intentionally unavailable without a verified provider; historical rows are metadata only.
- Security events can be flagged for monitoring; the application does not block IPs at a firewall or network layer.
- System settings are stored preferences; unsupported security/integration controls are labelled as not enforced/connected.
- MySQL CI acceptance tests cover selected business flows. The test suite does not yet provide a complete route matrix or a production traffic profile.


## Session revocation implementation

Existing installations must apply migration 0004 before deploying this version. `/readyz` now fails closed when the required `session_version` column or `ops_inventory_movements` table is absent. New logins capture the current database version. Password changes and password-token redemption, reset approval, role changes, administrator account edits/status actions and account lockout increment it. The shared login wrapper rejects cookies whose version no longer matches. A MySQL acceptance test changes a user's role and verifies that the already-issued test-client session is redirected to sign in again.

This is application-level revocation on protected routes, not a central session store. Signed cookies can remain in the browser but are unusable for routes using the shared login wrapper after the version changes. Routes must continue to use that wrapper; unprotected or incorrectly decorated routes remain a review risk.
