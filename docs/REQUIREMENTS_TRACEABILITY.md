# Project 1 requirements traceability

Status meanings:
- **Present (partial):** relevant code/schema exists, but complete workflow and business correctness are not proven.
- **Foundation added:** the technical foundation exists, but an external service, integration test or operational configuration remains.
- **Missing:** no end-to-end implementation was found in the audited source.

This matrix reflects the current review branch, not necessarily `main` until its pull request is merged.

| Project 1 requirement | Observed implementation | Status / required work |
|---|---|---|
| Authentication and user administration | Flask login, profile, password change/setup, roles and user screens; Werkzeug hashing; DB revalidation on protected requests; account-level temporary lockout | Present (partial). Add shared IP/email rate limits, session revocation, email delivery and MySQL-backed auth tests. |
| CSRF and secure browser mutations | Synchronizer token in session, POST form fields, fetch header helper, POST logout | Foundation added. Verify every route/template with browser automation and keep CI assertions. |
| Role and permission system | `roles`, `permissions`, `role_permissions`, 21 seeded module/action groups; role-specific operational route policy | Present (partial). Admin routes commonly use shared `users.manage`; operations rely on role maps, not DB permission keys. Define a single permission enforcement layer and test each action. |
| Project assignment and data isolation | Assignment helper uses PM ownership, legacy ops assignments and user-project assignment rows; operational pages and record mutations now apply project checks | Foundation added on review branch. Requires two-user/two-project MySQL integration tests and a canonical project ID model. |
| Company, departments, clients, vendors | Schema tables and admin CRUD pages/routes | Present (partial). Add validation, uniqueness, normalized contact data, ownership constraints and workflow tests. |
| Project and contract model | `projects_contracts`, `ops_overview_projects`, `ops_contracts`, `ops_variation_orders` | Present (partial). Duplicate project concepts are not relationally unified. Introduce canonical project and contract identity before further domain work. |
| Revised contract value | Contract and variation amount/status fields | Present (partial). Enforce approval workflow and derive revised value from approved variations only; add currency/decimal and effective-date rules. |
| Hierarchical WBS | Textual `wbs_code` on schedule tasks | Missing as specified. Add parent/child WBS nodes, discipline, sequence, ownership, cost/resource links and roll-up rules. |
| Weighted planned/actual progress | Flat project/task percentages | Missing as specified. Add weighted work packages, validate total weights, calculate `SUM(weight × completion)`, and preserve time-series snapshots for progress curves. |
| Schedule management | Schedule tasks, dates, status, planned/actual percentages and a basic listing/API | Present (partial). Add baselines, calendars, dependencies, milestones, critical path, float, variance, resource loading and status transition rules. |
| Primavera P6 exchange | No XER/XML adapter, mapping, parser or exporter | Missing. Implement supported import/export formats with sanitized XER/XML/CSV fixtures, row-level validation, preview, transaction commit and round-trip tests. |
| Procurement and materials | Material requests, suppliers, simple inventory and store pages | Present (partial). Add RFQ, quotations, bid comparison, approvals, PO, goods receipt, invoice, payment, returns and stock ledger. |
| Inventory integrity | Simple stock quantity and adjustment actions | Foundation improved. It still needs a movement ledger, warehouse/lot/serial tracking, reservations, traceable receiving/issuing and integration tests. |
| Finance and expense tracking | Finance transactions, accounts, invoice and billing tables/pages | Present (partial). Link every transaction to canonical projects, cost codes, budgets, approval states and supporting documents. |
| Certified billing and retention | Invoice records, basic bill amount/status | Missing as specified. Model gross, deductions, tax, retention, certified, paid, outstanding, advances and interim payment states. |
| Project/company profitability | Basic dashboard metrics and finance transaction rows | Missing as a verified accounting calculation. Define recognition rules and calculate revenue/cost/profit/margin from transaction-level source data. |
| Power BI | Report metadata/dashboard pages | Missing. Define semantic model and implement a real supported dataset/report integration. |
| Excel/CSV/PDF import/export | Report metadata and download-related routes | Missing as specified. Implement authorization-aware exports/imports, validation, PDF generation and reproducible fixtures. |
| Audit and security monitoring | System-generated audit entries, read-only history, review-only security event flagging | Present (partial). Core project/finance/report/admin audit writes now share their business transaction; migrate remaining helpers and validate event coverage in MySQL. |
| Backup and restore | Historical metadata UI, create/restore APIs disabled and false modal actions removed | Not implemented. Use managed DB backups/PITR immediately; add external backup integration and restore drills before enabling controls. |
| Vercel hosting | Native Flask entrypoint config, Python pin, public static copy, environment guide, readiness/liveness, MySQL 8 CI acceptance service | Foundation added. CI can verify the MySQL-backed test suite; production still requires a Vercel project, managed MySQL, environment variables, domain/TLS, Preview isolation and a live deployment smoke test. |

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
