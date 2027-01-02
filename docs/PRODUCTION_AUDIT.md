# Production audit — system-wide findings and delivery gates

**Repository:** `muhammadzeeshan-root/ERP`  
**Product basis:** Project 1, Integrated ERP for civil, mechanical and electrical construction/engineering contractor  
**Audit type:** source review, schema/route/template inspection and automated CI regression checks  
**Deployment target:** Vercel native Python runtime + externally hosted MySQL 8-compatible database  
**Status:** review branch; not production acceptance

## Executive assessment

The repository is a substantial semi-developed Flask/Jinja application with administration screens and operational workflows. It is not yet a complete ERP and is not cleared for real business data. The most important issues are not styling or raw speed: they are consistent authorization, canonical data relationships, workflow integrity, persistent infrastructure and verifiable accounting/planning behavior.

The current review branch closes several foundational defects: cross-project operational reads/writes, stale session privilege shortcuts, missing CSRF coverage, non-atomic password setup token redemption, invalid numeric/date inputs and unsafe stock adjustments. A Vercel deployment baseline exists. All changes must pass CI and review before merge; a live MySQL and Vercel staging deployment remains necessary.

## System map

| Layer | Current implementation | Main limitation |
|---|---|---|
| Web runtime | Flask 3, root `app.py`, WSGI export, Gunicorn for containers | Large module-oriented route files; no app factory/service layer |
| User interface | Jinja server-rendered HTML; admin and operations page families | Repeated templates and inline scripts; browser e2e coverage absent |
| Authentication | Signed Flask session cookie, Werkzeug password hashes, DB account/role revalidation and session-version revocation | No shared IP rate limits, centralized session store or end-to-end mail delivery |
| Authorization | Role checks, DB permission rows, project assignment helpers | DB permission catalogue and route role maps are not one authoritative policy |
| Database | MySQL 8 schema snapshot, 45 tables at the current audited head | Duplicate project/inventory concepts, sparse foreign keys, no migrations framework |
| Operational domain | Contracts, variations, schedules, material requests, stock and quality/safety rows | Workflow state machines, audit/ledger and engineering planning depth incomplete |
| Finance | Transaction, invoice, account tables and screens | No verified contract-to-bill-to-certified-to-paid ledger or profit calculation |
| Integrations | Vercel config and SMTP helper foundation | No P6, Power BI, object storage, backup provider or verified import/export pipeline |
| CI | GitHub Actions with MySQL 8 service, compilation, Flask/template and database-backed workflow/concurrency tests | No browser automation, SAST/DAST, dependency audit or representative performance/soak suite |

## Detailed code and schema findings

### 1. Authentication and access control

The protected-request wrapper reads the current user from MySQL, rejects inactive/deleted/locked accounts and refreshes role/identity in the signed session. The review branch removes authorization shortcuts based on cached `session.permissions` or `session.is_admin`.

The review branch also adds a synchronizer-token CSRF guard for POST/PUT/PATCH/DELETE, hidden fields for HTML POST forms, a fetch wrapper for AJAX mutations and POST-only logout. The token is generated per browser session. These controls require browser automation and negative tests on every mutation surface before acceptance.

Password setup tokens are hashed in the database. The review branch locks the token record, checks account state, conditionally marks an unused/unexpired token consumed and verifies the affected row count before changing the password. This prevents two concurrent requests from successfully redeeming the same setup link.

**Still required:** shared IP/email throttles, consistent login/recovery responses, recovery email delivery, comprehensive guard-coverage checks, CSP rollout and login/reset abuse tests.

### 2. Authorization and project isolation

The operations overview originally scoped project rows, but several other operations pages and record-ID mutation APIs did not. The review branch centralizes the project assignment check and applies it to contracts/variations, scheduling, procurement, inventory and quality/safety pages. Create APIs validate the chosen project, and update/status APIs resolve the target record's project before modifying it. Role-specific module gates are also added.

The scope uses the current data model: PM ownership by `pm_username`, legacy `ops_project_assignments` username assignments and `user_project_assignments` links to operational project IDs. This is a containment measure, not the final relational design.

