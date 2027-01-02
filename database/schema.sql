-- Import this file into the target database selected by the mysql client/managed provider.
-- Create/select the target database before import; this file does not create or switch databases.

-- Integrated ERP schema-only database snapshot.
-- MySQL 8.0+ / InnoDB / utf8mb4.
-- No user, credential, or demo-row data is included.

/*!40101 SET @OLD_CHARACTER_SET_CLIENT=@@CHARACTER_SET_CLIENT */;
/*!40101 SET @OLD_CHARACTER_SET_RESULTS=@@CHARACTER_SET_RESULTS */;
/*!40101 SET @OLD_COLLATION_CONNECTION=@@COLLATION_CONNECTION */;
/*!50503 SET NAMES utf8mb4 */;
/*!40103 SET @OLD_TIME_ZONE=@@TIME_ZONE */;
/*!40103 SET TIME_ZONE='+00:00' */;
/*!40014 SET @OLD_UNIQUE_CHECKS=@@UNIQUE_CHECKS, UNIQUE_CHECKS=0 */;
/*!40014 SET @OLD_FOREIGN_KEY_CHECKS=@@FOREIGN_KEY_CHECKS, FOREIGN_KEY_CHECKS=0 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
/*!40111 SET @OLD_SQL_NOTES=@@SQL_NOTES, SQL_NOTES=0 */;

