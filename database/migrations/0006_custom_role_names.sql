-- Convert the legacy fixed role ENUM to a role-name string.
-- Existing role values are retained verbatim. Custom roles can then be
-- assigned to users and resolved through roles/role_permissions.
-- Safe to re-run on MySQL 8.

ALTER TABLE users
    MODIFY COLUMN role VARCHAR(100) NOT NULL DEFAULT 'Site Engineer';