**Still required:** MySQL integration tests with two users and two projects, including read/list, forged IDs, project-code substitution, status changes, creation and delete paths. All administrator data routes need a final action-by-action permission matrix. Administrator and operations routes now use database-backed module/action permissions, including deny-by-default operations write mappings; the two policy resolver implementations still need consolidation into a shared policy service and a complete route/action test matrix.

### 3. Data integrity and transaction behavior

The review branch:
- rejects non-finite/negative contract values, invalid dates and reversed contract/task date ranges;
- requires percentages to be finite and between 0 and 100 instead of silently clamping them;
- requires positive material quantities and finite non-negative estimates;
- validates stock/reorder quantities and inventory adjustment modes;
- locks the inventory row with `SELECT ... FOR UPDATE` and refuses to issue more than current stock;
- returns generic errors to browsers and writes exception details to application logs.

These controls improve the current routes but do not replace a formal inventory ledger or state machine. Existing status endpoints still allow broad transitions rather than validating a workflow graph (for example, procurement approval/PO lifecycle and variation approval authority).

### 4. Database model

The schema defines 36 tables. It has only a small number of explicit foreign-key relationships, primarily around users, roles/permissions and variation orders.

The highest-impact modeling gaps:
- `projects_contracts` and `ops_overview_projects` represent overlapping project concepts without one canonical project identity;
- `user_project_assignments.project_id` points to operational project IDs without a declared project foreign key;
- `ops_wbs_nodes` now models a project-scoped WBS hierarchy, with weighted packages linked to schedule tasks; advanced baselines, calendars, resources and earned-value snapshots remain outstanding;
- `store_inventory` and `ops_inventory_items` are separate inventory representations;
- finance, invoices, procurement and operational work are not consistently linked to a single project/cost-code/contract identity;
- `ops_overview_alerts` lacks user and project recipient keys;
- a checksum-aware migration runner applies migrations 0002–0011 under a MySQL advisory lock; there is no automated downgrade path, so releases still require verified backups and forward-fix migrations.

**Do not add major modules by extending these parallel models.** Design a canonical project/contract/party/cost-code model and migrate existing rows through versioned, testable migrations first.

### 5. Vercel and runtime readiness

The app exports a Flask WSGI object from root `app.py`; `vercel.json` configures the native Python function and templates are bundled. Static CSS/JS are mapped under `public/static/`. Vercel runtime markers force production mode; production requires a stable secret and TLS verification for the MySQL connector.

The database is external. The app makes direct MySQL connections per operation and does not use a shared serverless connection pool. Production must use a provider-supported connection proxy/pool where available, a region near the DB, an application user with appropriate grants and a separate Preview database.

The function filesystem is not durable. The backup UI/API only contained metadata behavior and create/restore operations are disabled. Use the managed database's backup/PITR product and external object storage for durable documents/reports. Run a restore drill before launch.

**Not yet done:** no Vercel project, domain, secrets, hosted database, migration/bootstrap or live deployment was provisioned in this audit.

### 6. Performance and maintainability

The current implementation is database-heavy server-rendered routes with repeated per-request connections and large route modules. No profiling data or load test exists, so claims of measured speed improvement would be false.

Next optimization work:
- introduce a connection strategy supported by the selected MySQL provider and set explicit timeouts/connection budgets;
- add indexes for common project/date/status foreign-key filters after query-plan review;
- paginate large user, audit, procurement, invoice and inventory tables server-side;
- reduce repeated `get_company_settings` and metrics reads per request without caching sensitive access decisions;
- move business logic from route handlers to testable services and use shared validation/permission utilities;
- add structured logs, correlation IDs, query timing and monitored error rates;
- replace multiple one-off audit connections with transactional audit writes/outbox;
- remove unbounded `SELECT *` reads and define response/data projections.

## Release gate checklist

