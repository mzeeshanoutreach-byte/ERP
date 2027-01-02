# Development roadmap

## Phase 0 — Secure and prove the foundation

- [x] Establish a clean repository baseline from the supplied source files.
- [x] Add Flask dependencies, WSGI entry, Docker local stack, schema-only database snapshot and no-default-password admin bootstrap.
- [x] Add environment sample, ignore files, GitHub Actions CI, Dependabot and Vercel deployment configuration.
- [x] Add Vercel static asset mapping, database TLS requirements and liveness/readiness endpoints.
- [x] Add a checksum-aware MySQL migration runner with advisory locking and migration sequence 0002–0011; verify upgrade/replay in CI.
- [x] Disable metadata-only backup/restore actions and label history as unverified metadata.
- [x] Add server-enforced CSRF for unsafe requests and make logout POST-only.
- [x] Apply project assignment scope across operational pages and record-ID mutation endpoints on the current review branch.
- [x] Remove cached session permission/admin bypasses and add module role guards for operational routes.
- [x] Add validation for dates, progress, financial amounts and stock movement; lock inventory rows before adjustment.
- [ ] Merge the review branch after the latest CI is green and the external Vercel deployment status is reconciled.
- [ ] Provision isolated MySQL 8 staging and run schema, login, role, project-isolation, transaction and concurrency integration tests.
- [ ] Create the Vercel project, set Production/Preview variables and deploy a private Preview; verify health/readiness/static assets and end-to-end login.

## Phase 1 — Canonical project and contract domain

- [ ] Define a canonical `projects` table, stable project IDs/codes and versioned migrations.
- [ ] Reconcile `projects_contracts` and `ops_overview_projects` without dropping legacy data or audit trails.
- [ ] Link clients, consultants, project managers, users, departments, contracts and assignments using foreign keys.
- [ ] Define contract value, approved variation, retention, advance and defects-liability rules.
- [ ] Add constraints, indexes, decimal precision and concurrency tests.

## Phase 2 — WBS, schedule and progress control

- [x] Add project-scoped hierarchical WBS packages, parent/child validation and WBS-to-schedule task assignment.
- [ ] Add discipline/work-package metadata, calendars, dependencies, baselines, milestones and critical-path fields.
- [x] Add sibling WBS weights and enforce the 100% ceiling at each level.
- [x] Calculate project planned/actual weighted progress through the WBS/task hierarchy; preserve dated snapshots and earned-value curves as follow-up work.
- [ ] Add schedule variance, delay, float and planned-vs-actual curves.

## Phase 3 — Primavera P6 exchange

- [ ] Document the supported XER/XML/CSV formats and field mappings.
- [ ] Build parser validation, import preview, row-level errors and transactional commit.
- [ ] Export to supported Primavera-compatible formats.
- [ ] Test import/export round trips with sanitized real-world project fixtures.

## Phase 4 — Procurement and stores

- [x] Connect approved material requisitions to project-scoped RFQs, supplier quotation capture, side-by-side quotation listing and award selection.
- [x] Create approved purchase orders from selected quotations, record partial/short/rejected goods receipts, and post accepted quantities into the project inventory movement ledger.
- [x] Match one supplier invoice to a fully received PO and post a Pending Expense into finance; finance clearance marks the linked invoice Paid.
- [ ] Add multi-line requisitions/POs, configurable multi-level approvals, invoice variances/credit notes, partial payments, retention and supplier statement reconciliation.
- [x] Replace quantity-only stock adjustments with an append-only inventory movement ledger, and post accepted goods receipt quantities into the same ledger.
- [ ] Add warehouse/bin, lot/serial, reservations, issue/return and valuation rules.
- [ ] Reconcile `store_inventory` and `ops_inventory_items`.

## Phase 5 — Finance, billing and profitability

- [ ] Link budgets, cost codes, expenses, commitments, invoices and receipts to canonical projects.
- [ ] Implement running bills, certification, deductions, taxes, retention, advance recovery and interim payments.
- [ ] Calculate revenue, cost, gross profit, margin, receivables, payables and cash flow from posted ledger entries.
- [ ] Add approval limits, period close, reversals, reconciliation and audit tests.

## Phase 6 — BI, reporting and integrations

