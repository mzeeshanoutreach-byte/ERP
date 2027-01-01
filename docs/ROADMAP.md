# Development roadmap

## Phase 0 - Stabilize the foundation

- [x] Establish a clean repository baseline from the supplied source files.
- [x] Add dependency manifests, safe environment configuration, MySQL schema bootstrap, WSGI/container setup and CI.
- [x] Add setup guidance and a no-default-password administrator bootstrap.
- [x] Repair missing password setup template/route linkage, stale user-management pagination endpoint, audit-column mismatches and project-assignment lookup against the current project table.
- [ ] Provision MySQL 8 and run the full web app; add integration fixtures and automated role/access tests.
- [ ] Add CSRF and complete the security gates in `SECURITY_REVIEW.md`.

## Phase 1 - Canonical project and contract data

- [ ] Design one canonical `projects` table and migrate `projects_contracts` and `ops_overview_projects` data into it.
- [ ] Link clients, consultants, project managers, contracts, variations, departments, employees and assignments by stable IDs.
- [ ] Add transaction boundaries and database constraints for variation approval and revised contract value.

## Phase 2 - WBS, scheduling and progress

- [ ] Add hierarchical WBS nodes and activity/WBS relationships.
- [ ] Add calendars, dependencies, baseline schedule dates, milestones and critical-path metadata.
- [ ] Add phase weights and validate total project weights; calculate weighted actual and planned progress.
- [ ] Add planned-vs-actual curve and schedule variance reporting.

## Phase 3 - Primavera P6 data exchange

- [ ] Define supported XER/XML/CSV scope and mapping documentation.
- [ ] Build parser/import validation, preview, row-level errors and transactional commit.
- [ ] Build export mappings and fixtures that can be round-tripped through the supported format.

## Phase 4 - Procurement and stores

- [ ] Connect requisitions, RFQs, quotations, vendor evaluation, PO approvals and goods receipts.
- [ ] Track accepted/rejected quantities, stock ledger movements, reservations, issues and returns.
- [ ] Reconcile `store_inventory` and `ops_inventory_items` into one stock ledger.

## Phase 5 - Finance, billing and profitability

- [ ] Link costs and revenue to canonical projects and approved contract variations.
- [ ] Model running bills, certification, deductions, retention, taxes, interim payments, receivables and payables.
- [ ] Calculate project/company revenue, cost, gross profit, margin and cash flow from transaction-level data.

## Phase 6 - BI, reporting and release readiness

- [ ] Generate actual CSV/XLSX/PDF outputs from authorized database queries.
- [ ] Define Power BI dataset/report model and implement a real supported integration path.
- [ ] Add audit/report export tests, backup/restore drills, load/security tests, operational runbooks and deployment monitoring.