| Gate | Required evidence | State |
|---|---|---|
| Source compile and automated suite | GitHub Actions on commit `5fb76992746c5d161209efc4c55ac6525a5c1d4b` | Passed: 106 tests in 13.60 seconds on MySQL 8; both CI jobs successful |
| Migration upgrade | Existing-schema simulation, opening-stock preservation, WBS/project-scope constraints, procurement/finance tables and repeat application of migrations 0003–0011 | Passed in the current CI workflow |
| CSRF | Token tests for protected mutation paths; browser negative tests reject missing tokens on all surfaces | Shared middleware/helpers and automated checks present; browser-wide negative test still pending |
| Project isolation | Two-user/two-project MySQL reads and selected cross-project mutation/ID-tampering cases | Selected MySQL acceptance cases pass; full route/action matrix still required |
| Role matrix | Per-role/per-module/action test matrix passes | Partial; database-backed module/action gates exist, but admin/operations resolvers and complete route-level negative coverage remain |
| Database install | Clean MySQL 8 schema import and live `/healthz` + `/readyz` probes | Passed on ephemeral CI MySQL 8; bootstrap/managed-host verification remains |
| Transactions | Concurrent stock issues, row locks, movement/audit transaction and selected workflow transitions | Selected MySQL acceptance cases pass; invoice/payment concurrency coverage remains
| Vercel Preview | Runtime, health/readiness, static files, session cookies and DB TLS verified | Vercel GitHub integration reported a branch Preview deployment Ready at `erp-git-audit-vercel-deployment-readiness-combo-s-dev.vercel.app`; live `/readyz`, TLS and business-flow checks were not independently verified. A later deployment status reported the Vercel daily deployment quota exceeded, so the current head may not have a fresh artifact. |
| Backup/restore | Provider PITR enabled and restore drill completed | Not integrated here |
| ERP workflows | P6/WBS/procurement/billing/profitability/Power BI/export acceptance tests pass | Incomplete |
| Branch protection | Required green CI checks and review before merge to `main` | Not enabled; `main` is currently unprotected |
| Operations | Monitoring, alerts, incident and rotation runbooks | Pending |

## Recommended delivery sequence

1. Merge only after current PR CI is green and the diff is reviewed.
2. Provision an isolated MySQL staging database and run clean-install plus DB-backed authorization/transaction tests.
3. Deploy a private Vercel Preview with independent credentials; verify all route/static/session/TLS behavior.
4. Finalize canonical project/contract migration and RBAC design.
5. Build WBS, planning/P6, procurement/store ledger, certified billing and finance ledgers as separate tested domain phases.
6. Implement Power BI and real import/export, then finish backup/object storage, monitoring, security scanning, performance and restore acceptance.

For feature status by Project 1 requirement, see [REQUIREMENTS_TRACEABILITY.md](REQUIREMENTS_TRACEABILITY.md). For known security gates, see [SECURITY_REVIEW.md](SECURITY_REVIEW.md).


## Second-pass CRUD, UX and integration hardening

The current review branch additionally:
- synchronizes the admin project register to the operational project register in one transaction and rejects project-code edits after creation;
- blocks project deletion when contracts, tasks, requests, stock, quality logs, activities, invoices or assignments still reference it;
- uses Cleared finance transactions for finance KPIs, groups the chart by year-month, and paginates the ledger;
- replaces fake report fallback percentages with a data-unavailable state and generates actual category-specific CSV downloads with formula-injection protection and a real export counter;
- makes audit history system-generated and read-only; manual audit injection and delete are disabled;
- removes fake backup/restore modal flows while keeping historical metadata visible and clearly labelled;
- relabels security event handling as review/monitoring rather than pretending to enforce firewall/IP blocks;
- labels system settings as stored preferences where no runtime integration currently consumes them;
- adds a shared accessible visual refinement layer to all 31 full-page templates;
- adds a MySQL 8 CI service and database-backed acceptance tests for admin CRUD, project synchronization and dependency-safe deletion, finance/report behavior, project isolation, operational workflow status transitions and concurrent stock issuing.

The MySQL-backed suite is an automated staging-style verification target. Its result must be checked on the latest branch commit. It is not a substitute for a live Vercel Preview, a production-like traffic test, or business-user acceptance.


## Third-pass operational integrity

The review branch adds an inventory movement ledger for opening stock, receipts, issues and stock-count adjustments. A count adjustment requires a reason; the ledger stores the quantity before and after, reference, actor and time. Inventory balance, movement, activity and audit records are now written in one transaction. The inventory page displays the latest 100 movements within the signed-in user's assigned project scope.

