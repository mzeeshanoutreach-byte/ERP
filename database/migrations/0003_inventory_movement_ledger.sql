-- Inventory movement ledger for operational stock balances.
-- Back up the database before applying. This additive migration is safe to re-run.
-- Existing on-hand quantities are preserved as opening movement records.

CREATE TABLE IF NOT EXISTS ops_inventory_movements (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  item_id INT UNSIGNED NOT NULL,
  project_code VARCHAR(40) NOT NULL,
  movement_type ENUM('Opening','Receipt','Issue','Adjustment','Return') NOT NULL,
  quantity DECIMAL(12,2) NOT NULL,
  quantity_before DECIMAL(12,2) NOT NULL,
  quantity_after DECIMAL(12,2) NOT NULL,
  reference_no VARCHAR(80) DEFAULT NULL,
  reason VARCHAR(255) NOT NULL,
  actor_user_id INT DEFAULT NULL,
  created_by VARCHAR(120) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_ops_inv_movements_item_created (item_id, created_at, id),
  KEY idx_ops_inv_movements_project_created (project_code, created_at),
  CONSTRAINT fk_ops_inv_movement_item
    FOREIGN KEY (item_id) REFERENCES ops_inventory_items (id) ON DELETE RESTRICT,
  CONSTRAINT fk_ops_inv_movement_actor
    FOREIGN KEY (actor_user_id) REFERENCES users (id) ON DELETE SET NULL,
  CONSTRAINT chk_ops_inv_movement_qty CHECK (quantity > 0),
  CONSTRAINT chk_ops_inv_movement_before CHECK (quantity_before >= 0),
  CONSTRAINT chk_ops_inv_movement_after CHECK (quantity_after >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

INSERT INTO ops_inventory_movements
    (item_id, project_code, movement_type, quantity, quantity_before,
     quantity_after, reference_no, reason, actor_user_id, created_by)
SELECT i.id, i.project_code, 'Opening', i.stock_qty, 0, i.stock_qty,
       NULL, 'Opening balance carried forward during inventory-ledger migration',
       NULL, COALESCE(NULLIF(i.updated_by, ''), 'Migration')
FROM ops_inventory_items i
WHERE i.stock_qty > 0
  AND NOT EXISTS (
      SELECT 1 FROM ops_inventory_movements m WHERE m.item_id = i.id
  );
