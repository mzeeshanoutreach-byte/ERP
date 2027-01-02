-- Convert the legacy fixed role ENUM to database-defined role names.
-- Existing role values are retained. The legacy Admin alias is normalized to
-- the canonical System Administrator role. Former ENUM roles Accountant and
-- Executive are restored as explicit least-privilege RBAC roles.
-- Safe to re-run on MySQL 8.

ALTER TABLE users
    MODIFY COLUMN role VARCHAR(100) NOT NULL DEFAULT 'Site Engineer';

UPDATE users
SET role = 'System Administrator',
    session_version = session_version + 1
WHERE LOWER(TRIM(role)) = 'admin';

INSERT IGNORE INTO roles (role_name, description, is_system_role)
VALUES
    ('Accountant', 'Accounting records, billing and financial reporting.', 1),
    ('Executive', 'Read-only business oversight and reporting.', 1);

INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p
    ON p.perm_key IN (
        'accounts.view',
        'accounts.create',
        'accounts.edit',
        'accounts.export',
        'finance.view',
        'finance.view_reports',
        'clients.view',
        'vendors.view',
        'notifications.view'
    )
WHERE r.role_name = 'Accountant';

INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p
    ON p.perm_key IN (
        'projects.view',
        'progress.view',
        'finance.view_reports',
        'accounts.view',
        'reports.view',
        'reports.export',
        'notifications.view'
    )
WHERE r.role_name = 'Executive';
