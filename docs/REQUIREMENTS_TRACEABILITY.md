# Project 1 requirements traceability

Status meanings: **Present (partial)** means relevant code/schema exists but the requirement is not proven end-to-end; **Missing** means no implementation was located in the reviewed source. The review was static: application startup and database integration tests were not possible because Flask/MySQL Connector were not preinstalled and package downloads were unavailable in the execution environment.

| Project 1 requirement | Observed baseline | Status / next work |
|---|---|---|
| Secure login and user administration | Login, profile, password setup, users, roles and employee screens; Werkzeug password hashing; administrator-reviewed reset requests with one-time setup links | Present (partial). Add CSRF, rate limits, SMTP delivery, session hardening tests and end-to-end auth tests. |
| Role/permission architecture | `roles`, `permissions`, `role_permissions`; `utils/rbac_setup.py`; route decorators; project scope is now applied to the operations dashboard only | Present (partial; release blocker). Remaining operations module pages and mutation APIs do not yet consistently enforce assigned-project scope; many admin routes use the shared `users.manage` gate rather than their module/action permission. See `SECURITY_REVIEW.md`. |
| Company/departments/clients/consultants/vendors | Tables and admin CRUD routes/templates | Present (partial). Validate required fields, uniqueness and relationships with tests. |
| Project/contract records and variation orders | `projects_contracts`, `ops_overview_projects`, `ops_contracts`, `ops_variation_orders`; admin and operations screens | Present (partial). There are multiple project sources and no canonical project FK model; reconcile before adding more dependent modules. |
| Revised contract value | Variation/order fields and revised amount field exist | Present (partial). Verify approval-state rules and derived-value calculations against contract-level test cases. |
| Hierarchical WBS | Schedule task rows contain `wbs_code` | Missing as specified. Add WBS nodes with parent-child relationships, ordering, discipline and project ownership. |
| Weighted phase progress formula | Project planned/actual percentages and task planned/actual percentages exist | Missing as specified. Add weighted work packages/phases and calculate `SUM(weight * completion)` with validation that weights total 100%. |
| Schedule management | Operational schedule-task list/create/progress APIs and task dates/status | Present (partial). Critical path, milestones, dependencies, baselines, date variance and progress curve are not established. |
| Primavera P6 import/export | No XER/XML/CSV adapter or P6 integration module located | Missing. Implement a documented parser/exporter and fixture-based tests; state exact formats and supported fields. |
| Procurement lifecycle | Admin procurement and operational material requests; vendor and inventory data | Present (partial). RFQ, quotation comparison, supplier selection, purchase order, goods receipt, invoice and payment state transitions need a connected workflow. |
| Material management | Store and operational inventory tables/screens, material requests | Present (partial). Reconcile the two inventory models and add issued/received/remaining quantities and cost lineage. |
| Finance and expenses | Finance transaction, account and invoice tables/routes | Present (partial). Link every transaction to a canonical project, expense class, budget and supporting document. |
| Full billing chain | Invoice number/date/amount/status and invoice CRUD | Missing as specified. Add gross/deductions/retention/tax/net, certification, payment and outstanding balances with auditable transitions. |
| Profitability | Dashboard metrics and finance transaction tables | Missing as a verified calculation. Implement project/company revenue, cost, gross profit and margin calculations with tests. |
| Power BI integration | Flask dashboard/report screens and report metadata | Missing. No Power BI dataset/API/publish/embedded-report integration was located. |
| Actual Excel/CSV/PDF import/export | Report metadata and download-tracking endpoints exist | Missing as specified. No robust data import/export or PDF generation pipeline was found. |
| Audit trail | Audit tables and helper calls exist | Present (partial). Initial helpers and dashboard queries did not match the supplied schema; the discovered mismatches were corrected in the setup pass, but event coverage and database-backed tests remain. |
| Backup/restore | Backup metadata screen and API routes; schema table | Present (partial). Verify that endpoints perform safe database backup/restore rather than only managing metadata, and test authorization/restore rollback. |
| Deployment and reproducible setup | Previously only a placeholder README; no requirements, WSGI, container or CI | Setup added: dependency manifests, `.env.example`, WSGI entry, Dockerfile, Compose, CI and bootstrap command. Runtime deployment remains unverified here. |

## Immediate development priorities

1. Complete record-level project scope across every operations page and API before operational users are trusted with production data. Add CSRF protection, generic error responses, route-level authorization tests and permission keys that match the module-specific RBAC catalog. Most admin routes currently use the shared `users.manage` gate, so the seeded per-module permissions are not yet enforced consistently.
2. Consolidate projects/contracts into a canonical project model and migrate assignments, schedules, variations, procurement, invoices and costs to it.
3. Build hierarchical WBS, baseline-aware schedules, task relationships and weighted progress calculation.
4. Implement P6 import/export against real XER/XML/CSV fixtures.
5. Implement connected procurement/goods-receipt/inventory/payment workflow.
6. Implement certified billing, receivables/payables, costs and profitability calculations.
7. Implement actual CSV/XLSX/PDF exports and Power BI integration, then add operational metrics and regression fixtures.