- [ ] Generate real authorized CSV/XLSX/PDF exports.
- [ ] Add validated import pipelines with preview, idempotency and rollback.
- [ ] Define and connect a Power BI semantic model/report integration.
- [ ] Add user/project-targeted notifications and email delivery.
- [ ] Implement persistent project document storage with type/size/content scanning.

## Phase 7 — Production operations

- [ ] Consolidate administrator and operations permission resolvers into one shared policy service; complete route-wide action and indirect-object authorization tests.
- [ ] Add shared login/reset rate limits and a tested Content Security Policy; complete a route-by-route audit of session-version guard coverage.
- [ ] Add transactional audit/outbox behavior and durable event delivery.
- [ ] Integrate managed backup/PITR monitoring and test restore drills.
- [ ] Add database integration, browser e2e, security, load and disaster-recovery suites.
- [ ] Add production monitoring, alerting, structured logs, incident response and credential rotation runbooks.


## Second-pass UI and CRUD corrections

- [x] Apply one accessible spacing/focus/responsive refinement layer across all full-page templates without changing the visual brand.
- [x] Replace the fabricated finance chart basis with dated cleared-transaction aggregates; relabel growth as profit margin and paginate the ledger.
- [x] Replace report-download counter-only behavior with a real category-specific CSV response; system-manage the counter and remove editable download totals.
- [x] Remove audit log manual-create and delete controls; keep audit history read-only and system-generated.
- [x] Remove backup/restore forms that targeted disabled provider APIs; retain read-only metadata history with explicit wording.
- [x] Describe security IP actions as monitoring workflow only, not real network enforcement.
- [x] Label system settings that are preferences only and not currently applied by runtime controls.
- [ ] Complete canonical project/procurement/store integration and the remaining WBS, P6, certified billing and BI workflows.


## Completed in this audit branch

- Transactional audit insertion across all 13 operational mutation handlers.
- An operational inventory movement ledger for opening balances, receipts, issues and physical count adjustments, including reason/reference and before/after quantity.
- Project-scoped movement history on the inventory page and MySQL acceptance coverage for initial balance, parallel issue and count-adjustment flows.

## Remaining inventory and procurement work

- Unify the legacy administration inventory table and project-scoped operations inventory through a controlled data migration.
- Extend the current single-line procurement flow to multi-line requisitions/POs, weighted bid evaluations, approval matrices, partial supplier invoicing, credit notes, invoice variance and supplier statement reconciliation.
- Add inter-store transfers, stock reservations/allocations, returns, warehouse/bin, lot/batch or serial tracking and valuation where the business requires it.


## Audit branch implementation update

The following security and usability foundations have now been implemented on `audit/vercel-deployment-readiness`: shared responsive interface styling across local/Vercel static assets; role-aware admin and operations navigation; database-backed administrator and operations module/action permission gates; custom-role schema migration; governed role maintenance; WBS hierarchy and weighted progress; and separate audited finance, procurement and invoice state transitions.

These items remain **release gates**, not completed claims: database-backed operational RBAC with project-scope enforcement, route-wide negative authorization tests, abuse/rate limiting and security-header hardening, consolidation of legacy data models, full Project 1 functional lifecycle, real backup/restore, and private Vercel Preview/production-like end-to-end verification. See `PRODUCTION_AUDIT.md` and `VERCEL_DEPLOYMENT.md` for the verification requirements.

## Latest implementation tranche — procurement, finance and migration operations

- [x] Implement project-scoped material request approval, RFQ creation and supplier quotation capture.
- [x] Award a selected supplier quotation into an approved PO and store the commercial totals/PO line.
- [x] Record multiple/partial goods receipts with accepted and rejected quantities; only accepted goods increase stock.
- [x] Post accepted goods through the inventory movement ledger and update PO/material-request fulfilment states in the same transaction.
- [x] Match supplier invoices only after full accepted PO receipt; post a Pending Expense into the existing finance ledger.
- [x] Mark the linked supplier invoice Paid only when a Finance clearance action clears the related ledger entry.
- [x] Add a checksum-aware migration ledger and serialized `python -m scripts.migrate` deployment command; first-admin bootstrap applies outstanding migrations.
- [ ] Complete managed Vercel Preview verification, migration execution against the intended hosted MySQL service, and full release-gate sign-off.
