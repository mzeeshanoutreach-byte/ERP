-- Enforce same-project relationships at the database layer.
-- Existing cross-project references are not rewritten: MySQL rejects this
-- migration if such inconsistent rows exist, so they can be audited/repaired.

-- Composite unique keys are referenced by the project-aware foreign keys.
SET @wbs_project_key_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_wbs_nodes'
      AND index_name = 'uq_ops_wbs_id_project'
);
SET @wbs_project_key_ddl = IF(
    @wbs_project_key_exists = 0,
    'ALTER TABLE ops_wbs_nodes ADD UNIQUE KEY uq_ops_wbs_id_project (id, project_code)',
    'SELECT 1'
);
PREPARE scope_stmt FROM @wbs_project_key_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @schedule_project_key_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'uq_ops_schedule_id_project'
);
SET @schedule_project_key_ddl = IF(
    @schedule_project_key_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD UNIQUE KEY uq_ops_schedule_id_project (id, project_code)',
    'SELECT 1'
);
PREPARE scope_stmt FROM @schedule_project_key_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

-- Foreign-key child indexes support project-scoped predecessor and WBS lookups.
SET @task_wbs_scope_index_columns = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'idx_ops_schedule_wbs_node'
);
SET @task_wbs_scope_index_ddl = IF(
    @task_wbs_scope_index_columns = 1,
    'ALTER TABLE ops_schedule_tasks DROP INDEX idx_ops_schedule_wbs_node, ADD KEY idx_ops_schedule_wbs_node (wbs_node_id, project_code)',
    IF(
        @task_wbs_scope_index_columns = 0,
        'ALTER TABLE ops_schedule_tasks ADD KEY idx_ops_schedule_wbs_node (wbs_node_id, project_code)',
        'SELECT 1'
    )
);
PREPARE scope_stmt FROM @task_wbs_scope_index_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @task_predecessor_scope_index_columns = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'idx_ops_schedule_predecessor'
);
SET @task_predecessor_scope_index_ddl = IF(
    @task_predecessor_scope_index_columns = 1,
    'ALTER TABLE ops_schedule_tasks DROP INDEX idx_ops_schedule_predecessor, ADD KEY idx_ops_schedule_predecessor (predecessor_task_id, project_code)',
    IF(
        @task_predecessor_scope_index_columns = 0,
        'ALTER TABLE ops_schedule_tasks ADD KEY idx_ops_schedule_predecessor (predecessor_task_id, project_code)',
        'SELECT 1'
    )
);
PREPARE scope_stmt FROM @task_predecessor_scope_index_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

-- Replace the old id-only self-reference with (parent_id, project_code).
SET @wbs_parent_fk_columns = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'ops_wbs_nodes'
      AND constraint_name = 'fk_ops_wbs_parent'
);
SET @wbs_parent_fk_drop = IF(
    @wbs_parent_fk_columns = 1,
    'ALTER TABLE ops_wbs_nodes DROP FOREIGN KEY fk_ops_wbs_parent',
    'SELECT 1'
);
PREPARE scope_stmt FROM @wbs_parent_fk_drop;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @wbs_parent_fk_columns = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'ops_wbs_nodes'
      AND constraint_name = 'fk_ops_wbs_parent'
);
SET @wbs_parent_fk_add = IF(
    @wbs_parent_fk_columns = 0,
    'ALTER TABLE ops_wbs_nodes ADD CONSTRAINT fk_ops_wbs_parent FOREIGN KEY (parent_id, project_code) REFERENCES ops_wbs_nodes (id, project_code) ON DELETE RESTRICT',
    'SELECT 1'
);
PREPARE scope_stmt FROM @wbs_parent_fk_add;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

-- Schedule WBS assignments must reference a WBS leaf in the same project.
SET @task_wbs_fk_columns = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND constraint_name = 'fk_ops_schedule_wbs_node'
);
SET @task_wbs_fk_drop = IF(
    @task_wbs_fk_columns = 1,
    'ALTER TABLE ops_schedule_tasks DROP FOREIGN KEY fk_ops_schedule_wbs_node',
    'SELECT 1'
);
PREPARE scope_stmt FROM @task_wbs_fk_drop;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @task_wbs_fk_columns = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND constraint_name = 'fk_ops_schedule_wbs_node'
);
SET @task_wbs_fk_add = IF(
    @task_wbs_fk_columns = 0,
    'ALTER TABLE ops_schedule_tasks ADD CONSTRAINT fk_ops_schedule_wbs_node FOREIGN KEY (wbs_node_id, project_code) REFERENCES ops_wbs_nodes (id, project_code) ON DELETE RESTRICT',
    'SELECT 1'
);
PREPARE scope_stmt FROM @task_wbs_fk_add;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

-- Finish-to-start predecessors must also belong to the same project.
SET @predecessor_fk_columns = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND constraint_name = 'fk_ops_schedule_predecessor'
);
SET @predecessor_fk_drop = IF(
    @predecessor_fk_columns = 1,
    'ALTER TABLE ops_schedule_tasks DROP FOREIGN KEY fk_ops_schedule_predecessor',
    'SELECT 1'
);
PREPARE scope_stmt FROM @predecessor_fk_drop;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @predecessor_fk_columns = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND constraint_name = 'fk_ops_schedule_predecessor'
);
SET @predecessor_fk_add = IF(
    @predecessor_fk_columns = 0,
    'ALTER TABLE ops_schedule_tasks ADD CONSTRAINT fk_ops_schedule_predecessor FOREIGN KEY (predecessor_task_id, project_code) REFERENCES ops_schedule_tasks (id, project_code) ON DELETE RESTRICT',
    'SELECT 1'
);
PREPARE scope_stmt FROM @predecessor_fk_add;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;
