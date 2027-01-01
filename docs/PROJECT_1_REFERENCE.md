# Project 1 reference requirements

**Scope:** Project 1 only - the Integrated ERP, Project Management, Financial Management and Business Intelligence System for an Electrical, Mechanical and Civil Works contractor. The source allocation document describes Project 2 separately; Project 2 is outside this repository's scope.

The requirements below are distilled from the Project 1 section of the supplied *Project Allocation* document. They preserve the requirements' intent and examples without bringing the unrelated Project 2 specification into this repository.

## Core objective

Deliver a real, functional and deployable web application for the full engineering/construction project lifecycle: project award, execution, contract changes, scheduling, procurement, materials, billing, expenses, progress monitoring and profitability analysis. A mock dashboard is not sufficient. The system is expected to integrate with or provide a genuine data interface to Primavera P6 and Microsoft Power BI.

## Required functional areas

### 1. Users, roles and portals

Role-based access is required. The reference roles are System Administrator, Managing Director, Project Manager, Planning Engineer, Site Engineer, Procurement Officer, Store Officer, Finance Officer, Accounts Officer and HR/Admin. A Client/Consultant portal is optional. Permissions must match each role's work: for example, planning engineers manage schedules, activities, progress and schedule reports; finance officers view contract value, record bills/expenses and monitor project profitability; administrators control users, permissions, configuration and audit logs.

The web interface is expected to include administrative, management, project-management, finance, procurement, planning and reporting views.

### 2. Company, project and contract management

Maintain company information, departments, clients, consultants, contractors/subcontractors, projects, locations, contract numbers and dates, project managers, status, amount, type and category. Project categories include Civil, Mechanical, Electrical, Combined/MEP, Water Treatment, Infrastructure, Industrial and Building Works.

A project contract must capture the original amount, contract number/date, start/completion dates, defects-liability period, client, consultant, retention percentage, advance payment and variation orders. The revised contract value must be calculated from the original value plus approved variations. The reference example is PKR 250 million original value plus PKR 35 million variation = PKR 285 million revised value.

### 3. Work breakdown, progress and schedule management

Implement a hierarchical WBS spanning civil, mechanical and electrical work packages. The reference gives examples such as excavation/foundation/concrete/finishing; fabrication/gates/penstocks/installation; and panels/cabling/instrumentation/testing and commissioning.

For each project and phase, retain total/planned work, completed work, remaining work, planned percentage, actual percentage and weight. Overall project progress must be calculated as the sum of each phase's weight multiplied by its completion. Show planned progress, actual progress, variance, percentage complete and remaining percentage.

Schedule views should surface planned/actual start and finish, duration, completion, delayed/upcoming/critical activities and milestones, plus a planned-versus-actual progress curve.

### 4. Primavera P6 exchange

P6 is a major requirement; a screen that merely resembles Primavera is not an integration. The suggested exchange path is P6 export to XER/XML/CSV, ERP import into a project-schedule database, and export of ERP schedule data back to a Primavera-compatible format. At minimum, investigate exchange for activity ID/name, WBS, planned and actual dates, duration, percent complete, relationships and (where feasible) baseline data. Documentation must state exactly which formats and fields are supported.

### 5. Procurement and material management

The expected procurement workflow is material requirement/requisition, purchase request, RFQ, supplier quotation, supplier selection, purchase order, goods receipt, store entry, invoice and payment. Material records should include specification, unit, required/purchased/received/issued/remaining quantities, rate, total cost and supplier.

### 6. Finance, billing and profitability

Per-project financial information includes contract amount, variation orders, running bills, interim payments, advance, retention, receivables, and expense classes for materials, labour, machinery, transport, subcontractors, site, administration and other costs.

Calculate total revenue, total cost, gross/estimated profit and profit margin. The reference example calculates PKR 270 million revenue (PKR 250 million contract plus PKR 20 million variation), PKR 185 million cost and PKR 85 million estimated profit, a 31.48% margin. Provide both project-level and company-level profitability dashboards.

Billing should track bill number/date, gross amount, deductions, retention, tax, net payable, certified amount, paid amount and outstanding amount, with a contract-to-billed-to-certified-to-paid-to-outstanding view.

### 7. Business intelligence and reporting

The reference expects Microsoft Power BI-backed or genuinely integrated dashboards for executives (project count, contract value, billing, expenditure, profit, average completion and delayed projects), projects (planned/actual progress, budget/cost, procurement, billing, outstanding and profitability), finance (revenue, cost, profit, cash flow, receivables/payables) and procurement (purchases, supplier spending, pending purchases and material consumption).

### 8. Import, export and common engineering requirements

Provide real data transfer for Excel/CSV import and Excel/CSV/PDF export. Project 1 additionally requires Primavera-compatible schedule exchange. Export buttons without actual file generation/data transfer do not satisfy the requirement.

The common requirements also call for a relational database with an ER diagram, schema, keys, constraints, relationships, sample data and backup/restore procedure; secure authentication, password hashing, RBAC, session management, input/file-upload validation, audit logging and basic web-vulnerability controls; and reports generated from actual database data.

## Interpretation for development

The supplied document sets the target, not proof that a feature is implemented. The current code is an early Flask/MySQL foundation. Feature presence in a page or table must not be described as complete until its end-to-end workflow is implemented and tested with real records. See [Requirements traceability](REQUIREMENTS_TRACEABILITY.md) for the observed status and [Development roadmap](ROADMAP.md) for the recommended sequence.
