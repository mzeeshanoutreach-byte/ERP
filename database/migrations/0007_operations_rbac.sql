-- Add the internal operations workspace and action-level quality permissions.
-- Backfill only reviewed built-in grants. INSERT IGNORE makes this safe to rerun.
-- Existing custom role assignments are not overwritten.

INSERT IGNORE INTO permissions (perm_key, module_name, description)
VALUES
    ('operations.view', 'Operations Workspace', 'Access the assigned-project operations workspace'),
    ('quality.view', 'Quality & Safety Management', 'View quality and safety records'),
    ('quality.create', 'Quality & Safety Management', 'Create quality and safety records'),
    ('quality.edit', 'Quality & Safety Management', 'Edit quality and safety records'),
    ('quality.approve', 'Quality & Safety Management', 'Review and close quality and safety records'),
    ('quality.export', 'Quality & Safety Management', 'Export quality and safety records');

INSERT IGNORE INTO roles (role_name, description, is_system_role)
VALUES
    ('Contracts Manager', 'Contract administration, commercial changes, approvals and reporting.', 1),
    ('QA/QC & HSE Officer', 'Quality inspections, safety observations and corrective actions.', 1);

INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p
  ON (
    (r.role_name = 'System Administrator'
      AND p.perm_key IN (
        'operations.view', 'quality.view', 'quality.create',
        'quality.edit', 'quality.approve', 'quality.export'
      ))
    OR
    (r.role_name = 'Managing Director'
      AND p.perm_key IN (
        'operations.view', 'inventory.view', 'quality.view', 'quality.approve'
      ))
    OR
    (r.role_name = 'Project Manager'
      AND p.perm_key IN (
        'operations.view', 'procurement.view', 'procurement.create',
        'procurement.approve', 'inventory.view', 'inventory.create',
        'inventory.edit', 'quality.view', 'quality.create', 'quality.edit',
        'contracts.create', 'contracts.approve'
      ))
    OR
    (r.role_name = 'Planning Engineer'
      AND p.perm_key = 'operations.view')
    OR
    (r.role_name = 'Site Engineer'
      AND p.perm_key IN (
        'operations.view', 'procurement.create', 'quality.view',
        'quality.create', 'quality.edit'
      ))
    OR
    (r.role_name = 'Procurement Officer'
      AND p.perm_key IN ('operations.view', 'projects.view'))
    OR
    (r.role_name = 'Store Officer'
      AND p.perm_key IN ('operations.view', 'projects.view'))
    OR
    (r.role_name = 'Contracts Manager'
      AND p.perm_key IN (
        'operations.view', 'projects.view', 'contracts.view',
        'contracts.create', 'contracts.edit', 'contracts.delete',
        'contracts.approve', 'contracts.export',
        'documents.view', 'documents.upload',
        'reports.view', 'reports.export', 'notifications.view'
      ))
    OR
    (r.role_name = 'QA/QC & HSE Officer'
      AND p.perm_key IN (
        'operations.view', 'projects.view',
        'quality.view', 'quality.create', 'quality.edit',
        'quality.approve', 'quality.export',
        'documents.view', 'documents.upload',
        'reports.view', 'reports.export', 'notifications.view'
      ))
    OR
    (r.role_name = 'Executive'
      AND p.perm_key = 'operations.view')
  );
