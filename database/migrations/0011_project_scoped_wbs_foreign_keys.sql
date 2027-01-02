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

-- Child-side composite indexes make same-project lookups efficient.
SET @wbs_parent_scope_index_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_wbs_nodes'
      AND index_name = 'idx_ops_wbs_parent_project'
);
SET @wbs_parent_scope_index_ddl = IF(
    @wbs_parent_scope_index_exists = 0,
    'ALTER TABLE ops_wbs_nodes ADD KEY idx_ops_wbs_parent_project (parent_id, project_code)',
    'SELECT 1'
);
PREPARE scope_stmt FROM @wbs_parent_scope_index_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @task_wbs_scope_index_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'idx_ops_schedule_wbs_project'
);
SET @task_wbs_scope_index_ddl = IF(
    @task_wbs_scope_index_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD KEY idx_ops_schedule_wbs_project (wbs_node_id, project_code)',
    'SELECT 1'
);
PREPARE scope_stmt FROM @task_wbs_scope_index_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

SET @task_predecessor_scope_index_exists = (
    SELECT COUNT(*) FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'ops_schedule_tasks'
      AND index_name = 'idx_ops_schedule_predecessor_project'
);
SET @task_predecessor_scope_index_ddl = IF(
    @task_predecessor_scope_index_exists = 0,
    'ALTER TABLE ops_schedule_tasks ADD KEY idx_ops_schedule_predecessor_project (predecessor_task_id, project_code)',
    'SELECT 1'
);
PREPARE scope_stmt FROM @task_predecessor_scope_index_ddl;
EXECUTE scope_stmt;
DEALLOCATE PREPARE scope_stmt;

-- Remove old id-only constraints. Add the same constraint names back with
-- project_code included. Composite constraints already present in a clean
-- schema have two key-column rows and are left untouched on repeat runs.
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