Operational write audit events are inserted before commit on the business connection. The previous pattern of committing a business change and attempting its audit entry on a separate connection has been removed from all 13 operational write handlers. An audit insert failure now aborts the business transaction rather than silently losing the audit record.

The ledger does not yet replace the duplicate legacy administration inventory model or implement purchase-order receiving, returns, inter-store transfers or reservations. Existing installations must take a verified backup and apply migration 0003 before deploying the new inventory workflows. The repository still requires managed Preview/Production testing, browser acceptance, observability and representative load tests.


## Third-pass security and release-readiness controls

A database-backed `users.session_version` is now checked on every route protected by the shared login wrapper. Password changes and setup-token redemption increment it; role, profile/security edits, reset approvals, account status changes and lockouts invalidate older browser sessions. The current browser is kept signed in after a self-service password change by updating its cookie version after the database commit. Login queries lock the user row while failed attempts are updated so concurrent attempts do not overwrite the same counter. Unknown-email login attempts perform a dummy password-hash check.

The `/readyz` probe now checks both MySQL connectivity and the presence of the session-version column and inventory movement table. A database that has not applied migrations 0003 and 0004 is not reported ready. The probe is a compatibility gate, not a general migration tracker.

This does not complete authentication abuse protection: a shared IP/email rate limiter, edge/WAF controls and provider-side recovery email delivery are still required. Apply migrations 0002, 0003 and 0004 in order to an existing database after a verified backup. The current code has not been deployed to a managed staging or production environment.


## CI evidence update

The current branch's GitHub Actions workflow provisions an ephemeral MySQL 8 service, imports the clean schema, compiles the application, checks templates, installs Chromium, simulates a pre-migration database upgrade, replays migrations 0003–0011, and runs database-backed CRUD, project-isolation, role/action authorization, workflow, browser and concurrency acceptance tests. The latest verified full-code run on commit `5fb76992746c5d161209efc4c55ac6525a5c1d4b` passed 106 tests in 13.60 seconds. This verifies selected behavior against ephemeral CI MySQL 8; it does not prove the intended hosted database or latest Vercel deployment is healthy.

The same workflow exercises migrations 0003–0011 against a simulated pre-migration schema, checks opening-stock preservation, WBS project-aware constraints, procurement tables and the finance permission backfill, and reruns migrations to check idempotence. Health/readiness acceptance tests call Flask endpoints against this MySQL service, not a mocked connection.


The repository's `main` branch is currently unprotected. Before merging this draft PR, enable branch protection or a ruleset requiring the successful CI checks and an independent review. The GitHub Actions green result is useful evidence, but it is not enforced as a merge gate at present.


## Follow-up audit — access control and transaction workflows

The audit branch now contains an additional implementation pass covering the following areas:

- The administrator route layer uses a database-backed, deny-by-default module/action permission resolver. Unknown actions are not implicitly granted. Sensitive system configuration, backup, security-event, account-administration, legacy stock and unscoped company-wide data operations remain System Administrator-only.
- Role maintenance supports custom-role create, edit, permission assignment and safe delete. Built-in roles cannot be deleted or changed by delegated role managers; delegated permission assignment is capped at the grantor's own permissions. Role changes preserve user assignments and invalidate existing sessions when the role identity changes.
- The canonical schema changes `users.role` from a fixed ENUM to `VARCHAR(100)`. Migration `0006_custom_role_names.sql` preserves existing values, normalizes the old `Admin` alias, and restores the legacy Accountant and Executive role identities. Apply migrations in numeric order after backing up the database.
- Finance entries are created as Draft/Pending and cleared through a separate audited approval action. Procurement requests are editable only while Pending and progress through explicit, audited approval/rejection/order transitions.
- Invoices are drafted and edited only while Draft, issued and marked Paid through separate permission-controlled transitions, and retained after issue. Overdue presentation is calculated from the due date rather than stored as a manually editable status.
- The legacy account-management mutation URLs now redirect to the governed User Directory. User role choices are read from the roles table rather than a hard-coded allow-list.
- The shared interface design system is mirrored under both `static/` and `public/static/` for local and Vercel asset delivery. The administrator and operations navigation now follows database-backed role/module grants.
- Operations module page reads and write actions now resolve against database permission keys; writes require explicit action grants and unmapped mutation routes fail closed. Project ownership checks remain a separate required check on project records.

