-- Add the full project lifecycle statuses used by the admin project register.
-- Safe to re-run: MODIFY COLUMN replaces the enum definition with the same values.
ALTER TABLE ops_overview_projects
  MODIFY COLUMN status_label
  ENUM('Planned','On Track','Delayed','In Progress','On Hold','Completed')
  COLLATE utf8mb4_unicode_ci
  NOT NULL DEFAULT 'In Progress';
