# Database setup and schema notes

## Supported database

The supplied dump identifies MySQL 8.0.46. The schema uses InnoDB, `utf8mb4`, MySQL 8 collations (including `utf8mb4_0900_ai_ci`) and a CHECK constraint. Use MySQL 8.0 or newer; MariaDB or older MySQL versions have not been verified.

## Schema snapshot

`database/schema.sql` defines 44 tables and contains **no INSERT statements or application records**. This is deliberate: the uploaded database dump included user names, email addresses, phone numbers and password hashes. Those records are not safe to publish as part of a public repository. Create the first System Administrator locally with `python -m scripts.bootstrap_admin` after importing the schema.

The schema file is a baseline for a fresh, empty database. It deliberately does not issue `CREATE DATABASE` or `USE`; the caller/import tool must select the target database first. This allows hosted providers to import into the configured database without requiring database-creation privileges. The local example selects `integrated_erp` on the mysql command line, and Docker selects `MYSQL_DATABASE` for init scripts. It is not a migration for an existing installation. Back up an existing database before applying future schema changes.

## Incremental migrations

The clean-install snapshot includes the current operational status fields, inventory movement ledger, RFQ/quotation/purchase-order/goods-receipt tables, supplier invoice finance link and migration ledger. Existing installations must apply numbered migrations in order. **Do not re-import the clean-install schema into an existing database.** Take and verify a backup first, then run the repository migrator from a trusted deployment environment with the target DB variables configured:

```bash
python -m scripts.migrate
```

The migrator acquires a MySQL advisory lock, seeds the RBAC catalogue, applies migrations `0002`–`0011` in numeric order, records each version and SHA-256 checksum in `schema_migrations`, and refuses to run if an already-applied migration file has been edited. All repository migrations are designed to be safely retried. Do not edit an applied migration; create a new numbered migration instead. The first-administrator bootstrap also runs outstanding migrations before creating the account:

```bash
python -m scripts.bootstrap_admin
```

Migration 0003 backfills non-zero inventory balances as opening ledger movements. Migration 0004 adds database-backed session revocation. Migration 0008 adds the supplier-sourcing, PO and goods-receipt lifecycle. Migration 0009 links supplier invoices to Pending Expense entries in the finance ledger; the linked invoice becomes Paid only when Finance clears that entry. Migration 0011 upgrades WBS parent, schedule WBS assignment and predecessor links to composite project-aware foreign keys; cross-project references are rejected by MySQL itself. Review migration changes against the exact production MySQL version in a disposable staging database before rollout. The readiness endpoint refuses traffic when the required inventory, procurement and supplier-invoice tables are absent.


## Local MySQL setup

```sql
CREATE DATABASE integrated_erp
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
CREATE USER 'erp_app'@'%' IDENTIFIED BY 'use-a-strong-unique-password';
GRANT ALL PRIVILEGES ON integrated_erp.* TO 'erp_app'@'%';
FLUSH PRIVILEGES;
```

Then import the schema using an account with DDL permission:

```bash
mysql -u root -p integrated_erp < database/schema.sql
```

Configure `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD` and `DB_NAME` in `.env`. Run `python -m scripts.bootstrap_admin` to apply outstanding migrations, seed roles and permissions, and create the first System Administrator interactively.

## Important model limitations

- There is no normalized `projects` table. `projects_contracts` and `ops_overview_projects` overlap but are not relationally unified.
- Operational tables generally use `project_code`; `user_project_assignments` uses an integer `project_id` without a foreign key to the operational project table.
- `ops_schedule_tasks` has a textual `wbs_code`, not a hierarchical WBS relation.
- Financial and invoice records are not consistently related to a canonical project or each other through foreign keys.
- Procurement now supports material request approval, RFQ issue, supplier quotation capture, quotation award, PO creation, partial/rejected goods receipts, accepted-stock ledger posting and supplier invoice matching to a fully received PO. Matching posts a Pending Expense; Finance clearance marks the invoice Paid. The current model is one material-request line per RFQ/PO/invoice and does not yet cover multi-line requisitions, scoring/approval matrices, invoice variance/credit notes, partial payments, retention or supplier statement reconciliation.
- The system still lacks canonical project/cost-code/contract relationships, certified billing and retention workflows, P6 baselines/relationships, hierarchical weighted progress phases, and full procurement/store valuation and transfer models.

Before new modules depend on these models, introduce versioned migrations that define canonical project IDs and explicit FK relationships. Do not modify the baseline schema casually after other installations have been created.


## Hosted MySQL for Vercel

Vercel does not host the MySQL service from `compose.yaml`. Provision a managed MySQL 8-compatible database separately and configure `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` and `DB_PASSWORD` as Vercel environment variables. Use a dedicated application user with only the permissions required by the application; use a separate migration/bootstrap identity for schema changes and initial administrator creation.

Production connections require TLS with certificate and hostname verification. Set `DB_SSL_ENABLED=true`, `DB_SSL_VERIFY_CERT=true` and `DB_SSL_VERIFY_IDENTITY=true`. Set `DB_SSL_CA` only when the provider requires a CA bundle file that is included in the function bundle. Never disable certificate verification to work around a certificate or hostname error.

The application currently opens and closes a direct MySQL connection for each database operation; it does not maintain an application-level pool. Vercel can run multiple function instances concurrently. For production traffic, use a database provider with a serverless connection proxy/pool where available, place the Vercel function region near the database, and set connection quotas based on expected instance concurrency. Do not assume one Vercel instance or one database connection.

Use a separate database for Preview deployments. Do not allow preview code to mutate production records.