--
-- Table structure for table `accounts_management`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `accounts_management` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `account_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `account_name` varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  `account_type` enum('Bank','Cash','Receivable','Payable') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Bank',
  `balance` decimal(14,2) NOT NULL DEFAULT '0.00',
  `status` enum('Active','Inactive') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Active',
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `account_code` (`account_code`),
  KEY `idx_accounts_type` (`account_type`),
  KEY `idx_accounts_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `audit_logs`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `audit_logs` (
  `id` int NOT NULL AUTO_INCREMENT,
  `actor_user_id` int DEFAULT NULL,
  `action` varchar(120) NOT NULL,
  `module_name` varchar(60) NOT NULL,
  `target_record` varchar(120) DEFAULT '',
  `details` text,
  `ip_address` varchar(64) DEFAULT '',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `fk_audit_actor` (`actor_user_id`),
  CONSTRAINT `fk_audit_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `backup_restore_logs`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `backup_restore_logs` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `backup_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `backup_type` enum('Full Database','Schema Only','Incremental') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Full Database',
  `file_name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `file_size_mb` decimal(10,2) NOT NULL DEFAULT '0.00',
  `storage_target` enum('Local Disk','S3 Vault','NAS') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Local Disk',
  `status` enum('Successful','Restored','Failed','In Progress') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Successful',
  `notes` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `created_by` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'admin',
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `restored_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `backup_code` (`backup_code`),
  KEY `idx_bak_status` (`status`),
  KEY `idx_bak_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `clients_consultants`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `clients_consultants` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(150) NOT NULL,
  `type` varchar(30) NOT NULL DEFAULT 'Client',
  `contact` varchar(50) NOT NULL,
  `email` varchar(120) NOT NULL,
  `status` varchar(20) NOT NULL DEFAULT 'Active',
  `notes` text,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `company_settings`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `company_settings` (
  `id` int NOT NULL AUTO_INCREMENT,
  `company_name` varchar(150) NOT NULL DEFAULT 'Integrated ERP',
  `tagline` varchar(200) NOT NULL DEFAULT 'Operations & Control Suite',
  `short_code` varchar(10) NOT NULL DEFAULT 'ERP',
  `primary_email` varchar(120) DEFAULT NULL,
  `updated_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `contractors_suppliers`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `contractors_suppliers` (
  `id` int NOT NULL AUTO_INCREMENT,
  `name` varchar(150) NOT NULL,
  `type` enum('Contractor','Supplier') NOT NULL DEFAULT 'Contractor',
  `contact` varchar(60) NOT NULL,
  `email` varchar(150) NOT NULL,
  `status` enum('Active','Inactive') NOT NULL DEFAULT 'Active',
  `notes` text,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_type_status` (`type`,`status`),
  KEY `idx_name` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `departments`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `departments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `department_name` varchar(120) NOT NULL,
  `department_head` varchar(120) NOT NULL,
  `description` text,
  `employees_count` int NOT NULL DEFAULT '0',
  `projects_count` int NOT NULL DEFAULT '0',
  `status` enum('Active','Inactive') NOT NULL DEFAULT 'Active',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `department_name` (`department_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `employees`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `employees` (
  `id` int NOT NULL AUTO_INCREMENT,
  `employee_code` varchar(30) NOT NULL,
  `full_name` varchar(120) NOT NULL,
  `email` varchar(150) DEFAULT NULL,
  `phone` varchar(40) DEFAULT NULL,
  `department` varchar(80) NOT NULL DEFAULT 'General',
  `designation` varchar(100) NOT NULL DEFAULT 'Staff',
  `role_name` varchar(80) DEFAULT NULL,
  `employment_type` varchar(30) NOT NULL DEFAULT 'Full-Time',
  `status` varchar(25) NOT NULL DEFAULT 'Active',
  `hire_date` date DEFAULT NULL,
  `reporting_manager` varchar(120) DEFAULT NULL,
  `user_id` int DEFAULT NULL,
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `employee_code` (`employee_code`),
  KEY `idx_emp_dept` (`department`),
  KEY `idx_emp_status` (`status`),
  KEY `fk_emp_user` (`user_id`),
  CONSTRAINT `fk_emp_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `finance_transactions`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `finance_transactions` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `entry_date` date NOT NULL,
  `month_label` varchar(16) COLLATE utf8mb4_unicode_ci NOT NULL,
  `entry_type` enum('Revenue','Expense') COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `title` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `amount` decimal(14,2) NOT NULL DEFAULT '0.00',
  `status` enum('Cleared','Pending','Draft') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Cleared',
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_finance_date` (`entry_date`),
  KEY `idx_finance_type` (`entry_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `invoices_billing`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `invoices_billing` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `invoice_no` varchar(40) COLLATE utf8mb4_unicode_ci NOT NULL,
  `client_name` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `project_code` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `issue_date` date NOT NULL,
  `due_date` date DEFAULT NULL,
  `amount` decimal(14,2) NOT NULL DEFAULT '0.00',
  `status` enum('Paid','Pending','Overdue','Draft') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Pending',
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `invoice_no` (`invoice_no`),
  KEY `idx_invoices_status` (`status`),
  KEY `idx_invoices_date` (`issue_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_audit_logs`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_audit_logs` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `actor_username` varchar(80) NOT NULL,
  `actor_role` varchar(60) NOT NULL,
  `module_key` varchar(60) NOT NULL,
  `action` varchar(60) NOT NULL,
  `project_code` varchar(40) DEFAULT NULL,
  `details` varchar(300) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_oal_actor` (`actor_username`),
  KEY `idx_oal_module` (`module_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_contracts`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_contracts` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `contract_no` varchar(40) NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `contractor_name` varchar(150) NOT NULL,
  `scope_title` varchar(200) NOT NULL,
  `contract_value` decimal(15,2) NOT NULL DEFAULT '0.00',
  `start_date` date NOT NULL,
  `end_date` date NOT NULL,
  `status` enum('Active','Completed','On Hold','Terminated') NOT NULL DEFAULT 'Active',
  `created_by` varchar(80) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `contract_no` (`contract_no`),
  KEY `idx_ops_contracts_project` (`project_code`),
  KEY `idx_ops_contracts_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_inventory_items`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_inventory_items` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `sku_code` varchar(40) NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `item_name` varchar(200) NOT NULL,
  `category` varchar(80) NOT NULL DEFAULT 'General',
  `unit` varchar(24) NOT NULL DEFAULT 'Nos',
  `stock_qty` decimal(12,2) NOT NULL DEFAULT '0.00',
  `reorder_level` decimal(12,2) NOT NULL DEFAULT '0.00',
  `warehouse_loc` varchar(100) NOT NULL DEFAULT 'Main Yard',
  `last_checked_at` datetime DEFAULT NULL,
  `updated_by` varchar(80) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `sku_code` (`sku_code`),
  KEY `idx_ops_inv_project` (`project_code`),
  KEY `idx_ops_inv_qty` (`stock_qty`,`reorder_level`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_inventory_movements`

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET NAMES utf8mb4 */;
CREATE TABLE `ops_inventory_movements` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `item_id` int unsigned NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `movement_type` enum('Opening','Receipt','Issue','Adjustment','Return') NOT NULL,
  `quantity` decimal(12,2) NOT NULL,
  `quantity_before` decimal(12,2) NOT NULL,
  `quantity_after` decimal(12,2) NOT NULL,
  `reference_no` varchar(80) DEFAULT NULL,
  `reason` varchar(255) NOT NULL,
  `actor_user_id` int DEFAULT NULL,
  `created_by` varchar(120) NOT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_ops_inv_movements_item_created` (`item_id`,`created_at`,`id`),
  KEY `idx_ops_inv_movements_project_created` (`project_code`,`created_at`),
  CONSTRAINT `fk_ops_inv_movement_item`
    FOREIGN KEY (`item_id`) REFERENCES `ops_inventory_items` (`id`) ON DELETE RESTRICT,
  CONSTRAINT `fk_ops_inv_movement_actor`
    FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL,
  CONSTRAINT `chk_ops_inv_movement_qty` CHECK (`quantity` > 0),
  CONSTRAINT `chk_ops_inv_movement_before` CHECK (`quantity_before` >= 0),
  CONSTRAINT `chk_ops_inv_movement_after` CHECK (`quantity_after` >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

-- Table structure for table `ops_material_requests`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_material_requests` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `mr_no` varchar(40) NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `item_name` varchar(200) NOT NULL,
  `unit` varchar(24) NOT NULL DEFAULT 'Nos',
  `qty` decimal(12,2) NOT NULL DEFAULT '1.00',
  `estimated_cost` decimal(15,2) NOT NULL DEFAULT '0.00',
  `po_ref` varchar(60) DEFAULT NULL,
  `priority` enum('Normal','Urgent','Critical') NOT NULL DEFAULT 'Normal',
  `status` enum('Pending','Approved','RFQ Issued','PO Issued','Partially Received','Received','Rejected') NOT NULL DEFAULT 'Pending',
  `requested_by` varchar(80) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `mr_no` (`mr_no`),
  KEY `idx_ops_mr_project` (`project_code`),
  KEY `idx_ops_mr_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_overview_activities`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_overview_activities` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `project_code` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `module_tag` varchar(60) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Operations',
  `activity_text` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `tone` enum('info','warn','ok','alert') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'info',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_ops_act_created` (`created_at`,`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_overview_alerts`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_overview_alerts` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `alert_text` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `severity` enum('Warning','Critical','Info','Success') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Warning',
  `is_read` tinyint(1) NOT NULL DEFAULT '0',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `target_role` varchar(60) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `target_discipline` varchar(40) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `next_day_cue` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  KEY `idx_ops_alr_read` (`is_read`,`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_overview_projects`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_overview_projects` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `project_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `project_name` varchar(160) COLLATE utf8mb4_unicode_ci NOT NULL,
  `discipline` enum('Civil','Mechanical','Electrical') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Civil',
  `project_manager` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Unassigned',
  `contract_value` decimal(14,2) NOT NULL DEFAULT '0.00',
  `planned_pct` decimal(5,2) NOT NULL DEFAULT '0.00',
  `actual_pct` decimal(5,2) NOT NULL DEFAULT '0.00',
  `status_label` enum('Planned','On Track','Delayed','In Progress','On Hold','Completed') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'In Progress',
  `record_date` date NOT NULL,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  `pm_username` varchar(80) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `pm_name` varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `revised_amount` decimal(14,2) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `project_code` (`project_code`),
  KEY `idx_ops_ov_status` (`status_label`),
  KEY `idx_ops_ov_date` (`record_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_overview_requests`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_overview_requests` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `request_type` enum('Material Request','Stock Check') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Material Request',
  `project_code` varchar(32) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `summary` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` enum('Pending','Approved','Resolved') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Pending',
  `created_by` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'admin',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_project_assignments`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_project_assignments` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `username` varchar(80) NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `discipline` enum('General','Civil','Mechanical','Electrical','Procurement','Store','QA/HSE','Planning') NOT NULL DEFAULT 'General',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_opa_user_proj_disc` (`username`,`project_code`,`discipline`),
  KEY `idx_opa_user` (`username`),
  KEY `idx_opa_proj` (`project_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_quality_safety_logs`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_quality_safety_logs` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `log_no` varchar(40) NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `log_type` enum('Quality Check','Safety Incident','Near Miss','Site Log') NOT NULL DEFAULT 'Site Log',
  `title` varchar(200) NOT NULL,
  `details` text,
  `severity` enum('Low','Medium','High','Critical') NOT NULL DEFAULT 'Low',
  `status` enum('Open','In Progress','Closed') NOT NULL DEFAULT 'Open',
  `reported_by` varchar(80) DEFAULT NULL,
  `log_date` date NOT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `log_no` (`log_no`),
  KEY `idx_ops_qs_project` (`project_code`),
  KEY `idx_ops_qs_type` (`log_type`),
  KEY `idx_ops_qs_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_schedule_tasks`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_schedule_tasks` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `task_code` varchar(40) NOT NULL,
  `project_code` varchar(40) NOT NULL,
  `wbs_code` varchar(40) NOT NULL DEFAULT '1.0',
  `task_title` varchar(200) NOT NULL,
  `owner_role` varchar(80) NOT NULL DEFAULT 'Planning Engineer',
  `start_date` date NOT NULL,
  `due_date` date NOT NULL,
  `planned_pct` decimal(5,2) NOT NULL DEFAULT '0.00',
  `actual_pct` decimal(5,2) NOT NULL DEFAULT '0.00',
  `status` enum('Not Started','In Progress','Delayed','Completed') NOT NULL DEFAULT 'Not Started',
  `created_by` varchar(80) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `task_code` (`task_code`),
  KEY `idx_ops_sched_project` (`project_code`),
  KEY `idx_ops_sched_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `ops_variation_orders`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `ops_variation_orders` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `vo_no` varchar(40) NOT NULL,
  `contract_id` int unsigned NOT NULL,
  `title` varchar(200) NOT NULL,
  `reason` text,
  `amount_impact` decimal(15,2) NOT NULL DEFAULT '0.00',
  `days_impact` int NOT NULL DEFAULT '0',
  `status` enum('Pending','Approved','Rejected') NOT NULL DEFAULT 'Pending',
  `requested_by` varchar(80) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `vo_no` (`vo_no`),
  KEY `fk_vo_contract` (`contract_id`),
  KEY `idx_ops_vo_status` (`status`),
  CONSTRAINT `fk_vo_contract` FOREIGN KEY (`contract_id`) REFERENCES `ops_contracts` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `password_reset_requests`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `password_reset_requests` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `email` varchar(150) NOT NULL,
  `reason` varchar(255) DEFAULT 'Forgot password',
  `status` enum('pending','approved','rejected','used') DEFAULT 'pending',
  `requested_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `approved_at` timestamp NULL DEFAULT NULL,
  `approved_by` int DEFAULT NULL,
  `expires_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `user_id` (`user_id`),
  CONSTRAINT `password_reset_requests_ibfk_1` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `password_setup_tokens`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `password_setup_tokens` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `token_hash` varchar(255) NOT NULL,
  `expires_at` datetime NOT NULL,
  `used_at` datetime DEFAULT NULL,
  `created_by` int DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_pst_user` (`user_id`),
  KEY `idx_pst_expires` (`expires_at`),
  CONSTRAINT `fk_pst_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `permissions`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `permissions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `perm_key` varchar(100) NOT NULL,
  `module_name` varchar(60) NOT NULL,
  `description` varchar(255) DEFAULT '',
  PRIMARY KEY (`id`),
  UNIQUE KEY `perm_key` (`perm_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `procurement_requests`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `procurement_requests` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `request_no` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `item_name` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `quantity` decimal(12,2) NOT NULL DEFAULT '0.00',
  `unit` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'units',
  `supplier_name` varchar(180) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `estimated_cost` decimal(14,2) NOT NULL DEFAULT '0.00',
  `status` enum('Pending','Approved','Ordered','Rejected') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Pending',
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `request_no` (`request_no`),
  KEY `idx_procurement_status` (`status`),
  KEY `idx_procurement_req_no` (`request_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `projects_contracts`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `projects_contracts` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `project_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `name` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `client_name` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `status` enum('In Progress','Active','Completed','On Hold','Planned') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'In Progress',
  `progress` tinyint unsigned NOT NULL DEFAULT '0',
  `contract_value` decimal(14,2) NOT NULL DEFAULT '0.00',
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `project_code` (`project_code`),
  KEY `idx_projects_contracts_status` (`status`),
  CONSTRAINT `chk_projects_progress` CHECK ((`progress` <= 100))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `reports_analytics`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `reports_analytics` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `report_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `report_title` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` enum('Overview','Department','Project','Finance','HR') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Overview',
  `downloads_count` int unsigned NOT NULL DEFAULT '0',
  `generated_date` date NOT NULL,
  `status` enum('Ready','Scheduled','Draft') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Ready',
  `summary_notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `report_code` (`report_code`),
  KEY `idx_reports_category` (`category`),
  KEY `idx_reports_date` (`generated_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `role_permissions`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `role_permissions` (
  `role_id` int NOT NULL,
  `permission_id` int NOT NULL,
  PRIMARY KEY (`role_id`,`permission_id`),
  KEY `fk_rp_permission` (`permission_id`),
  CONSTRAINT `fk_rp_permission` FOREIGN KEY (`permission_id`) REFERENCES `permissions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rp_role` FOREIGN KEY (`role_id`) REFERENCES `roles` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `roles`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `roles` (
  `id` int NOT NULL AUTO_INCREMENT,
  `role_name` varchar(100) NOT NULL,
  `description` varchar(255) DEFAULT '',
  `is_system_role` tinyint(1) DEFAULT '0',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `role_name` (`role_name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `security_monitoring_events`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `security_monitoring_events` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `event_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `event_type` enum('Active Session','Failed Login','Suspicious Activity','Blocked IP') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Failed Login',
  `username` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'system',
  `ip_address` varchar(64) COLLATE utf8mb4_unicode_ci NOT NULL,
  `description` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `severity` enum('Low','Medium','High','Critical') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Medium',
  `status` enum('Open','Monitoring','Blocked','Resolved') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Open',
  `event_time` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `event_code` (`event_code`),
  KEY `idx_sec_mon_type` (`event_type`),
  KEY `idx_sec_mon_status` (`status`),
  KEY `idx_sec_mon_time` (`event_time`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `store_inventory`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `store_inventory` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `item_code` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL,
  `item_name` varchar(180) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'Material',
  `quantity` decimal(12,2) NOT NULL DEFAULT '0.00',
  `reorder_level` decimal(12,2) NOT NULL DEFAULT '50.00',
  `unit` varchar(32) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'units',
  `warehouse_location` varchar(120) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `status` enum('In Stock','Low Stock','Out of Stock') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'In Stock',
  `notes` text COLLATE utf8mb4_unicode_ci,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `item_code` (`item_code`),
  KEY `idx_store_status` (`status`),
  KEY `idx_store_category` (`category`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `system_settings`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `system_settings` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `setting_key` varchar(100) COLLATE utf8mb4_unicode_ci NOT NULL,
  `category` enum('General','Security','Notifications','Integrations','Appearance') COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'General',
  `setting_label` varchar(150) COLLATE utf8mb4_unicode_ci NOT NULL,
  `setting_value` text COLLATE utf8mb4_unicode_ci,
  `updated_by` varchar(120) COLLATE utf8mb4_unicode_ci NOT NULL DEFAULT 'admin',
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `setting_key` (`setting_key`),
  KEY `idx_sys_category` (`category`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `user_project_assignments`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `user_project_assignments` (
  `id` int NOT NULL AUTO_INCREMENT,
  `user_id` int NOT NULL,
  `project_id` int NOT NULL,
  `assigned_at` datetime NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_user_project` (`user_id`,`project_id`),
  KEY `idx_upa_user` (`user_id`),
  KEY `idx_upa_project` (`project_id`),
  CONSTRAINT `fk_upa_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

--
-- Table structure for table `users`
--

/*!40101 SET @saved_cs_client     = @@character_set_client */;
/*!50503 SET character_set_client = utf8mb4 */;
CREATE TABLE `users` (
  `id` int NOT NULL AUTO_INCREMENT,
  `full_name` varchar(100) NOT NULL,
  `email` varchar(120) NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `role` varchar(100) NOT NULL DEFAULT 'Site Engineer',
  `is_active` tinyint(1) NOT NULL DEFAULT '1',
  `created_at` timestamp NULL DEFAULT CURRENT_TIMESTAMP,
  `must_change_password` tinyint(1) NOT NULL DEFAULT '1',
  `phone` varchar(30) DEFAULT NULL,
  `address` varchar(255) DEFAULT NULL,
  `emergency_contact` varchar(100) DEFAULT NULL,
  `profile_completed_at` datetime DEFAULT NULL,
  `employee_id` int DEFAULT NULL,
  `department` varchar(100) DEFAULT NULL,
  `designation` varchar(100) DEFAULT NULL,
  `account_status` enum('Active','Inactive','Locked') NOT NULL DEFAULT 'Active',
  `failed_login_attempts` int NOT NULL DEFAULT '0',
  `locked_until` datetime DEFAULT NULL,
  `last_login_at` datetime DEFAULT NULL,
  `must_set_password` tinyint(1) NOT NULL DEFAULT '0',
  `session_version` int unsigned NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  UNIQUE KEY `email` (`email`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
/*!40101 SET character_set_client = @saved_cs_client */;

/*!40103 SET TIME_ZONE=@OLD_TIME_ZONE */;

/*!40101 SET SQL_MODE=@OLD_SQL_MODE */;
/*!40014 SET FOREIGN_KEY_CHECKS=@OLD_FOREIGN_KEY_CHECKS */;
/*!40014 SET UNIQUE_CHECKS=@OLD_UNIQUE_CHECKS */;
/*!40101 SET CHARACTER_SET_CLIENT=@OLD_CHARACTER_SET_CLIENT */;
/*!40101 SET CHARACTER_SET_RESULTS=@OLD_CHARACTER_SET_RESULTS */;
/*!40101 SET COLLATION_CONNECTION=@OLD_COLLATION_CONNECTION */;
/*!40111 SET SQL_NOTES=@OLD_SQL_NOTES */;

-- Procurement lifecycle tables; see migration 0008 for upgrade path.

CREATE TABLE ops_procurement_rfqs (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    rfq_no VARCHAR(40) NOT NULL,
    material_request_id INT UNSIGNED NOT NULL,
    project_code VARCHAR(40) NOT NULL,
    status ENUM('Issued', 'Awarded', 'Cancelled') NOT NULL DEFAULT 'Issued',
    quote_due_date DATE DEFAULT NULL,
    issued_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    awarded_at DATETIME DEFAULT NULL,
    created_by VARCHAR(120) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_rfq_no (rfq_no),
    UNIQUE KEY uq_ops_rfq_material_request (material_request_id),
    KEY idx_ops_rfq_project_status (project_code, status),
    CONSTRAINT fk_ops_rfq_material_request
        FOREIGN KEY (material_request_id) REFERENCES ops_material_requests(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_rfq_no_nonempty CHECK (CHAR_LENGTH(TRIM(rfq_no)) > 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE ops_supplier_quotations (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    rfq_id INT UNSIGNED NOT NULL,
    supplier_id INT DEFAULT NULL,
    supplier_name VARCHAR(150) NOT NULL,
    quote_no VARCHAR(60) NOT NULL,
    quoted_qty DECIMAL(12,2) NOT NULL,
    unit_price DECIMAL(15,2) NOT NULL,
    tax_percent DECIMAL(5,2) NOT NULL DEFAULT 0.00,
    delivery_days SMALLINT UNSIGNED NOT NULL DEFAULT 0,
    valid_until DATE NOT NULL,
    payment_terms VARCHAR(120) DEFAULT NULL,
    notes TEXT,
    status ENUM('Submitted', 'Selected', 'Not Selected') NOT NULL DEFAULT 'Submitted',
    submitted_by VARCHAR(120) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_supplier_quote_no (quote_no),
    KEY idx_ops_supplier_quote_rfq_status (rfq_id, status),
    KEY idx_ops_supplier_quote_supplier (supplier_id),
    CONSTRAINT fk_ops_supplier_quote_rfq
        FOREIGN KEY (rfq_id) REFERENCES ops_procurement_rfqs(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_supplier_quote_supplier
        FOREIGN KEY (supplier_id) REFERENCES contractors_suppliers(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_supplier_quote_qty CHECK (quoted_qty > 0),
    CONSTRAINT chk_ops_supplier_quote_price CHECK (unit_price >= 0),
    CONSTRAINT chk_ops_supplier_quote_tax CHECK (tax_percent >= 0 AND tax_percent <= 100)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE ops_purchase_orders (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    po_no VARCHAR(40) NOT NULL,
    rfq_id INT UNSIGNED NOT NULL,
    material_request_id INT UNSIGNED NOT NULL,
    project_code VARCHAR(40) NOT NULL,
    supplier_id INT DEFAULT NULL,
    supplier_name VARCHAR(150) NOT NULL,
    status ENUM('Approved', 'Partially Received', 'Received', 'Cancelled') NOT NULL DEFAULT 'Approved',
    subtotal DECIMAL(15,2) NOT NULL,
    tax_amount DECIMAL(15,2) NOT NULL DEFAULT 0.00,
    total_amount DECIMAL(15,2) NOT NULL,
    ordered_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_by VARCHAR(120) DEFAULT NULL,
    created_by VARCHAR(120) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_po_no (po_no),
    UNIQUE KEY uq_ops_po_rfq (rfq_id),
    UNIQUE KEY uq_ops_po_material_request (material_request_id),
    KEY idx_ops_po_project_status (project_code, status),
    CONSTRAINT fk_ops_po_rfq
        FOREIGN KEY (rfq_id) REFERENCES ops_procurement_rfqs(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_po_material_request
        FOREIGN KEY (material_request_id) REFERENCES ops_material_requests(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_po_supplier
        FOREIGN KEY (supplier_id) REFERENCES contractors_suppliers(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_po_amounts CHECK (subtotal >= 0 AND tax_amount >= 0 AND total_amount >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE ops_purchase_order_items (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    po_id INT UNSIGNED NOT NULL,
    material_request_id INT UNSIGNED NOT NULL,
    item_name VARCHAR(200) NOT NULL,
    unit VARCHAR(24) NOT NULL DEFAULT 'Nos',
    ordered_qty DECIMAL(12,2) NOT NULL,
    received_qty DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    unit_price DECIMAL(15,2) NOT NULL,
    tax_percent DECIMAL(5,2) NOT NULL DEFAULT 0.00,
    line_subtotal DECIMAL(15,2) NOT NULL,
    line_tax DECIMAL(15,2) NOT NULL DEFAULT 0.00,
    line_total DECIMAL(15,2) NOT NULL,
    inventory_item_id INT UNSIGNED DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_po_item_material_request (material_request_id),
    KEY idx_ops_po_item_po (po_id),
    CONSTRAINT fk_ops_po_item_po
        FOREIGN KEY (po_id) REFERENCES ops_purchase_orders(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_po_item_material_request
        FOREIGN KEY (material_request_id) REFERENCES ops_material_requests(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_po_item_inventory
        FOREIGN KEY (inventory_item_id) REFERENCES ops_inventory_items(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_po_item_qty CHECK (ordered_qty > 0 AND received_qty >= 0 AND received_qty <= ordered_qty),
    CONSTRAINT chk_ops_po_item_amounts CHECK (unit_price >= 0 AND line_subtotal >= 0 AND line_tax >= 0 AND line_total >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE ops_goods_receipts (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    grn_no VARCHAR(40) NOT NULL,
    po_id INT UNSIGNED NOT NULL,
    project_code VARCHAR(40) NOT NULL,
    delivery_note VARCHAR(80) DEFAULT NULL,
    status ENUM('Accepted', 'Partially Accepted', 'Rejected') NOT NULL,
    received_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    received_by VARCHAR(120) DEFAULT NULL,
    notes TEXT,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_grn_no (grn_no),
    KEY idx_ops_grn_po (po_id),
    KEY idx_ops_grn_project_date (project_code, received_at),
    CONSTRAINT fk_ops_grn_po
        FOREIGN KEY (po_id) REFERENCES ops_purchase_orders(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE ops_goods_receipt_items (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    receipt_id INT UNSIGNED NOT NULL,
    po_item_id INT UNSIGNED NOT NULL,
    quantity_received DECIMAL(12,2) NOT NULL,
    quantity_accepted DECIMAL(12,2) NOT NULL,
    quantity_rejected DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    notes VARCHAR(255) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_grn_po_item (receipt_id, po_item_id),
    KEY idx_ops_grn_item_po_item (po_item_id),
    CONSTRAINT fk_ops_grn_item_receipt
        FOREIGN KEY (receipt_id) REFERENCES ops_goods_receipts(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_grn_item_po_item
        FOREIGN KEY (po_item_id) REFERENCES ops_purchase_order_items(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_grn_item_qty CHECK (
        quantity_received > 0
        AND quantity_accepted >= 0
        AND quantity_rejected >= 0
        AND quantity_accepted + quantity_rejected = quantity_received
    )
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- Supplier invoice to finance ledger reconciliation.

CREATE TABLE ops_supplier_invoices (
    id INT UNSIGNED NOT NULL AUTO_INCREMENT,
    supplier_invoice_no VARCHAR(60) NOT NULL,
    purchase_order_id INT UNSIGNED NOT NULL,
    project_code VARCHAR(40) NOT NULL,
    supplier_id INT DEFAULT NULL,
    supplier_name VARCHAR(150) NOT NULL,
    invoice_date DATE NOT NULL,
    due_date DATE DEFAULT NULL,
    invoice_amount DECIMAL(15,2) NOT NULL,
    status ENUM('Matched', 'Paid') NOT NULL DEFAULT 'Matched',
    finance_transaction_id INT UNSIGNED NOT NULL,
    matched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    paid_at DATETIME DEFAULT NULL,
    notes TEXT,
    created_by VARCHAR(120) DEFAULT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_ops_supplier_invoice_no (supplier_invoice_no),
    UNIQUE KEY uq_ops_supplier_invoice_po (purchase_order_id),
    UNIQUE KEY uq_ops_supplier_invoice_finance (finance_transaction_id),
    KEY idx_ops_supplier_invoice_project_status (project_code, status),
    CONSTRAINT fk_ops_supplier_invoice_po
        FOREIGN KEY (purchase_order_id) REFERENCES ops_purchase_orders(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_supplier_invoice_supplier
        FOREIGN KEY (supplier_id) REFERENCES contractors_suppliers(id) ON DELETE RESTRICT,
    CONSTRAINT fk_ops_supplier_invoice_finance
        FOREIGN KEY (finance_transaction_id) REFERENCES finance_transactions(id) ON DELETE RESTRICT,
    CONSTRAINT chk_ops_supplier_invoice_amount CHECK (invoice_amount > 0),
    CONSTRAINT chk_ops_supplier_invoice_dates CHECK (due_date IS NULL OR due_date >= invoice_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;


-- Applied migration history; the CLI creates/maintains this table as well.
CREATE TABLE `schema_migrations` (
  `version` varchar(40) NOT NULL,
  `migration_name` varchar(180) NOT NULL,
  `checksum` char(64) NOT NULL,
  `applied_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

-- Hierarchical work breakdown structure. Existing schedules remain valid;
-- new tasks can be assigned to a leaf WBS node and carry a relative weight.
CREATE TABLE `ops_wbs_nodes` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `project_code` varchar(40) NOT NULL,
  `wbs_code` varchar(40) NOT NULL,
  `node_name` varchar(200) NOT NULL,
  `parent_id` int unsigned DEFAULT NULL,
  `weight_percent` decimal(5,2) NOT NULL DEFAULT '100.00',
  `sort_order` int NOT NULL DEFAULT '0',
  `description` text,
  `created_by` varchar(120) DEFAULT NULL,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_ops_wbs_project_code` (`project_code`,`wbs_code`),
  KEY `idx_ops_wbs_parent` (`project_code`,`parent_id`,`sort_order`),
  KEY `idx_ops_wbs_parent_project` (`parent_id`,`project_code`),
  UNIQUE KEY `uq_ops_wbs_id_project` (`id`,`project_code`),
  CONSTRAINT `fk_ops_wbs_parent` FOREIGN KEY (`parent_id`,`project_code`) REFERENCES `ops_wbs_nodes` (`id`,`project_code`) ON DELETE RESTRICT,
  CONSTRAINT `chk_ops_wbs_weight` CHECK ((`weight_percent` > 0) and (`weight_percent` <= 100))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

ALTER TABLE `ops_schedule_tasks`
  ADD COLUMN `wbs_node_id` int unsigned DEFAULT NULL,
  ADD COLUMN `weight_percent` decimal(5,2) NOT NULL DEFAULT '100.00',
  ADD COLUMN `predecessor_task_id` int unsigned DEFAULT NULL,
  ADD KEY `idx_ops_schedule_wbs_node` (`wbs_node_id`),
  ADD KEY `idx_ops_schedule_predecessor` (`predecessor_task_id`),
  ADD KEY `idx_ops_schedule_wbs_project` (`wbs_node_id`,`project_code`),
  ADD KEY `idx_ops_schedule_predecessor_project` (`predecessor_task_id`,`project_code`),
  ADD UNIQUE KEY `uq_ops_schedule_id_project` (`id`,`project_code`);

ALTER TABLE `ops_schedule_tasks`
  ADD CONSTRAINT `fk_ops_schedule_wbs_node`
  FOREIGN KEY (`wbs_node_id`,`project_code`)
  REFERENCES `ops_wbs_nodes` (`id`,`project_code`) ON DELETE RESTRICT;

ALTER TABLE `ops_schedule_tasks`
  ADD CONSTRAINT `fk_ops_schedule_predecessor`
  FOREIGN KEY (`predecessor_task_id`,`project_code`)
  REFERENCES `ops_schedule_tasks` (`id`,`project_code`) ON DELETE RESTRICT;

