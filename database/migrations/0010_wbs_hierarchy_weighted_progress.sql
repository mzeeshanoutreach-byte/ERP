-- Add a hierarchical WBS, task-level weights and finish-to-start task dependencies.
-- Existing schedule records remain valid and retain their current task percentages.

CREATE TABLE IF NOT EXISTS ops_wbs_nodes (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    project_code VARCHAR(40) NOT NULL,
    wbs_code VARCHAR(40) NOT NULL,
    node_name VARCHAR(200) NOT NULL,
    parent_id INT UNSIGNED DEFAULT NULL,
    weight_percent DECIMAL(5,2) NOT NULL DEFAULT 100.00,
    sort_order INT NOT NULL DEFAULT 0,
    description TEXT,
    created_by VARCHAR(120) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_wbs_project_code (project_code, wbs_code),
    KEY idx_ops_wbs_parent (project_code, parent_id, sort_order),
    CONSTRAINT fk_ops_wbs_parent
        FOREIGN KEY (parent_id) REFERENCES ops_wbs_nodes(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_wbs_weight CHECK (weight_percent > 0 AND weight_percent <= 100)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

SET @wbs_node_column_exists = (
    SELECT COUNT(*) FROM information_schema.columns
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND column_name = 'wbs_node_id'
);
SET @wbs_node_column_ddl = IF(
    @wbs_node_column_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD COLUMN wbs_node_id INT UNSIGNED DEFAULT NULL',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @wbs_node_column_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

SET @weight_column_exists = (
    SELECT COUNT(*) FROM information_schema.columns
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND column_name = 'weight_percent'
);
SET @weight_column_ddl = IF(
    @weight_column_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD COLUMN weight_percent DECIMAL(5,2) NOT NULL DEFAULT 100.00',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @weight_column_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

SET @predecessor_column_exists = (
    SELECT COUNT(*) FROM information_schema.columns
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND column_name = 'predecessor_task_id'
);
SET @predecessor_column_ddl = IF(
    @predecessor_column_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD COLUMN predecessor_task_id INT UNSIGNED DEFAULT NULL',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @predecessor_column_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

SET @wbs_index_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'idx_ops_schedule_wbs_node'
);
SET @wbs_index_ddl = IF(
    @wbs_index_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD KEY idx_ops_schedule_wbs_node (wbs_node_id)',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @wbs_index_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

SET @predecessor_index_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'idx_ops_schedule_predecessor'
);
SET @predecessor_index_ddl = IF(
    @predecessor_index_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD KEY idx_ops_schedule_predecessor (predecessor_task_id)',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @predecessor_index_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

SET @wbs_fk_exists = (
    SELECT COUNT(*) FROM information_schema.referential_constraints
    WHERE constraint_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND constraint_name = 'fk_ops_schedule_wbs_node'
);
SET @wbs_fk_ddl = IF(
    @wbs_fk_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD CONSTRAINT fk_ops_schedule_wbs_node FOREIGN KEY (wbs_node_id) REFERENCES ops_wbs_nodes(id) ON DELETE RESTRICT',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @wbs_fk_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

SET @predecessor_fk_exists = (
    SELECT COUNT(*) FROM information_schema.referential_constraints
    WHERE constraint_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND constraint_name = 'fk_ops_schedule_predecessor'
);
SET @predecessor_fk_ddl = IF(
    @predecessor_fk_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD CONSTRAINT fk_ops_schedule_predecessor FOREIGN KEY (predecessor_task_id) REFERENCES ops_schedule_tasks(id) ON DELETE RESTRICT',
    'SELECT 1'
);
PREPARE wbs_stmt FROM @predecessor_fk_ddl;
EXECUTE wbs_stmt;
DEALLOCATE PREPARE wbs_stmt;

INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p ON p.perm_key = 'wbs.delete'
WHERE r.role_name IN ('Project Manager', 'Planning Engineer');
