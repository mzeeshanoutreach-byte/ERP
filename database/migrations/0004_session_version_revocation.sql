-- Add database-backed session versioning for revocation of signed Flask sessions.
-- This migration is safe to re-run.

SET @session_version_column_exists = (
  SELECT COUNT(*)
  FROM information_schema.columns
  WHERE table_schema = DATABASE()
    AND table_name = 'users'
    AND column_name = 'session_version'
);

SET @session_version_ddl = IF(
  @session_version_column_exists = 0,
  'ALTER TABLE users ADD COLUMN session_version INT UNSIGNED NOT NULL DEFAULT 0 AFTER must_set_password',
  'SELECT 1'
);

PREPARE add_session_version_stmt FROM @session_version_ddl;
EXECUTE add_session_version_stmt;
DEALLOCATE PREPARE add_session_version_stmt;
