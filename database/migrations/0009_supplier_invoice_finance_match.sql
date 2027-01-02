-- Match supplier invoices to fully accepted purchase orders and post a pending
-- expense into the finance ledger. Finance clearance remains a separate action.

INSERT IGNORE INTO permissions (perm_key, module_name, description)
VALUES (
    'procurement.invoice_match',
    'Procurement Management',
    'Three-way match a supplier invoice to an accepted purchase order and post a pending finance expense'
);

INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
FROM roles r
JOIN permissions p ON p.perm_key = 'procurement.invoice_match'
WHERE r.role_name = 'Procurement Officer';

CREATE TABLE IF NOT EXISTS ops_supplier_invoices (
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