These changes are implemented on the audit branch; they are not a declaration of production readiness. Before release, rerun and pass the full CI suite on the final branch head, deploy a private Vercel Preview with the intended MySQL service, exercise real browser workflows using production-like roles and records, and complete the remaining security and recovery checks below.

## Remaining release gates

1. Consolidate administrator and operations permission resolution into a shared action-policy service; preserve project-level authorization on every operation, record, export and indirect identifier.
2. Complete a route-by-route negative-path authorization audit, including cross-project reads, writes, exports, attachments and indirect identifiers.
3. Complete login/password-reset throttling, lockout and abuse monitoring; review CSP, cookie, session, secret rotation and dependency policies.
4. Consolidate duplicate legacy and operational project, inventory and procurement data models. The unscoped legacy company-wide registers remain deliberately restricted.
5. Complete the remaining Project 1 lifecycle: canonical project/contracts and cost codes; extend the new WBS hierarchy/weighted progress with baselines, resource/cost rollups and dated snapshots; add Primavera P6 interchange, multi-line and multi-stage procurement controls, certified billing/retention/variations, project cost/margin reporting, and validated document import/export.
6. Integrate a real backup provider and complete an independently verified restore drill. A visible backup screen is not proof that recoverability exists.
7. Complete external integration, data migration, performance/load, accessibility, browser/device and deployment verification against the actual target environment.
## Procurement-to-finance implementation update

The audit branch now implements a connected, project-scoped procurement baseline rather than treating a PO reference as a completed purchase:

- Approved material requests can issue an RFQ; RFQs record a quotation deadline and cannot be issued from an unapproved request.
- Active suppliers can submit quotations with quantity, unit price, tax, lead time, validity and evaluation notes. A quotation must cover the requested quantity and remain valid through the RFQ deadline.
- An authorized award action selects one quotation, marks the other submitted quotations not selected, creates the approved purchase order and one linked PO line, records calculated subtotal/tax/total, and advances the material request to PO Issued.
- Goods receipts support partial delivery and separate accepted/rejected quantities. Only accepted quantities fulfil the PO line and add stock. Receipt headers, receipt details, PO/request status, inventory balance, movement ledger and operational audit are committed together.
- Supplier invoice matching is permitted only after the PO is fully received and accepted. The invoice total must reconcile to the approved PO total. Matching creates a Pending Expense in the existing finance ledger and links the invoice to that transaction. It does not pay the invoice.
- Finance clearance is a separate action. It clears the finance ledger row and marks the linked supplier invoice Paid in the same transaction.
- The operations procurement interface now displays RFQs, supplier quotations, purchase orders, goods receipts and matched supplier invoices with actions gated by the actor's assigned database permissions.

Migrations 0008 and 0009 add the new tables and status values. Clean installs include the current tables in database/schema.sql; existing installs must use the numbered migration runner after a verified backup. The current model intentionally remains one material-request line per RFQ/PO/invoice. Multi-line orders, evaluation scoring/approval matrices, invoice variances/credit notes, partial invoice payments, retention/withholding, supplier statements, warehouse/bin and lot/serial valuation are still outstanding.

## Migration operations

scripts/migrate.py provides an explicit, controlled deployment command: python -m scripts.migrate. It acquires a MySQL advisory lock, seeds the RBAC catalogue, applies pending migrations in order, stores each migration checksum and applied version in schema_migrations, and rejects changes to migration files already recorded as applied. It is designed to run once per controlled schema rollout or first-admin bootstrap, not automatically inside every Vercel request. The first administrator bootstrap invokes the same migrator.

The /readyz probe now also checks the purchase-order and supplier-invoice schema. It returns unavailable rather than treating a database missing those migrations as ready. Migration 0011 adds composite project-aware foreign keys so a WBS parent, assigned WBS package or schedule predecessor cannot belong to another project, even through direct SQL.

