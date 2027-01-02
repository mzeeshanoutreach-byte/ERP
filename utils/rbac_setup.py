from db import get_db_connection

# 21 ERP modules -> module-specific action keys
MODULE_PERMISSIONS = {
    "User Management": ["view", "create", "edit", "delete"],
    "Role & Permission Management": ["view", "create", "edit", "delete", "assign"],
    "Employee Management": ["view", "create", "edit", "delete", "export"],
    "Department Management": ["view", "create", "edit", "delete"],
    "Client & Consultant Management": ["view", "create", "edit", "delete", "export"],
    "Contractor & Supplier Management": ["view", "create", "edit", "delete", "export"],
    "Project Management": ["view", "create", "edit", "delete", "approve", "export"],
    "Operations Workspace": ["view"],
    "Contract Management": ["view", "create", "edit", "delete", "approve", "export"],
    "WBS Management": ["view", "create", "edit", "delete", "export"],
    "Schedule Management": ["view", "create", "edit", "approve", "export"],
    "Progress Management": ["view", "create", "edit", "approve", "export"],
    "Procurement Management": ["view", "create", "edit", "delete", "approve", "export", "invoice_match"],
    "Inventory & Store Management": ["view", "create", "edit", "approve", "export"],
    "Quality & Safety Management": ["view", "create", "edit", "approve", "export"],
    "Financial Management": ["view", "create", "view_reports", "approve", "export"],
    "Accounts & Billing": ["view", "create", "edit", "approve", "export"],
    "Project Documents": ["view", "upload", "edit", "delete", "approve"],
    "Primavera P6 Import/Export": ["view", "import", "export"],
    "Reports & Analytics": ["view", "export"],
    "Notifications": ["view", "manage"],
    "Audit Logs": ["view", "export"],
    "System Settings": ["view", "edit"],
}

MODULE_SLUGS = {
    "User Management": "users",
    "Role & Permission Management": "roles",
    "Employee Management": "employees",
    "Department Management": "departments",
    "Client & Consultant Management": "clients",
    "Contractor & Supplier Management": "vendors",
    "Project Management": "projects",
    "Operations Workspace": "operations",
    "Contract Management": "contracts",
    "WBS Management": "wbs",
    "Schedule Management": "schedules",
    "Progress Management": "progress",
    "Procurement Management": "procurement",
    "Inventory & Store Management": "inventory",
    "Quality & Safety Management": "quality",
    "Financial Management": "finance",
    "Accounts & Billing": "accounts",
    "Project Documents": "documents",
    "Primavera P6 Import/Export": "p6",
    "Reports & Analytics": "reports",
    "Notifications": "notifications",
    "Audit Logs": "audit",
    "System Settings": "settings",
}

DEFAULT_ROLES = [
    ("System Administrator", "Full system administration and RBAC control."),
    ("Managing Director", "Executive oversight, approvals, and reporting."),
    ("Project Manager", "Project delivery, schedules, contracts, and team coordination."),
    ("Planning Engineer", "WBS, schedules, progress tracking, and Primavera P6."),
    ("Site Engineer", "Daily site progress, documents, and store requests."),
    ("Contracts Manager", "Contract administration, commercial changes, approvals and reporting."),
    ("QA/QC & HSE Officer", "Quality inspections, safety observations and corrective actions."),
    ("Procurement Officer", "Vendors, procurement workflows, and purchase approvals."),
    ("Store Officer", "Inventory, stock movements, and store issuance."),
    ("Finance Officer", "Financial oversight, approvals, and exports."),
    ("Accounts Officer", "Billing, invoices, and accounting records."),
    ("HR/Admin", "Employees, departments, users, and notifications."),
    ("Accountant", "Accounting records, billing and financial reporting."),
    ("Executive", "Read-only business oversight and reporting."),
    ("Client/Consultant", "Restricted read-only project and document visibility."),
]

