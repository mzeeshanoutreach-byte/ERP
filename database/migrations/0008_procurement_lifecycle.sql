-- Extend material request lifecycle and add supplier sourcing, purchase orders and
-- goods receipt records. Existing records and old PO references are retained.
-- All tables are project-scoped; accepted receipts post to the inventory movement ledger.

ALTER TABLE ops_material_requests
    MODIFY COLUMN status ENUM(
        'Pending', 'Approved', 'RFQ Issued', 'PO Issued',
        'Partially Received', 'Received', 'Rejected'
    ) NOT NULL DEFAULT 'Pending';

CREATE TABLE IF NOT EXISTS ops_procurement_rfqs (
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

CREATE TABLE IF NOT EXISTS ops_supplier_quotations (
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

CREATE TABLE IF NOT EXISTS ops_purchase_orders (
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

CREATE TABLE IF NOT EXISTS ops_purchase_order_items (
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

CREATE TABLE IF NOT EXISTS ops_goods_receipts (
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

CREATE TABLE IF NOT EXISTS ops_goods_receipt_items (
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
