-- Add Finance Officer create permission without replacing existing custom grants.
-- Safe to rerun. Existing role permissions are preserved.

INSERT IGNORE INTO permissions (perm_key, module_name, description)
VALUES (
    'finance.create',
    'Financial Management',
    'Create access for Financial Management'
);

INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p ON p.perm_key = 'finance.create'
WHERE r.role_name = 'Finance Officer';