# Least-privilege role templates: ("ALL",) ya list of (module_name, actions)
ROLE_TEMPLATES = {
    "System Administrator": ("ALL",),
    "Managing Director": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view", "approve", "export"]),
        ("Contract Management", ["view", "approve", "export"]),
        ("Schedule Management", ["view", "export"]),
        ("Progress Management", ["view", "export"]),
        ("Procurement Management", ["view", "approve", "export"]),
        ("Inventory & Store Management", ["view"]),
        ("Quality & Safety Management", ["view", "approve"]),
        ("Financial Management", ["view", "view_reports", "approve", "export"]),
        ("Accounts & Billing", ["view", "export"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Audit Logs", ["view", "export"]),
        ("Notifications", ["view"]),
    ],
    "Project Manager": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view", "create", "edit", "approve", "export"]),
        ("Contract Management", ["view", "create", "edit", "approve", "export"]),
        ("Procurement Management", ["view", "create", "approve"]),
        ("Inventory & Store Management", ["view", "create", "edit"]),
        ("Quality & Safety Management", ["view", "create", "edit"]),
        ("WBS Management", ["view", "create", "edit", "delete", "export"]),
        ("Schedule Management", ["view", "create", "edit", "approve", "export"]),
        ("Progress Management", ["view", "create", "edit", "approve", "export"]),
        ("Project Documents", ["view", "upload", "edit", "approve"]),
        ("Primavera P6 Import/Export", ["view", "import", "export"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Notifications", ["view", "manage"]),
    ],
    "Planning Engineer": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view"]),
        ("WBS Management", ["view", "create", "edit", "delete", "export"]),
        ("Schedule Management", ["view", "create", "edit", "export"]),
        ("Progress Management", ["view", "create", "edit", "export"]),
        ("Primavera P6 Import/Export", ["view", "import", "export"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Notifications", ["view"]),
    ],
    "Site Engineer": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view"]),
        ("WBS Management", ["view"]),
        ("Schedule Management", ["view"]),
        ("Progress Management", ["view", "create", "edit"]),
        ("Procurement Management", ["create"]),
        ("Inventory & Store Management", ["view", "create"]),
        ("Quality & Safety Management", ["view", "create", "edit"]),
        ("Project Documents", ["view", "upload"]),
        ("Notifications", ["view"]),
    ],
    "Contracts Manager": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view"]),
        ("Contract Management", ["view", "create", "edit", "delete", "approve", "export"]),
        ("Project Documents", ["view", "upload"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Notifications", ["view"]),
    ],
    "Procurement Officer": [
        ("Operations Workspace", ["view"]),
        ("Procurement Management", ["view", "create", "edit", "approve", "invoice_match", "export"]),
        ("Project Management", ["view"]),
        ("Contractor & Supplier Management", ["view", "create", "edit", "export"]),
        ("Procurement Management", ["view", "create", "edit", "approve", "export"]),
        ("Inventory & Store Management", ["view"]),
        ("Project Documents", ["view", "upload"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Notifications", ["view"]),
    ],
    "Store Officer": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view"]),
        ("Contractor & Supplier Management", ["view"]),
        ("Inventory & Store Management", ["view", "create", "edit", "approve", "export"]),
        ("Procurement Management", ["view"]),
        ("Project Documents", ["view", "upload"]),
        ("Notifications", ["view"]),
    ],
    "QA/QC & HSE Officer": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view"]),
        ("Quality & Safety Management", ["view", "create", "edit", "approve", "export"]),
        ("Project Documents", ["view", "upload"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Notifications", ["view"]),
    ],
    "Finance Officer": [
        ("Financial Management", ["view", "create", "view_reports", "approve", "export"]),
        ("Accounts & Billing", ["view", "export"]),
        ("Contract Management", ["view", "export"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Audit Logs", ["view"]),
        ("Notifications", ["view"]),
    ],
    "Accounts Officer": [
        ("Accounts & Billing", ["view", "create", "edit", "export"]),
        ("Financial Management", ["view", "view_reports"]),
        ("Client & Consultant Management", ["view"]),
        ("Contractor & Supplier Management", ["view"]),
        ("Notifications", ["view"]),
    ],
    "HR/Admin": [
        ("User Management", ["view"]),
        ("Employee Management", ["view", "create", "edit", "delete", "export"]),
        ("Department Management", ["view", "create", "edit"]),
        ("Notifications", ["view", "manage"]),
        ("Reports & Analytics", ["view", "export"]),
    ],
    "Accountant": [
        ("Accounts & Billing", ["view", "create", "edit", "export"]),
        ("Financial Management", ["view", "view_reports"]),
        ("Client & Consultant Management", ["view"]),
        ("Contractor & Supplier Management", ["view"]),
        ("Notifications", ["view"]),
    ],
    "Executive": [
        ("Operations Workspace", ["view"]),
        ("Project Management", ["view"]),
        ("Progress Management", ["view"]),
        ("Financial Management", ["view_reports"]),
        ("Accounts & Billing", ["view"]),
        ("Reports & Analytics", ["view", "export"]),
        ("Notifications", ["view"]),
    ],
    "Client/Consultant": [
        ("Project Management", ["view"]),
        ("Progress Management", ["view"]),
        ("Project Documents", ["view"]),
        ("Reports & Analytics", ["view"]),
        ("Notifications", ["view"]),
    ],
}


def seed_rbac(apply_default_role_templates: bool = True):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)

        # 1. Seed permissions (idempotent)
        perm_key_to_id = {}
        for module_name, actions in MODULE_PERMISSIONS.items():
            slug = MODULE_SLUGS[module_name]
            for action in actions:
                perm_key = f"{slug}.{action}"
                description = f"{action.replace('_', ' ').title()} access for {module_name}"
                cursor.execute(
                    """
                    INSERT IGNORE INTO permissions (perm_key, module_name, description)
                    VALUES (%s, %s, %s)
                    """,
                    (perm_key, module_name, description),
                )
        conn.commit()

        cursor.execute("SELECT id, perm_key FROM permissions")
        for row in cursor.fetchall():
            perm_key_to_id[row["perm_key"]] = int(row["id"])

        # 2. Seed default roles (idempotent, preserve existing)
        for role_name, description in DEFAULT_ROLES:
            cursor.execute(
                """
                INSERT IGNORE INTO roles (role_name, description, is_system_role)
                VALUES (%s, %s, 1)
                """,
                (role_name, description),
            )
            cursor.execute(
                """
                UPDATE roles
                SET is_system_role = 1,
                    description = COALESCE(NULLIF(description, ''), %s)
                WHERE role_name = %s
                """,
                (description, role_name),
            )
        conn.commit()

        cursor.execute("SELECT id, role_name FROM roles")
        role_name_to_id = {row["role_name"]: int(row["id"]) for row in cursor.fetchall()}

        # 3. Seed default role_permissions only if role currently has 0 permissions
        if apply_default_role_templates:
            all_perm_ids = list(perm_key_to_id.values())
            for role_name, template in ROLE_TEMPLATES.items():
                role_id = role_name_to_id.get(role_name)
                if not role_id:
                    continue

                cursor.execute(
                    "SELECT COUNT(*) AS cnt FROM role_permissions WHERE role_id = %s",
                    (role_id,),
                )
                existing_cnt = int((cursor.fetchone() or {}).get("cnt", 0))
                if existing_cnt > 0:
                    continue

                if template == ("ALL",):
                    target_perm_ids = all_perm_ids
                else:
                    target_perm_ids = []
                    for module_name, actions in template:
                        slug = MODULE_SLUGS[module_name]
                        for action in actions:
                            pid = perm_key_to_id.get(f"{slug}.{action}")
                            if pid:
                                target_perm_ids.append(pid)

                for pid in sorted(set(target_perm_ids)):
                    cursor.execute(
                        """
                        INSERT IGNORE INTO role_permissions (role_id, permission_id)
                        VALUES (%s, %s)
                        """,
                        (role_id, pid),
                    )
            conn.commit()

        return {
            "permissions_total": len(perm_key_to_id),
            "roles_total": len(role_name_to_id),
        }
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


if __name__ == "__main__":
    summary = seed_rbac(apply_default_role_templates=True)
    print("RBAC seed complete:", summary)
