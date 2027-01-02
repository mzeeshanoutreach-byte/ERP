# Project 1 requirements traceability

Status meanings:
- **Present (partial):** relevant code/schema exists, but complete workflow and business correctness are not proven.
- **Foundation added:** the technical foundation exists, but an external service, integration test or operational configuration remains.
- **Missing:** no end-to-end implementation was found in the audited source.

This matrix reflects the current audited review branch; merge status is tracked in the GitHub pull request.

| Project 1 requirement | Observed implementation | Status / required work |
|---|---|---|
| Authentication and user administration | Flask login, profile, password change/setup, roles and user screens; Werkzeug hashing; DB revalidation and session-version revocation on protected requests; account-level temporary lockout | Present (partial). Session revocation and selected MySQL auth tests are implemented; add shared IP/email rate limits, provider-backed recovery delivery and complete abuse/lockout tests. |
| CSRF and secure browser mutations | Synchronizer token in session, POST form fields, fetch header helper, POST logout | Foundation added. Verify every route/template with browser automation and keep CI assertions. |
| Role and permission system | `roles`, `permissions`, `role_permissions`, database-backed admin and operations module/action gates, custom-role support, Contracts Manager and QA/QC & HSE roles | Present (partial). Operations writes use explicit action grants and unmapped writes fail closed; admin/operations resolver modules are not yet one shared policy service and a complete route/action negative test matrix remains. |
| Project assignment and data isolation | Assignment helper uses PM ownership, legacy ops assignments and user-project assignment rows; operational pages and record mutations now apply project checks | Foundation added. Selected two-user/two-project MySQL tests cover page and record scoping; expand negative coverage to every route/export/attachment and replace legacy project-code/username mappings with canonical project IDs. |
| Company, departments, clients, vendors | Schema tables and admin CRUD pages/routes | Present (partial). Add validation, uniqueness, normalized contact data, ownership constraints and workflow tests. |
| Project and contract model | `projects_contracts`, `ops_overview_projects`, `ops_contracts`, `ops_variation_orders` | Present (partial). Duplicate project concepts are not relationally unified. Introduce canonical project and contract identity before further domain work. |
| Revised contract value | Contract and variation amount/status fields | Present (partial). Enforce approval workflow and derive revised value from approved variations only; add currency/decimal and effective-date rules. |
| Hierarchical WBS | `ops_wbs_nodes` provides project-scoped parent/child WBS packages; schedule tasks link to WBS nodes and migration 0011 enforces same-project parent/task/predecessor relationships | Present (partial). Hierarchy creation/edit/delete, numeric codes, sibling weight validation and same-project foreign keys exist; add discipline, resource/cost links, WBS roll-up controls and broader lifecycle tests. |
| Weighted planned/actual progress | Weighted planned/actual progress is calculated through project → WBS package → schedule task weights; unmapped legacy tasks retain the legacy project figures until fully assigned | Present (partial). Weighted calculations and sibling-weight limits exist; validate legacy migration edge cases and add dated snapshots, earned-value metrics and progress-curve acceptance. |
| Schedule management | Schedule tasks, dates, status, planned/actual percentages and a basic listing/API | Present (partial). WBS-linked schedule, planned/actual percentages and derived statuses exist; add baselines, calendars, dependency/critical-path/float calculations, variance and resource loading. |
| Primavera P6 exchange | No XER/XML adapter, mapping, parser or exporter | Missing. Implement supported import/export formats with sanitized XER/XML/CSV fixtures, row-level validation, preview, transaction commit and round-trip tests. |
| Procurement and materials | Project-scoped material request → RFQ → supplier quotation → approved PO → partial/accepted goods receipt → inventory ledger → supplier invoice match → pending finance expense → finance clearance | Present (partial). A single-line RFQ/quotation/PO/GRN and supplier-invoice match lifecycle exists; add multi-line orders, configurable approval matrices, invoice variance/credit notes, partial payments, returns, transfers and warehouse/lot/valuation controls. |
| Inventory integrity | Opening-balance, receipt, issue and stock-count inventory movement ledger with before/after quantities, reason, actor and transactional audit | Present (partial). Movement ledger and accepted goods-receipt posting are tested; reconcile legacy store inventory, add warehouse/bin, lot/serial, reservations, returns/transfers and valuation. |
| Finance and expense tracking | Finance transactions, accounts, invoice and billing tables/pages | Present (partial). Finance approval/clearance and supplier-invoice-to-pending-expense matching exist; add canonical project/cost-code/budget linking and the complete certified billing, retention, payment allocation and accounting ledger. |
| Certified billing and retention | Invoice records, basic bill amount/status | Missing as specified. Model gross, deductions, tax, retention, certified, paid, outstanding, advances and interim payment states. |
| Project/company profitability | Basic dashboard metrics and finance transaction rows | Missing as a verified accounting calculation. Define recognition rules and calculate revenue/cost/profit/margin from transaction-level source data. |
| Power BI | Report metadata/dashboard pages | Missing. Define semantic model and implement a real supported dataset/report integration. |
| Excel/CSV/PDF import/export | Report metadata and download-related routes | Missing as specified. Implement authorization-aware exports/imports, validation, PDF generation and reproducible fixtures. |
| Audit and security monitoring | System-generated audit entries, read-only history, review-only security event flagging | Present (partial). Core project/finance/report/admin audit writes now share their business transaction; migrate remaining helpers and validate event coverage in MySQL. |
| Backup and restore | Historical metadata UI, create/restore APIs disabled and false modal actions removed | Not implemented. Use managed DB backups/PITR immediately; add external backup integration and restore drills before enabling controls. |
| Vercel hosting | Native Flask entrypoint config, Python pin, public static copy, environment guide, readiness/liveness, MySQL 8 CI acceptance service | Foundation added. Vercel project `erp` has a branch Preview deployment reported Ready by the GitHub integration; the latest head's subsequent deploy status hit a daily deployment quota. Hosted MySQL environment variables, `/readyz`, TLS, domain routing and end-to-end browser smoke tests remain unverified. |

## Prioritized development order

1. **Security and deployment proof:** merge reviewed security baseline, provision isolated MySQL staging and Vercel Preview, run integration/security tests, verify TLS, session behavior, CSRF and project-scope denials.
2. **Canonical project/contract data:** create migrations and stable foreign-key identities, then reconcile legacy project records without losing audit history.
3. **Engineering planning:** hierarchical WBS, weighted progress, baselines, dependencies, calendars, milestones, P6 exchange.
4. **Supply chain and stores:** requisitions → RFQ → quotations → PO → goods receipt → inventory ledger → invoice/payment.
5. **Financial control:** cost codes/budgets, running bills, certification, deductions, retention, payment allocation, cash flow and profitability.
6. **BI and release features:** Power BI, CSV/XLSX/PDF, documents, notifications, external backup/restore, observability and load testing.


## Second-pass functional verification targets

The new MySQL acceptance file covers create/update/read/delete for client/supplier/invoice/procurement/store records; project create/update synchronization to the operational register and deletion dependency protection; finance validation and cleared-only KPIs; category-specific CSV export and export counts; two-project isolation for page reads and record mutations; material request, quality/safety and variation-order transitions; concurrent stock issue serialization; and read-only audit/disabled backup flows.

A green CI result on the exact latest commit is the evidence gate. The concurrency test is a bounded 12-worker transaction test, not a 500/1,000-user production load test.
