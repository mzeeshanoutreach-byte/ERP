# Database setup and schema notes

## Supported database

The supplied dump identifies MySQL 8.0.46. The schema uses InnoDB, `utf8mb4`, MySQL 8 collations (including `utf8mb4_0900_ai_ci`) and a CHECK constraint. Use MySQL 8.0 or newer; MariaDB or older MySQL versions have not been verified.

## Schema snapshot

`database/schema.sql` defines 36 tables and contains **no INSERT statements or application records**. This is deliberate: the uploaded database dump included user names, email addresses, phone numbers and password hashes. Those records are not safe to publish as part of a public repository. Create the first System Administrator locally with `python -m scripts.bootstrap_admin` after importing the schema.

The schema file is a baseline for a fresh, empty database. It deliberately does not issue `CREATE DATABASE` or `USE`; the caller/import tool must select the target database first. This allows hosted providers to import into the configured database without requiring database-creation privileges. The local example selects `integrated_erp` on the mysql command line, and Docker selects `MYSQL_DATABASE` for init scripts. It is not a migration for an existing installation. Back up an existing database before applying future schema changes.

## Incremental migrations

The clean-install snapshot includes the operational project status enum and inventory movement ledger. Existing installations created from the earlier snapshot must apply numbered migrations in order. **Do not re-import the clean-install schema into an existing database.** Take and verify a database backup first, then run:

```bash
mysql -u erp_migrator -p integrated_erp < database/migrations/0002_ops_project_statuses.sql
mysql -u erp_migrator -p integrated_erp < database/migrations/0003_inventory_movement_ledger.sql
mysql -u erp_migrator -p integrated_erp < database/migrations/0004_session_version_revocation.sql
```

Migration 0003 creates the inventory movement table and carries forward every existing non-zero on-hand balance as an opening entry. Migration 0004 adds the database-backed session version used to revoke older signed browser sessions after a password reset/change, role change, lockout or account status/security change. Both migrations are additive and safe to re-run. The repository does not yet have a general-purpose migration tracking/runner; record applied migration numbers in the deployment change log. Review future migrations against the exact production MySQL version in staging. The readiness endpoint now checks that both required schema additions are present before it reports the application ready.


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

Configure `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD` and `DB_NAME` in `.env`. Run `python -m utils.rbac_setup` (also called by the bootstrap script) to seed roles and permissions, then `python -m scripts.bootstrap_admin` to create the first administrator.

## Important model limitations

- There is no normalized `projects` table. `projects_contracts` and `ops_overview_projects` overlap but are not relationally unified.
- Operational tables generally use `project_code`; `user_project_assignments` uses an integer `project_id` without a foreign key to the operational project table.
- `ops_schedule_tasks` has a textual `wbs_code`, not a hierarchical WBS relation.
- Financial and invoice records are not consistently related to a canonical project or each other through foreign keys.
- The schema does not yet model full RFQ/quotation/PO/goods-receipt/payment states, certification/retention billing, P6 baselines/relationships, or weighted progress phases.

Before new modules depend on these models, introduce versioned migrations that define canonical project IDs and explicit FK relationships. Do not modify the baseline schema casually after other installations have been created.


## Hosted MySQL for Vercel

Vercel does not host the MySQL service from `compose.yaml`. Provision a managed MySQL 8-compatible database separately and configure `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` and `DB_PASSWORD` as Vercel environment variables. Use a dedicated application user with only the permissions required by the application; use a separate migration/bootstrap identity for schema changes and initial administrator creation.

Production connections require TLS with certificate and hostname verification. Set `DB_SSL_ENABLED=true`, `DB_SSL_VERIFY_CERT=true` and `DB_SSL_VERIFY_IDENTITY=true`. Set `DB_SSL_CA` only when the provider requires a CA bundle file that is included in the function bundle. Never disable certificate verification to work around a certificate or hostname error.

The application currently opens and closes a direct MySQL connection for each database operation; it does not maintain an application-level pool. Vercel can run multiple function instances concurrently. For production traffic, use a database provider with a serverless connection proxy/pool where available, place the Vercel function region near the database, and set connection quotas based on expected instance concurrency. Do not assume one Vercel instance or one database connection.

Use a separate database for Preview deployments. Do not allow preview code to mutate production records.
