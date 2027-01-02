from datetime import date, datetime
import math
import re
from decimal import Decimal, InvalidOperation
from functools import wraps
from flask import (
    abort,
    Blueprint,
    current_app,
    render_template,
    request,
    jsonify,
    session,
    flash,
    redirect,
    url_for,
)

from routes.admin_routes import (
    get_db_connection,
    get_company_settings,
    login_required,
)
from utils.ops_access_guard import get_allowed_projects, module_required
from werkzeug.exceptions import HTTPException

ops_overview_bp = Blueprint("ops_overview", __name__, url_prefix="/operations")

ADMIN_ROLES = {
    "super admin",
    "admin",
    "administrator",
    "system administrator",
    "managing director",
    "md",
}

OPS_ONLY_ROLES = {
    "project manager",
    "operations manager",
    "site engineer",
    "planning engineer",
    "procurement officer",
    "store officer",
    "quality engineer",
    "safety officer",
    "qa/hse",
    "hse",
    "quality",
}

ALLOWED_OPS_ROLES = ADMIN_ROLES | OPS_ONLY_ROLES


def _normalize_role():
    role_raw = (
        session.get("role")
        or session.get("role_name")
        or session.get("user_role")
        or ""
    )
    return " ".join(str(role_raw).lower().replace("_", " ").replace("-", " ").split())


def is_ops_only_user():
    return _normalize_role() in OPS_ONLY_ROLES


def ops_access_required(fn):
    """Authentication gate; module/action authorization lives in module_required.

    Do not maintain a second hard-coded role allow-list here: custom roles must
    be able to reach only the modules/actions granted to them in MySQL.
    """
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            if request.path.startswith("/operations/api/") or request.is_json:
                return jsonify({"ok": False, "error": "Authentication required."}), 401
            return redirect(url_for("auth.login"))
        return fn(*args, **kwargs)

    return wrapper


def _write_ops_audit(cursor, action, module_name, target_record="", details=""):
    """Insert the audit event on the same connection as the business change."""
    cursor.execute(
        """
        INSERT INTO audit_logs (
            actor_user_id, action, module_name, target_record, details, ip_address
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (
            session.get("user_id"),
            str(action or "")[:120],
            str(module_name or "Operations")[:60],
            str(target_record or "")[:120],
            str(details or ""),
            (request.remote_addr or "")[:64],
        ),
    )


def _derive_schedule_status(actual_pct, due_date):
    """Derive status from actual progress and the contractual due date."""
    if isinstance(due_date, datetime):
        due_date = due_date.date()
    elif isinstance(due_date, str):
        due_date = datetime.strptime(due_date, "%Y-%m-%d").date()
    if float(actual_pct) >= 100:
        return "Completed"
    if due_date < date.today():
        return "Delayed"
    if float(actual_pct) <= 0:
        return "Not Started"
    return "In Progress"


def _inventory_decimal(raw_value, default="0"):
    """Parse a quantity exactly as DECIMAL(12,2), without binary float rounding."""
    try:
        value = Decimal(str(default if raw_value is None or raw_value == "" else raw_value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Quantity must be a valid number with no more than two decimal places.")
    if not value.is_finite() or value < 0 or value > Decimal("9999999999.99"):
        raise ValueError("Quantity must be finite, non-negative and within the supported range.")
    try:
        rounded = value.quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError("Quantity must fit the supported two-decimal-place format.")
    if value != rounded:
        raise ValueError("Quantity must use no more than two decimal places.")
    return rounded


def _parse_percentage(raw_value, default="0", minimum="0", maximum="100"):
    """Parse an exact DECIMAL(5,2) percentage without silently rounding input."""
    try:
        value = Decimal(str(default if raw_value is None or raw_value == "" else raw_value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Percentage must be a valid number with up to two decimal places.")
    if not value.is_finite() or value < Decimal(str(minimum)) or value > Decimal(str(maximum)):
        raise ValueError("Percentage must be within the permitted range.")
    try:
        rounded = value.quantize(Decimal("0.01"))
    except InvalidOperation:
        raise ValueError("Percentage is outside the supported precision.")
    if value != rounded:
        raise ValueError("Percentage must use no more than two decimal places.")
    return rounded


def _parse_date_or_default(raw_val, default_val):
    val = (raw_val or "").strip()
    try:
        datetime.strptime(val, "%Y-%m-%d")
        return val
    except ValueError:
        return default_val


def _project_scope(cursor, selected_project="ALL"):
    """Resolve project access from the authenticated user, never from a client list."""
    projects, is_global = get_allowed_projects(cursor)
    allowed_codes = sorted({
        str(project.get("project_code") or "").strip()
        for project in projects
        if project.get("project_code")
    })
    if selected_project and selected_project != "ALL":
        if selected_project not in allowed_codes:
            abort(403)
        allowed_codes = [selected_project]
    return projects, allowed_codes, is_global


def _require_project_code(cursor, project_code):
    code = str(project_code or "").strip()
    if not code:
        abort(400, description="A project must be selected.")
    _, allowed_codes, _ = _project_scope(cursor)
    if code not in allowed_codes:
        abort(403)
    return code


def _require_record_project(cursor, record_kind, record_id):
    """Resolve record ownership using a fixed set of trusted SQL statements."""
    queries = {
        "contract": "SELECT project_code FROM ops_contracts WHERE id = %s",
        "variation_order": (
            "SELECT c.project_code FROM ops_variation_orders vo "
            "JOIN ops_contracts c ON c.id = vo.contract_id WHERE vo.id = %s"
        ),
        "schedule_task": "SELECT project_code FROM ops_schedule_tasks WHERE id = %s",
        "material_request": "SELECT project_code FROM ops_material_requests WHERE id = %s",
        "inventory_item": "SELECT project_code FROM ops_inventory_items WHERE id = %s",
        "quality_safety_log": "SELECT project_code FROM ops_quality_safety_logs WHERE id = %s",
        "wbs_node": "SELECT project_code FROM ops_wbs_nodes WHERE id = %s",
        "purchase_order": "SELECT project_code FROM ops_purchase_orders WHERE id = %s",
    }
    query = queries.get(record_kind)
    if query is None:
        raise ValueError("Unsupported record scope type.")
    cursor.execute(query, (record_id,))
    record = cursor.fetchone()
    if not record:
        abort(404, description="Record not found.")
    project_code = record.get("project_code") if isinstance(record, dict) else record[0]
    _require_project_code(cursor, project_code)
    return project_code


def _project_filter_sql(project_codes, column="project_code"):
    if not project_codes:
        return "1 = 0", ()
    placeholders = ", ".join(["%s"] * len(project_codes))
    return f"{column} IN ({placeholders})", tuple(project_codes)


def _weighted_progress_by_project(cursor, project_codes):
    """Calculate project progress from the project -> WBS -> task weight tree.

    Root weights are percentages of the project. Child-node weights are
    percentages of their parent. Task weights are percentages of their leaf
    WBS node. Unallocated percentages intentionally contribute zero until
    the baseline is completed; no progress is fabricated for empty packages.
    """
    codes = sorted({str(code).strip() for code in (project_codes or []) if code})
    if not codes:
        return {}

    placeholders = ",".join(["%s"] * len(codes))
    cursor.execute(
        f"""
        SELECT id, project_code, parent_id, weight_percent
        FROM ops_wbs_nodes
        WHERE project_code IN ({placeholders})
        ORDER BY project_code, parent_id, sort_order, id
        """,
        tuple(codes),
    )
    nodes = cursor.fetchall() or []
    if not nodes:
        return {}

    cursor.execute(
        f"""
        SELECT project_code, wbs_node_id, weight_percent, planned_pct, actual_pct
        FROM ops_schedule_tasks
        WHERE project_code IN ({placeholders}) AND wbs_node_id IS NOT NULL
        ORDER BY project_code, wbs_node_id, id
        """,
        tuple(codes),
    )
    tasks = cursor.fetchall() or []

    children = {}
    tasks_by_node = {}
    for node in nodes:
        children.setdefault((node["project_code"], node.get("parent_id")), []).append(node)
    for task in tasks:
        tasks_by_node.setdefault((task["project_code"], int(task["wbs_node_id"])), []).append(task)

    def weight_of(row):
        try:
            value = float(row.get("weight_percent") or 0)
        except (TypeError, ValueError):
            return 0.0
        return value if math.isfinite(value) and 0 <= value <= 100 else 0.0

    def bounded_percent(value):
        try:
            value = float(value or 0)
        except (TypeError, ValueError):
            return 0.0
        return min(100.0, max(0.0, value)) if math.isfinite(value) else 0.0

    def evaluate_node(project_code, node, ancestry):
        node_id = int(node["id"])
        if node_id in ancestry:
            # Defensive cycle handling; the API prevents cycles by only
            # allowing a child code one level below an existing parent.
            return 0.0, 0.0
        next_ancestry = ancestry | {node_id}
        descendants = children.get((project_code, node_id), [])
        if descendants:
            planned = actual = 0.0
            for child in descendants:
                share = weight_of(child) / 100.0
                child_planned, child_actual = evaluate_node(project_code, child, next_ancestry)
                planned += share * child_planned
                actual += share * child_actual
            return planned, actual

        leaf_tasks = tasks_by_node.get((project_code, node_id), [])
        planned = actual = 0.0
        for task in leaf_tasks:
            share = weight_of(task) / 100.0
            planned += share * bounded_percent(task.get("planned_pct"))
            actual += share * bounded_percent(task.get("actual_pct"))
        return planned, actual

    output = {}
    project_codes_with_nodes = {node["project_code"] for node in nodes}
    cursor.execute(
        f"""
        SELECT project_code, COUNT(*) AS unassigned_count
        FROM ops_schedule_tasks
        WHERE project_code IN ({placeholders}) AND wbs_node_id IS NULL
        GROUP BY project_code
        """,
        tuple(codes),
    )
    unassigned_by_project = {
        row["project_code"]: int(row.get("unassigned_count") or 0)
        for row in (cursor.fetchall() or [])
    }
    for project_code in project_codes_with_nodes:
        # Preserve the pre-WBS project percentage until every legacy task has
        # been explicitly assigned to a leaf package.
        if unassigned_by_project.get(project_code, 0):
            continue
        roots = children.get((project_code, None), [])
        planned = actual = 0.0
        for root in roots:
            share = weight_of(root) / 100.0
            root_planned, root_actual = evaluate_node(project_code, root, set())
            planned += share * root_planned
            actual += share * root_actual
        output[project_code] = {
            "planned_pct": round(min(100.0, max(0.0, planned)), 2),
            "actual_pct": round(min(100.0, max(0.0, actual)), 2),
            "progress_basis": "WBS Weighted",
        }
    return output


def _fetch_ops_common(
    cursor,
    selected_project="ALL",
    date_from="2000-01-01",
    date_to=None,
    allowed_project_codes=None,
):
    # The caller supplies the server-derived project assignment scope. An empty
    # list means no project access; None is reserved for trusted internal use.
    if allowed_project_codes is None:
        scoped_codes = None
    elif selected_project and selected_project != "ALL":
        scoped_codes = [selected_project]
    else:
        scoped_codes = sorted(set(allowed_project_codes))

    scope_sql = ""
    scope_params = []
    if scoped_codes is not None:
        if not scoped_codes:
            scope_sql = " WHERE 1 = 0"
        else:
            scope_sql = " WHERE project_code IN (" + ",".join(["%s"] * len(scoped_codes)) + ")"
            scope_params.extend(scoped_codes)

    cursor.execute(
        f"""
        SELECT id, project_code, project_name, discipline, project_manager,
               contract_value, planned_pct, actual_pct, status_label, record_date
        FROM ops_overview_projects{scope_sql}
        ORDER BY id ASC
        """,
        tuple(scope_params),
    )
    all_projects = cursor.fetchall() or []

    # The current WBS baseline becomes the source of truth for project
    # planned/actual progress. Legacy projects without WBS nodes keep their
    # existing percentages until a baseline is created.
    weighted_progress = _weighted_progress_by_project(
        cursor,
        [row.get("project_code") for row in all_projects if row.get("project_code")],
    )
    for project_row in all_projects:
        weighted = weighted_progress.get(project_row.get("project_code"))
        if weighted:
            project_row["planned_pct"] = weighted["planned_pct"]
            project_row["actual_pct"] = weighted["actual_pct"]
            project_row["progress_basis"] = weighted["progress_basis"]

    where_sql = ["record_date BETWEEN %s AND %s"]
    params = [date_from, date_to or date.today().isoformat()]
    if scoped_codes is not None:
        if not scoped_codes:
            where_sql.append("1 = 0")
        else:
            where_sql.append("project_code IN (" + ",".join(["%s"] * len(scoped_codes)) + ")")
            params.extend(scoped_codes)

    cursor.execute(
        f"""
        SELECT id, project_code, project_name, discipline, project_manager,
               contract_value, planned_pct, actual_pct, status_label, record_date
        FROM ops_overview_projects
        WHERE {' AND '.join(where_sql)}
        ORDER BY id ASC
        """,
        params,
    )
    projects = cursor.fetchall() or []
    for project_row in projects:
        weighted = weighted_progress.get(project_row.get("project_code"))
        if weighted:
            project_row["planned_pct"] = weighted["planned_pct"]
            project_row["actual_pct"] = weighted["actual_pct"]
            project_row["progress_basis"] = weighted["progress_basis"]

    activity_scope_sql = ""
    activity_params = []
    if scoped_codes is not None:
        if not scoped_codes:
            activity_scope_sql = " WHERE 1 = 0"
        else:
            activity_scope_sql = " WHERE project_code IN (" + ",".join(["%s"] * len(scoped_codes)) + ")"
            activity_params.extend(scoped_codes)
    cursor.execute(
        f"""
        SELECT id, project_code, module_tag, activity_text, tone, created_at
        FROM ops_overview_activities{activity_scope_sql}
        ORDER BY id DESC
        LIMIT 6
        """,
        tuple(activity_params),
    )
    activities = cursor.fetchall() or []

    role_name = _normalize_role()
    cursor.execute(
        """
        SELECT id, alert_text, severity, is_read, created_at
        FROM ops_overview_alerts
        WHERE target_role IS NULL OR LOWER(target_role) = %s
        ORDER BY is_read ASC, id DESC
        LIMIT 6
        """,
        (role_name,),
    )
    alerts = cursor.fetchall() or []
    cursor.execute(
        """
        SELECT COUNT(*) AS cnt FROM ops_overview_alerts
        WHERE is_read = 0 AND (target_role IS NULL OR LOWER(target_role) = %s)
        """,
        (role_name,),
    )
    unread_alerts_count = int((cursor.fetchone() or {}).get("cnt") or 0)

    operational_filter = ""
    operational_params = []
    if scoped_codes is not None:
        if not scoped_codes:
            operational_filter = " AND 1 = 0"
        else:
            operational_filter = " AND project_code IN (" + ",".join(["%s"] * len(scoped_codes)) + ")"
            operational_params.extend(scoped_codes)
    cursor.execute(
        "SELECT COUNT(*) AS cnt FROM ops_overview_requests WHERE status = 'Pending'" + operational_filter,
        tuple(operational_params),
    )
    req_row = cursor.fetchone() or {}

    project_filter = " WHERE 1 = 0" if scoped_codes == [] else ""
    project_params = []
    if scoped_codes:
        project_filter = " WHERE project_code IN (" + ",".join(["%s"] * len(scoped_codes)) + ")"
        project_params.extend(scoped_codes)
    project_params = tuple(project_params)
    cursor.execute(
        f"SELECT COUNT(*) AS cnt FROM ops_inventory_items WHERE stock_qty <= reorder_level{project_filter}",
        project_params,
    )
    stk_row = cursor.fetchone() or {}

    cursor.execute(
        f"SELECT COUNT(*) AS cnt FROM ops_schedule_tasks WHERE status = 'Delayed'{project_filter}",
        project_params,
    )
    delayed_row = cursor.fetchone() or {}

    cursor.execute(
        f"SELECT COUNT(*) AS cnt FROM ops_schedule_tasks WHERE status = 'Not Started'{project_filter}",
        project_params,
    )
    pending_task_row = cursor.fetchone() or {}

    cursor.execute(
        f"""
        SELECT task_title, project_code, due_date, status
        FROM ops_schedule_tasks
        {project_filter + (' AND' if project_filter else ' WHERE')} due_date >= CURRENT_DATE
        ORDER BY due_date ASC, id ASC
        LIMIT 5
        """,
        project_params,
    )
    upcoming_tasks = cursor.fetchall() or []

    return (
        all_projects,
        projects,
        activities,
        alerts,
        unread_alerts_count,
        int(req_row.get("cnt") or 0),
        int(stk_row.get("cnt") or 0),
        int(delayed_row.get("cnt") or 0),
        int(pending_task_row.get("cnt") or 0),
        upcoming_tasks,
    )


@ops_overview_bp.route("/dashboard", methods=["GET"])
@login_required
@ops_access_required
@module_required("overview")
def operational_overview():
    selected_project = (request.args.get("project") or "ALL").strip()
    # Default to the full available historical range instead of a hard-coded month.
    today = date.today().isoformat()
    date_from = _parse_date_or_default(request.args.get("date_from"), "2000-01-01")
    date_to = _parse_date_or_default(request.args.get("date_to"), today)
    if date_from > date_to:
        date_from, date_to = date_to, date_from

    conn = None
    cursor = None
    db_connected = False

    all_projects = []
    projects = []
    activities = []
    alerts = []
    unread_alerts_count = 0
    upcoming_tasks = []
    pending_task_cnt = 0
    # No monthly snapshot table exists yet; do not fabricate trend points.
    trend_series = []

    kpis = {
        "active_projects": "Unavailable",
        "contract_value": "Unavailable",
        "overall_progress": "Unavailable",
        "delayed_activities": "Unavailable",
        "pending_requests": "Unavailable",
        "low_stock_alerts": "Unavailable",
    }

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True
        allowed_projects, _is_global_ops = get_allowed_projects(cursor)
        allowed_codes = [p["project_code"] for p in allowed_projects if p.get("project_code")]
        if selected_project != "ALL" and selected_project not in set(allowed_codes):
            abort(403)

        (
            all_projects,
            projects,
            activities,
            alerts,
            unread_alerts_count,
            pending_req_cnt,
            low_stock_cnt,
            delayed_task_cnt,
            pending_task_cnt,
            upcoming_tasks,
        ) = _fetch_ops_common(
            cursor, selected_project, date_from, date_to, allowed_project_codes=allowed_codes
        )

        base = projects
        if base:
            total_val = sum(float(p.get("contract_value") or 0) for p in base)
            avg_actual = round(sum(float(p.get("actual_pct") or 0) for p in base) / len(base), 1)
            active_project_cnt = sum(1 for p in base if p.get("status_label") != "Completed")

            val_str = (
                f"PKR {total_val / 1_000_000:.1f}M"
                if total_val >= 1_000_000
                else f"PKR {total_val:,.0f}"
            )
            kpis = {
                "active_projects": active_project_cnt,
                "contract_value": val_str,
                "overall_progress": f"{avg_actual:g}%",
                "delayed_activities": delayed_task_cnt,
                "pending_requests": pending_req_cnt,
                "low_stock_alerts": low_stock_cnt,
            }
    except HTTPException:
        raise
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Could not load the operational overview")
        flash("Could not load the operational overview. Check server logs.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    company = get_company_settings()
    avg_all = (
        round(sum(float(p.get("actual_pct") or 0) for p in all_projects) / len(all_projects))
        if all_projects
        else 0
    )
    summary = {
        "my_projects": len(all_projects) if all_projects else 0,
        "progress_pct": avg_all,
        "progress_label": f"{avg_all}%" if all_projects else "Unavailable",
        "pending_tasks": pending_task_cnt if db_connected else 0,
        "alerts_count": unread_alerts_count,
    }

    return render_template(
        "operations/dashboard.html",
        company=company,
        active_nav="operational_overview",
        db_connected=db_connected,
        kpis=kpis,
        summary=summary,
        all_projects=all_projects,
        projects=projects,
        selected_project=selected_project,
        date_from=date_from,
        date_to=date_to,
        activities=activities,
        alerts=alerts,
        unread_alerts_count=unread_alerts_count,
        trend_series=trend_series,
        upcoming_tasks=upcoming_tasks if db_connected else [],
    )


@ops_overview_bp.route("/work-dashboard", methods=["GET"])
@login_required
@ops_access_required
@module_required("work_dashboard")
def operational_work_dashboard():
    return redirect(url_for("ops_overview.operational_overview"))


@ops_overview_bp.route("/api/request", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_overview_request_api():
    data = request.get_json(silent=True) or {}
    request_type = (data.get("request_type") or "Material Request").strip()
    project_code = (data.get("project_code") or "").strip() or None
    summary = (data.get("summary") or "").strip()

    if request_type not in {"Material Request", "Stock Check"}:
        request_type = "Material Request"
    if not summary:
        return jsonify({"ok": False, "error": "Summary is required."}), 400

    actor = (session.get("username") or session.get("full_name") or "user").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        if project_code:
            _require_project_code(cursor, project_code)
        cursor.execute(
            """
            INSERT INTO ops_overview_requests (request_type, project_code, summary, status, created_by)
            VALUES (%s, %s, %s, 'Pending', %s)
            """,
            (request_type, project_code, summary, actor),
        )
        cursor.execute(
            """
            INSERT INTO ops_overview_activities (project_code, module_tag, activity_text, tone)
            VALUES (%s, 'Procurement', %s, 'warn')
            """,
            (project_code, f"{request_type}: {summary[:180]}"),
        )
        _write_ops_audit(cursor, "OPS_OVERVIEW_REQUEST", "Operational Overview", project_code or "GENERAL", f"{request_type} - {summary[:180]}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/alerts/read-all", methods=["POST"])
@login_required
@ops_access_required
@module_required("overview")
def ops_overview_alerts_read_all_api():
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        role_name = _normalize_role()
        cursor.execute(
            "UPDATE ops_overview_alerts SET is_read = 1 "
            "WHERE is_read = 0 AND (target_role IS NULL OR LOWER(target_role) = %s)",
            (role_name,),
        )
        _write_ops_audit(cursor, "OPS_OVERVIEW_ALERTS_READ", "Operational Overview", "ops_overview_alerts", "Marked all operational alerts as read")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
@ops_overview_bp.route("/contracts", methods=["GET"])
@login_required
@ops_access_required
@module_required("contracts")
def ops_contracts_page():
    selected_project = (request.args.get("project") or "ALL").strip()
    conn = None
    cursor = None
    db_connected = False
    contracts = []
    vos = []
    projects = []
    unread_alerts_count = 0

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        projects, allowed_codes, _ = _project_scope(cursor, selected_project)

        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_overview_alerts WHERE is_read = 0"
        )
        unread_alerts_count = int((cursor.fetchone() or {}).get("cnt") or 0)

        scope_sql, scope_params = _project_filter_sql(allowed_codes)
        cursor.execute(
            f"SELECT * FROM ops_contracts WHERE {scope_sql} ORDER BY id DESC",
            scope_params,
        )
        contracts = cursor.fetchall() or []

        vo_scope, vo_scope_params = _project_filter_sql(allowed_codes, "c.project_code")
        cursor.execute(
            f"""
            SELECT vo.*, c.contract_no, c.project_code
            FROM ops_variation_orders vo
            JOIN ops_contracts c ON c.id = vo.contract_id
            WHERE {vo_scope}
            ORDER BY vo.id DESC
            """,
            vo_scope_params,
        )
        vos = cursor.fetchall() or []
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Could not load operational contracts.")
        flash("Could not load contracts. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    total_value = sum(float(c.get("contract_value") or 0) for c in contracts)
    approved_vo_value = sum(
        float(v.get("amount_impact") or 0)
        for v in vos
        if v.get("status") == "Approved"
    )
    pending_vo_count = sum(1 for v in vos if v.get("status") == "Pending")

    return render_template(
        "operations/contracts.html",
        company=get_company_settings(),
        active_nav="contracts",
        db_connected=db_connected,
        projects=projects,
        selected_project=selected_project,
        contracts=contracts,
        vos=vos,
        unread_alerts_count=unread_alerts_count,
        contract_summary={
            "count": len(contracts),
            "base_value": total_value,
            "approved_vo": approved_vo_value,
            "revised_value": total_value + approved_vo_value,
            "pending_vos": pending_vo_count,
        },
    )


@ops_overview_bp.route("/api/contracts", methods=["POST"])
@login_required
@ops_access_required
@module_required("contracts")
def ops_contracts_create_api():
    data = request.get_json(silent=True) or {}
    contract_no = (data.get("contract_no") or "").strip()
    project_code = (data.get("project_code") or "").strip()
    contractor_name = (data.get("contractor_name") or "").strip()
    scope_title = (data.get("scope_title") or "").strip()
    start_date = (data.get("start_date") or "").strip()
    end_date = (data.get("end_date") or "").strip()
    status = (data.get("status") or "Active").strip()

    if not all([contract_no, project_code, contractor_name, scope_title, start_date, end_date]):
        return jsonify({"ok": False, "error": "All contract fields are required."}), 400
    if status not in {"Active", "Completed", "On Hold", "Terminated"}:
        status = "Active"

    try:
        contract_value = float(data.get("contract_value") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid contract value."}), 400
    if not math.isfinite(contract_value) or contract_value < 0:
        return jsonify({"ok": False, "error": "Contract value must be a finite, non-negative amount."}), 400

    try:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d").date()
        end_dt = datetime.strptime(end_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"ok": False, "error": "Contract dates must use YYYY-MM-DD."}), 400
    if start_dt > end_dt:
        return jsonify({"ok": False, "error": "Contract end date cannot be before its start date."}), 400

    actor = (session.get("username") or session.get("full_name") or "user").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute(
            """
            INSERT INTO ops_contracts
            (contract_no, project_code, contractor_name, scope_title, contract_value,
             start_date, end_date, status, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                contract_no, project_code, contractor_name, scope_title,
                contract_value, start_date, end_date, status, actor,
            ),
        )
        _write_ops_audit(cursor, "OPS_CONTRACT_CREATE", "Contracts & VOs", contract_no, f"{project_code} - {contractor_name}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

@ops_overview_bp.route("/api/vos", methods=["POST"])
@login_required
@ops_access_required
@module_required("contracts")
def ops_vo_create_api():
    data = request.get_json(silent=True) or {}
    vo_no = (data.get("vo_no") or "").strip()
    title = (data.get("title") or "").strip()
    reason = (data.get("reason") or "").strip()

    try:
        contract_id = int(data.get("contract_id") or 0)
        amount_impact = float(data.get("amount_impact") or 0)
        days_impact = int(data.get("days_impact") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid VO numeric values."}), 400
    if not math.isfinite(amount_impact):
        return jsonify({"ok": False, "error": "Variation amount must be a finite number."}), 400

    if not vo_no or not contract_id or not title:
        return jsonify({"ok": False, "error": "VO number, contract, and title are required."}), 400

    actor = (session.get("username") or session.get("full_name") or "user").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "contract", contract_id)
        cursor.execute(
            """
            INSERT INTO ops_variation_orders
            (vo_no, contract_id, title, reason, amount_impact, days_impact, status, requested_by)
            VALUES (%s, %s, %s, %s, %s, %s, 'Pending', %s)
            """,
            (vo_no, contract_id, title, reason, amount_impact, days_impact, actor),
        )
        _write_ops_audit(cursor, "OPS_VO_CREATE", "Contracts & VOs", vo_no, f"Contract #{contract_id} - {title}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/vos/<int:vo_id>/status", methods=["POST"])
@login_required
@ops_access_required
@module_required("contracts")
def ops_vo_status_api(vo_id):
    data = request.get_json(silent=True) or {}
    new_status = (data.get("status") or "").strip()
    if new_status not in {"Approved", "Rejected"}:
        return jsonify({"ok": False, "error": "A variation order can only be approved or rejected while it is pending."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "variation_order", vo_id)
        cursor.execute(
            "SELECT vo_no, status FROM ops_variation_orders WHERE id = %s FOR UPDATE",
            (vo_id,),
        )
        record = cursor.fetchone()
        if not record:
            return jsonify({"ok": False, "error": "Variation order not found."}), 404
        if record["status"] != "Pending":
            return jsonify({"ok": False, "error": "This variation order has already been decided."}), 409
        cursor.execute(
            "UPDATE ops_variation_orders SET status = %s WHERE id = %s AND status = 'Pending'",
            (new_status, vo_id),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The variation order changed concurrently. Refresh and try again."}), 409
        _write_ops_audit(cursor, "OPS_VO_STATUS", "Contracts & VOs", record["vo_no"], f"Pending -> {new_status}")
        conn.commit()
        return jsonify({"ok": True, "status": new_status})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/wbs-nodes", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_wbs_node_create_api():
    data = request.get_json(silent=True) or {}
    project_code = (data.get("project_code") or "").strip()
    wbs_code = ".".join(str(data.get("wbs_code") or "1.0").strip().split())
    node_name = " ".join(str(data.get("node_name") or "").strip().split())
    description = str(data.get("description") or "").strip() or None
    try:
        weight = _parse_percentage(data.get("weight_percent"), default="100", minimum="0.01")
        sort_order = int(data.get("sort_order") or 0)
        parent_id = int(data.get("parent_id")) if str(data.get("parent_id") or "").strip() else None
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Enter a valid weight, sort order and parent WBS node."}), 400

    if (
        not project_code or not re.fullmatch(r"\d+(?:\.\d+)*", wbs_code)
        or not node_name or len(wbs_code) > 40 or len(node_name) > 200
        or sort_order < 0 or sort_order > 1000000
        or (description and len(description) > 65535)
    ):
        return jsonify({"ok": False, "error": "WBS details are outside the permitted limits."}), 400
    if (parent_id is None and "." in wbs_code) or (parent_id is not None and "." not in wbs_code):
        return jsonify({"ok": False, "error": "Root WBS codes use one numeric segment; child codes must extend their parent's code."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute("SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE", (project_code,))
        if not cursor.fetchone():
            return jsonify({"ok": False, "error": "Project not found."}), 404

        if parent_id is not None:
            cursor.execute(
                "SELECT id, wbs_code FROM ops_wbs_nodes WHERE id = %s AND project_code = %s FOR UPDATE",
                (parent_id, project_code),
            )
            parent = cursor.fetchone()
            if not parent:
                return jsonify({"ok": False, "error": "Parent WBS node does not belong to this project."}), 403
            parent_segments = parent["wbs_code"].split(".")
            code_segments = wbs_code.split(".")
            if code_segments[:-1] != parent_segments or len(code_segments) != len(parent_segments) + 1:
                return jsonify({"ok": False, "error": "Child WBS code must add exactly one numeric level to its parent."}), 400
            cursor.execute(
                "SELECT COUNT(*) AS cnt FROM ops_schedule_tasks WHERE wbs_node_id = %s AND project_code = %s",
                (parent_id, project_code),
            )
            if int((cursor.fetchone() or {}).get("cnt") or 0) > 0:
                return jsonify({"ok": False, "error": "A WBS node with assigned tasks cannot become a parent. Move the tasks to a child node first."}), 409
            cursor.execute(
                "SELECT COALESCE(SUM(weight_percent), 0) AS total_weight FROM ops_wbs_nodes WHERE project_code = %s AND parent_id = %s",
                (project_code, parent_id),
            )
        else:
            cursor.execute(
                "SELECT COALESCE(SUM(weight_percent), 0) AS total_weight FROM ops_wbs_nodes WHERE project_code = %s AND parent_id IS NULL",
                (project_code,),
            )
        used_weight = Decimal(str((cursor.fetchone() or {}).get("total_weight") or 0))
        if used_weight + weight > Decimal("100.00"):
            return jsonify({"ok": False, "error": "Sibling WBS weights cannot exceed 100 percent."}), 409

        cursor.execute(
            """
            INSERT INTO ops_wbs_nodes
                (project_code, wbs_code, node_name, parent_id, weight_percent,
                 sort_order, description, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (project_code, wbs_code, node_name, parent_id, weight, sort_order, description, actor),
        )
        node_id = cursor.lastrowid
        _write_ops_audit(cursor, "OPS_WBS_CREATE", "WBS Management", wbs_code, f"{project_code}: {node_name} ({weight}%)")
        conn.commit()
        return jsonify({"ok": True, "id": node_id, "wbs_code": wbs_code})
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("WBS node creation failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "That WBS code already exists in this project."}), 409
        return jsonify({"ok": False, "error": "The WBS node could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/wbs-nodes/<int:node_id>/update", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_wbs_node_update_api(node_id):
    data = request.get_json(silent=True) or {}
    node_name = " ".join(str(data.get("node_name") or "").strip().split())
    description = str(data.get("description") or "").strip() or None
    try:
        weight = _parse_percentage(data.get("weight_percent"), minimum="0.01")
        sort_order = int(data.get("sort_order") or 0)
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Enter a valid WBS weight and sort order."}), 400
    if not node_name or len(node_name) > 200 or sort_order < 0 or sort_order > 1000000 or (description and len(description) > 65535):
        return jsonify({"ok": False, "error": "WBS details are outside the permitted limits."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        project_code = _require_record_project(cursor, "wbs_node", node_id)
        cursor.execute("SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE", (project_code,))
        if not cursor.fetchone():
            return jsonify({"ok": False, "error": "Project not found."}), 404
        cursor.execute(
            "SELECT * FROM ops_wbs_nodes WHERE id = %s AND project_code = %s FOR UPDATE",
            (node_id, project_code),
        )
        node = cursor.fetchone()
        if not node:
            return jsonify({"ok": False, "error": "WBS node not found."}), 404
        if node["parent_id"] is None:
            cursor.execute(
                """
                SELECT COALESCE(SUM(weight_percent), 0) AS total_weight
                FROM ops_wbs_nodes
                WHERE project_code = %s AND parent_id IS NULL AND id <> %s
                """,
                (node["project_code"], node_id),
            )
        else:
            cursor.execute(
                """
                SELECT COALESCE(SUM(weight_percent), 0) AS total_weight
                FROM ops_wbs_nodes
                WHERE project_code = %s AND parent_id = %s AND id <> %s
                """,
                (node["project_code"], node["parent_id"], node_id),
            )
        used_weight = Decimal(str((cursor.fetchone() or {}).get("total_weight") or 0))
        if used_weight + weight > Decimal("100.00"):
            return jsonify({"ok": False, "error": "Sibling WBS weights cannot exceed 100 percent."}), 409
        cursor.execute(
            """
            UPDATE ops_wbs_nodes
            SET node_name = %s, weight_percent = %s, sort_order = %s, description = %s
            WHERE id = %s AND project_code = %s
            """,
            (node_name, weight, sort_order, description, node_id, project_code),
        )
        _write_ops_audit(cursor, "OPS_WBS_UPDATE", "WBS Management", node["wbs_code"], f"Updated node {node_name} to weight {weight}%")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("WBS node update failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The WBS node could not be updated. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/wbs-nodes/<int:node_id>", methods=["DELETE"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_wbs_node_delete_api(node_id):
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        project_code = _require_record_project(cursor, "wbs_node", node_id)
        cursor.execute("SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE", (project_code,))
        if not cursor.fetchone():
            return jsonify({"ok": False, "error": "Project not found."}), 404
        cursor.execute(
            "SELECT * FROM ops_wbs_nodes WHERE id = %s AND project_code = %s FOR UPDATE",
            (node_id, project_code),
        )
        node = cursor.fetchone()
        if not node:
            return jsonify({"ok": False, "error": "WBS node not found."}), 404
        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_wbs_nodes WHERE parent_id = %s AND project_code = %s",
            (node_id, project_code),
        )
        children = int((cursor.fetchone() or {}).get("cnt") or 0)
        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_schedule_tasks WHERE wbs_node_id = %s AND project_code = %s",
            (node_id, project_code),
        )
        tasks = int((cursor.fetchone() or {}).get("cnt") or 0)
        if children or tasks:
            return jsonify({"ok": False, "error": "Only an empty WBS node with no child nodes or assigned tasks can be deleted."}), 409
        cursor.execute("DELETE FROM ops_wbs_nodes WHERE id = %s AND project_code = %s", (node_id, project_code))
        _write_ops_audit(cursor, "OPS_WBS_DELETE", "WBS Management", node["wbs_code"], f"Deleted empty WBS node {node['node_name']}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("WBS node deletion failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The WBS node could not be deleted. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@ops_overview_bp.route("/scheduling", methods=["GET"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_scheduling_page():
    selected_project = (request.args.get("project") or "ALL").strip()
    conn = None
    cursor = None
    db_connected = False
    tasks = []
    wbs_nodes = []
    wbs_leaf_nodes = []
    wbs_project_codes = []
    wbs_unassigned_count = 0
    weighted_progress = {}
    projects = []
    unread_alerts_count = 0

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        projects, allowed_codes, _ = _project_scope(cursor, selected_project)

        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_overview_alerts WHERE is_read = 0"
        )
        unread_alerts_count = int((cursor.fetchone() or {}).get("cnt") or 0)

        scope_sql, scope_params = _project_filter_sql(allowed_codes)
        cursor.execute(
            f"SELECT * FROM ops_schedule_tasks WHERE {scope_sql} ORDER BY wbs_code ASC, id DESC",
            scope_params,
        )
        tasks = cursor.fetchall() or []

        wbs_scope_sql, wbs_scope_params = _project_filter_sql(allowed_codes, "n.project_code")
        cursor.execute(
            f"""
            SELECT n.id, n.project_code, n.wbs_code, n.node_name, n.parent_id,
                   n.weight_percent, n.sort_order, n.description,
                   parent.wbs_code AS parent_wbs_code
            FROM ops_wbs_nodes n
            LEFT JOIN ops_wbs_nodes parent ON parent.id = n.parent_id
            WHERE {wbs_scope_sql}
            ORDER BY n.project_code, n.parent_id, n.sort_order, n.wbs_code
            """,
            wbs_scope_params,
        )
        wbs_nodes = cursor.fetchall() or []
        wbs_by_id = {int(node["id"]): node for node in wbs_nodes}
        for node in wbs_nodes:
            depth = 0
            parent_id = node.get("parent_id")
            seen = set()
            while parent_id and int(parent_id) in wbs_by_id and int(parent_id) not in seen:
                seen.add(int(parent_id))
                depth += 1
                parent_id = wbs_by_id[int(parent_id)].get("parent_id")
            node["depth"] = depth

        parent_node_ids = {
            int(node["parent_id"]) for node in wbs_nodes if node.get("parent_id") is not None
        }
        wbs_leaf_nodes = [node for node in wbs_nodes if int(node["id"]) not in parent_node_ids]
        wbs_project_codes = sorted({node["project_code"] for node in wbs_nodes})

        task_scope_sql, task_scope_params = _project_filter_sql(allowed_codes, "t.project_code")
        cursor.execute(
            f"""
            SELECT t.*, n.wbs_code AS assigned_wbs_code,
                   n.node_name AS wbs_node_name,
                   predecessor.task_code AS predecessor_task_code
            FROM ops_schedule_tasks t
            LEFT JOIN ops_wbs_nodes n ON n.id = t.wbs_node_id
            LEFT JOIN ops_schedule_tasks predecessor ON predecessor.id = t.predecessor_task_id
            WHERE {task_scope_sql}
            ORDER BY t.due_date ASC, t.id DESC
            """,
            task_scope_params,
        )
        tasks = cursor.fetchall() or []
        wbs_project_code_set = set(wbs_project_codes)
        wbs_unassigned_count = sum(
            1 for task in tasks
            if task.get("project_code") in wbs_project_code_set and task.get("wbs_node_id") is None
        )
        weighted_progress = _weighted_progress_by_project(cursor, allowed_codes)

    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Could not load schedule tasks.")
        flash("Could not load schedule tasks. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    total_tasks = len(tasks)
    task_progress_by_project = {}
    for task in tasks:
        project_code = task.get("project_code")
        if project_code:
            task_progress_by_project.setdefault(project_code, []).append(task)

    project_progress_rows = []
    for project_code in allowed_codes:
        weighted = weighted_progress.get(project_code)
        if weighted:
            project_progress_rows.append(weighted)
            continue
        legacy_tasks = task_progress_by_project.get(project_code, [])
        if legacy_tasks:
            project_progress_rows.append({
                "planned_pct": sum(float(task.get("planned_pct") or 0) for task in legacy_tasks) / len(legacy_tasks),
                "actual_pct": sum(float(task.get("actual_pct") or 0) for task in legacy_tasks) / len(legacy_tasks),
            })

    avg_planned = round(
        sum(row["planned_pct"] for row in project_progress_rows) / len(project_progress_rows), 1
    ) if project_progress_rows else 0
    avg_actual = round(
        sum(row["actual_pct"] for row in project_progress_rows) / len(project_progress_rows), 1
    ) if project_progress_rows else 0
    delayed_tasks = sum(1 for t in tasks if t.get("status") == "Delayed")
    completed_tasks = sum(1 for t in tasks if t.get("status") == "Completed")

    return render_template(
        "operations/scheduling.html",
        company=get_company_settings(),
        active_nav="scheduling",
        db_connected=db_connected,
        projects=projects,
        selected_project=selected_project,
        tasks=tasks,
        wbs_nodes=wbs_nodes,
        wbs_leaf_nodes=wbs_leaf_nodes,
        wbs_project_codes=wbs_project_codes,
        wbs_unassigned_count=wbs_unassigned_count,
        weighted_progress=weighted_progress,
        unread_alerts_count=unread_alerts_count,
        schedule_summary={
            "total": total_tasks,
            "avg_planned": avg_planned,
            "avg_actual": avg_actual,
            "delayed": delayed_tasks,
            "completed": completed_tasks,
            "wbs_project_count": len(weighted_progress),
        },
    )


@ops_overview_bp.route("/api/schedule-tasks", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_schedule_task_create_api():
    data = request.get_json(silent=True) or {}
    task_code = " ".join(str(data.get("task_code") or "").strip().upper().split())
    project_code = (data.get("project_code") or "").strip()
    wbs_code = " ".join(str(data.get("wbs_code") or "1.0").strip().split())
    task_title = " ".join(str(data.get("task_title") or "").strip().split())
    owner_role = " ".join(str(data.get("owner_role") or "Planning Engineer").strip().split()) or "Planning Engineer"
    try:
        start_date = date.fromisoformat(str(data.get("start_date") or ""))
        due_date = date.fromisoformat(str(data.get("due_date") or ""))
        planned_pct_decimal = _parse_percentage(data.get("planned_pct"), default="0")
        actual_pct_decimal = _parse_percentage(data.get("actual_pct"), default="0")
        planned_pct = float(planned_pct_decimal)
        actual_pct = float(actual_pct_decimal)
        weight_percent = _parse_percentage(data.get("weight_percent"), default="100", minimum="0.01")
        wbs_node_id = int(data.get("wbs_node_id")) if str(data.get("wbs_node_id") or "").strip() else None
        predecessor_task_id = int(data.get("predecessor_task_id")) if str(data.get("predecessor_task_id") or "").strip() else None
    except (TypeError, ValueError, InvalidOperation):
        return jsonify({"ok": False, "error": "Enter valid dates, progress percentages, WBS node and predecessor values."}), 400

    if (
        not task_code or not project_code or not task_title
        or len(task_code) > 40 or len(project_code) > 40 or len(wbs_code) > 40
        or len(task_title) > 200 or (owner_role and len(owner_role) > 80)
        or due_date < start_date
        or (predecessor_task_id is not None and predecessor_task_id <= 0)
    ):
        return jsonify({"ok": False, "error": "Schedule task details are outside the permitted limits."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    status = _derive_schedule_status(actual_pct, due_date)
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute("SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE", (project_code,))
        if not cursor.fetchone():
            return jsonify({"ok": False, "error": "Project not found."}), 404

        if wbs_node_id is not None:
            cursor.execute(
                """
                SELECT id, wbs_code, parent_id
                FROM ops_wbs_nodes
                WHERE id = %s AND project_code = %s
                FOR UPDATE
                """,
                (wbs_node_id, project_code),
            )
            node = cursor.fetchone()
            if not node:
                return jsonify({"ok": False, "error": "Selected WBS node does not belong to this project."}), 403
            cursor.execute(
                "SELECT COUNT(*) AS cnt FROM ops_wbs_nodes WHERE parent_id = %s AND project_code = %s",
                (wbs_node_id, project_code),
            )
            if int((cursor.fetchone() or {}).get("cnt") or 0) > 0:
                return jsonify({"ok": False, "error": "Schedule tasks must be assigned to a leaf WBS node, not a parent package."}), 409
            wbs_code = node["wbs_code"]
            cursor.execute(
                """
                SELECT COALESCE(SUM(weight_percent), 0) AS total_weight
                FROM ops_schedule_tasks
                WHERE wbs_node_id = %s AND project_code = %s
                """,
                (wbs_node_id, project_code),
            )
            used_weight = Decimal(str((cursor.fetchone() or {}).get("total_weight") or 0))
            if used_weight + weight_percent > Decimal("100.00"):
                return jsonify({"ok": False, "error": "Task weights within a WBS node cannot exceed 100 percent."}), 409
        else:
            cursor.execute("SELECT COUNT(*) AS cnt FROM ops_wbs_nodes WHERE project_code = %s", (project_code,))
            if int((cursor.fetchone() or {}).get("cnt") or 0) > 0:
                return jsonify({"ok": False, "error": "This project has an approved WBS baseline. Assign new tasks to a leaf WBS node."}), 400
            if not wbs_code:
                return jsonify({"ok": False, "error": "Enter a WBS code or select a WBS node."}), 400

        if predecessor_task_id is not None:
            cursor.execute(
                """
                SELECT id, task_code, due_date, actual_pct
                FROM ops_schedule_tasks
                WHERE id = %s AND project_code = %s
                FOR UPDATE
                """,
                (predecessor_task_id, project_code),
            )
            predecessor = cursor.fetchone()
            if not predecessor:
                return jsonify({"ok": False, "error": "Predecessor task must belong to the same project."}), 403
            if start_date < predecessor["due_date"]:
                return jsonify({"ok": False, "error": "A successor task cannot start before its predecessor's planned finish date."}), 409

        cursor.execute(
            """
            INSERT INTO ops_schedule_tasks
                (task_code, project_code, wbs_code, wbs_node_id, weight_percent,
                 predecessor_task_id, task_title, owner_role, start_date, due_date,
                 planned_pct, actual_pct, status, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                task_code, project_code, wbs_code, wbs_node_id, weight_percent,
                predecessor_task_id, task_title, owner_role, start_date, due_date,
                planned_pct_decimal, actual_pct_decimal, status, actor,
            ),
        )
        task_id = cursor.lastrowid
        _write_ops_audit(
            cursor, "OPS_SCHEDULE_TASK_CREATE", "Planning & Scheduling",
            task_code, f"{project_code} - {task_title}; WBS {wbs_code}; weight {weight_percent}%; {actual_pct}% ({status})",
        )
        conn.commit()
        return jsonify({"ok": True, "id": task_id, "status": status})
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Schedule task creation failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Task code already exists."}), 409
        return jsonify({"ok": False, "error": "The schedule task could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/schedule-tasks/<int:task_id>/assign-wbs", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_schedule_task_assign_wbs_api(task_id):
    data = request.get_json(silent=True) or {}
    try:
        wbs_node_id = int(data.get("wbs_node_id") or 0)
        weight_percent = _parse_percentage(data.get("weight_percent"), default="100", minimum="0.01")
    except (TypeError, ValueError, InvalidOperation):
        return jsonify({"ok": False, "error": "Select a WBS leaf and enter a valid task weight."}), 400
    if wbs_node_id <= 0:
        return jsonify({"ok": False, "error": "WBS assignment details are outside the permitted limits."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        project_code = _require_record_project(cursor, "schedule_task", task_id)
        cursor.execute("SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE", (project_code,))
        if not cursor.fetchone():
            return jsonify({"ok": False, "error": "Project not found."}), 404
        cursor.execute(
            """
            SELECT id, task_code, project_code, wbs_node_id, weight_percent
            FROM ops_schedule_tasks
            WHERE id = %s AND project_code = %s
            FOR UPDATE
            """,
            (task_id, project_code),
        )
        task = cursor.fetchone()
        if not task:
            return jsonify({"ok": False, "error": "Schedule task not found."}), 404

        cursor.execute(
            "SELECT id, wbs_code FROM ops_wbs_nodes WHERE id = %s AND project_code = %s FOR UPDATE",
            (wbs_node_id, task["project_code"]),
        )
        node = cursor.fetchone()
        if not node:
            return jsonify({"ok": False, "error": "Selected WBS node does not belong to this project."}), 403

        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_wbs_nodes WHERE parent_id = %s AND project_code = %s",
            (wbs_node_id, project_code),
        )
        if int((cursor.fetchone() or {}).get("cnt") or 0):
            return jsonify({"ok": False, "error": "Tasks can only be assigned to leaf WBS packages."}), 409

        cursor.execute(
            """
            SELECT COALESCE(SUM(weight_percent), 0) AS used_weight
            FROM ops_schedule_tasks
            WHERE wbs_node_id = %s AND project_code = %s AND id <> %s
            """,
            (wbs_node_id, project_code, task_id),
        )
        used_weight = Decimal(str((cursor.fetchone() or {}).get("used_weight") or 0))
        if used_weight + weight_percent > Decimal("100.00"):
            return jsonify({"ok": False, "error": "Task weights within this WBS leaf cannot exceed 100 percent."}), 409

        cursor.execute(
            """
            UPDATE ops_schedule_tasks
            SET wbs_node_id = %s, wbs_code = %s, weight_percent = %s
            WHERE id = %s AND project_code = %s
            """,
            (wbs_node_id, node["wbs_code"], weight_percent, task_id, project_code),
        )
        _write_ops_audit(
            cursor, "OPS_SCHEDULE_WBS_ASSIGN", "Planning & Scheduling",
            task["task_code"], f"Assigned to WBS {node['wbs_code']} at {weight_percent}% weight.",
        )
        conn.commit()
        return jsonify({"ok": True, "wbs_code": node["wbs_code"], "weight_percent": str(weight_percent)})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Legacy schedule task WBS assignment failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The task could not be assigned to the WBS. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@ops_overview_bp.route("/api/schedule-tasks/<int:task_id>/progress", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_schedule_task_progress_api(task_id):
    data = request.get_json(silent=True) or {}
    try:
        actual_pct_decimal = _parse_percentage(data.get("actual_pct"), default="0")
        actual_pct = float(actual_pct_decimal)
    except (TypeError, ValueError, InvalidOperation):
        return jsonify({"ok": False, "error": "Actual percentage must be a valid number with up to two decimal places between 0 and 100."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        project_code = _require_record_project(cursor, "schedule_task", task_id)
        cursor.execute("SELECT id FROM ops_overview_projects WHERE project_code = %s FOR UPDATE", (project_code,))
        if not cursor.fetchone():
            return jsonify({"ok": False, "error": "Project not found."}), 404
        cursor.execute(
            """
            SELECT task_code, project_code, due_date, actual_pct, predecessor_task_id
            FROM ops_schedule_tasks
            WHERE id = %s AND project_code = %s
            FOR UPDATE
            """,
            (task_id, project_code),
        )
        task = cursor.fetchone()
        if not task:
            return jsonify({"ok": False, "error": "Schedule task not found."}), 404

        if task.get("predecessor_task_id") and actual_pct > 0:
            cursor.execute(
                "SELECT actual_pct, status FROM ops_schedule_tasks WHERE id = %s AND project_code = %s",
                (task["predecessor_task_id"], task["project_code"]),
            )
            predecessor = cursor.fetchone()
            if not predecessor or float(predecessor.get("actual_pct") or 0) < 100:
                return jsonify({"ok": False, "error": "This task is blocked until its predecessor reaches 100 percent completion."}), 409

        if actual_pct < 100:
            cursor.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM ops_schedule_tasks
                WHERE predecessor_task_id = %s AND project_code = %s AND actual_pct > 0
                """,
                (task_id, project_code),
            )
            started_successors = int((cursor.fetchone() or {}).get("cnt") or 0)
            if started_successors:
                return jsonify({"ok": False, "error": "A predecessor cannot be reopened while a dependent successor has started. Reset dependent tasks first."}), 409

        status = _derive_schedule_status(actual_pct, task["due_date"])
        cursor.execute(
            "UPDATE ops_schedule_tasks SET actual_pct = %s, status = %s WHERE id = %s AND project_code = %s",
            (actual_pct_decimal, status, task_id, project_code),
        )
        _write_ops_audit(
            cursor, "OPS_SCHEDULE_PROGRESS", "Planning & Scheduling",
            task["task_code"], f"Progress {task.get('actual_pct')}% -> {actual_pct}% ({status})",
        )
        conn.commit()
        return jsonify({"ok": True, "status": status})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Schedule progress update failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The schedule progress could not be updated. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/procurement", methods=["GET"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_procurement_page():
    selected_project = (request.args.get("project") or "ALL").strip()
    conn = None
    cursor = None
    db_connected = False
    requests_list = []
    rfqs_list = []
    quotations_list = []
    purchase_orders = []
    goods_receipts = []
    supplier_invoices = []
    suppliers = []
    projects = []
    unread_alerts_count = 0

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True
        projects, allowed_codes, _ = _project_scope(cursor, selected_project)

        cursor.execute("SELECT COUNT(*) AS cnt FROM ops_overview_alerts WHERE is_read = 0")
        unread_alerts_count = int((cursor.fetchone() or {}).get("cnt") or 0)

        scope_sql, scope_params = _project_filter_sql(allowed_codes)
        cursor.execute(
            f"SELECT * FROM ops_material_requests WHERE {scope_sql} ORDER BY id DESC",
            scope_params,
        )
        requests_list = cursor.fetchall() or []

        rfq_scope, rfq_params = _project_filter_sql(allowed_codes, "r.project_code")
        cursor.execute(
            f"""
            SELECT r.id, r.rfq_no, r.project_code, r.status, r.quote_due_date,
                   r.issued_at, m.mr_no, m.item_name, m.qty, m.unit,
                   (SELECT COUNT(*) FROM ops_supplier_quotations q WHERE q.rfq_id = r.id) AS quote_count
            FROM ops_procurement_rfqs r
            JOIN ops_material_requests m ON m.id = r.material_request_id
            WHERE {rfq_scope}
            ORDER BY r.id DESC
            """,
            rfq_params,
        )
        rfqs_list = cursor.fetchall() or []

        cursor.execute(
            f"""
            SELECT q.id, q.quote_no, q.rfq_id, q.supplier_name, q.quoted_qty,
                   q.unit_price, q.tax_percent, q.delivery_days, q.valid_until,
                   q.payment_terms, q.status, r.rfq_no, r.status AS rfq_status,
                   r.project_code, m.item_name, m.unit
            FROM ops_supplier_quotations q
            JOIN ops_procurement_rfqs r ON r.id = q.rfq_id
            JOIN ops_material_requests m ON m.id = r.material_request_id
            WHERE {rfq_scope}
            ORDER BY q.id DESC
            """,
            rfq_params,
        )
        quotations_list = cursor.fetchall() or []

        cursor.execute(
            f"""
            SELECT po.id, po.po_no, po.project_code, po.supplier_name, po.status,
                   po.subtotal, po.tax_amount, po.total_amount, po.ordered_at,
                   mr.mr_no, mr.item_name, mr.unit,
                   poi.ordered_qty, poi.received_qty,
                   si.id AS supplier_invoice_id, si.supplier_invoice_no, si.status AS supplier_invoice_status
            FROM ops_purchase_orders po
            JOIN ops_material_requests mr ON mr.id = po.material_request_id
            JOIN ops_purchase_order_items poi ON poi.po_id = po.id
            LEFT JOIN ops_supplier_invoices si ON si.purchase_order_id = po.id
            WHERE {_project_filter_sql(allowed_codes, "po.project_code")[0]}
            ORDER BY po.id DESC
            """,
            _project_filter_sql(allowed_codes, "po.project_code")[1],
        )
        purchase_orders = cursor.fetchall() or []

        cursor.execute(
            f"""
            SELECT gr.id, gr.grn_no, gr.project_code, gr.status, gr.received_at,
                   gr.delivery_note, po.po_no, po.supplier_name,
                   gri.quantity_received, gri.quantity_accepted, gri.quantity_rejected
            FROM ops_goods_receipts gr
            JOIN ops_purchase_orders po ON po.id = gr.po_id
            JOIN ops_goods_receipt_items gri ON gri.receipt_id = gr.id
            WHERE {_project_filter_sql(allowed_codes, "gr.project_code")[0]}
            ORDER BY gr.id DESC
            """,
            _project_filter_sql(allowed_codes, "gr.project_code")[1],
        )
        goods_receipts = cursor.fetchall() or []

        cursor.execute(
            f"""
            SELECT si.id, si.supplier_invoice_no, si.project_code, si.supplier_name,
                   si.invoice_date, si.due_date, si.invoice_amount, si.status,
                   si.finance_transaction_id, si.matched_at, si.paid_at,
                   po.po_no, ft.status AS finance_status
            FROM ops_supplier_invoices si
            JOIN ops_purchase_orders po ON po.id = si.purchase_order_id
            JOIN finance_transactions ft ON ft.id = si.finance_transaction_id
            WHERE {_project_filter_sql(allowed_codes, "si.project_code")[0]}
            ORDER BY si.id DESC
            """,
            _project_filter_sql(allowed_codes, "si.project_code")[1],
        )
        supplier_invoices = cursor.fetchall() or []

        cursor.execute(
            """
            SELECT id, name
            FROM contractors_suppliers
            WHERE type = 'Supplier' AND status = 'Active'
            ORDER BY name ASC
            """
        )
        suppliers = cursor.fetchall() or []
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Could not load the procurement workspace.")
        flash("Could not load procurement records. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    total_est = sum(float(r.get("estimated_cost") or 0) for r in requests_list)
    pending_cnt = sum(1 for r in requests_list if r.get("status") == "Pending")
    approved_cnt = sum(1 for r in requests_list if r.get("status") == "Approved")
    po_cnt = sum(1 for r in requests_list if r.get("status") == "PO Issued")

    return render_template(
        "operations/procurement.html",
        company=get_company_settings(),
        active_nav="procurement",
        db_connected=db_connected,
        projects=projects,
        suppliers=suppliers,
        selected_project=selected_project,
        requests_list=requests_list,
        rfqs_list=rfqs_list,
        quotations_list=quotations_list,
        purchase_orders=purchase_orders,
        goods_receipts=goods_receipts,
        supplier_invoices=supplier_invoices,
        unread_alerts_count=unread_alerts_count,
        procurement_summary={
            "total": len(requests_list),
            "pending": pending_cnt,
            "approved": approved_cnt,
            "po_issued": po_cnt,
            "rfq_total": len(rfqs_list),
            "po_total": len(purchase_orders),
            "grn_total": len(goods_receipts),
            "estimated_cost": total_est,
        },
    )


@ops_overview_bp.route("/api/material-requests", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_mr_create_api():
    data = request.get_json(silent=True) or {}
    mr_no = (data.get("mr_no") or "").strip()
    project_code = (data.get("project_code") or "").strip()
    item_name = (data.get("item_name") or "").strip()
    unit = (data.get("unit") or "Nos").strip()
    priority = (data.get("priority") or "Normal").strip()

    if priority not in {"Normal", "Urgent", "Critical"}:
        priority = "Normal"
    if not all([mr_no, project_code, item_name]):
        return jsonify({"ok": False, "error": "MR number, project, and item name are required."}), 400

    try:
        qty = float(data.get("qty") or 0)
        estimated_cost = float(data.get("estimated_cost") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid quantity or cost."}), 400
    if not math.isfinite(qty) or qty <= 0 or not math.isfinite(estimated_cost) or estimated_cost < 0:
        return jsonify({"ok": False, "error": "Quantity must be positive and estimated cost must be finite and non-negative."}), 400

    actor = (session.get("username") or session.get("full_name") or "user").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute(
            """
            INSERT INTO ops_material_requests
            (mr_no, project_code, item_name, unit, qty, estimated_cost, priority, status, requested_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'Pending', %s)
            """,
            (mr_no, project_code, item_name, unit, qty, estimated_cost, priority, actor),
        )
        _write_ops_audit(cursor, "OPS_MR_CREATE", "Procurement", mr_no, f"{project_code} - {item_name}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/material-requests/<int:mr_id>/status", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_mr_status_api(mr_id):
    data = request.get_json(silent=True) or {}
    new_status = (data.get("status") or "").strip()
    if new_status not in {"Approved", "Rejected"}:
        return jsonify({"ok": False, "error": "Material requests can only be approved or rejected at this stage."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "material_request", mr_id)
        cursor.execute("SELECT mr_no, status FROM ops_material_requests WHERE id = %s FOR UPDATE", (mr_id,))
        record = cursor.fetchone()
        if not record:
            return jsonify({"ok": False, "error": "Material request not found."}), 404
        if record["status"] != "Pending":
            return jsonify({"ok": False, "error": f"A {record['status']} request cannot be decided again."}), 409
        cursor.execute(
            "UPDATE ops_material_requests SET status = %s WHERE id = %s AND status = 'Pending'",
            (new_status, mr_id),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The material request changed concurrently. Refresh and try again."}), 409
        _write_ops_audit(cursor, "OPS_MR_STATUS", "Procurement", record["mr_no"], f"Pending -> {new_status}")
        conn.commit()
        return jsonify({"ok": True, "status": new_status})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Material request decision failed.")
        if conn:
            conn.rollback()
        return jsonify({"ok": False, "error": "The request could not be updated. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/material-requests/<int:mr_id>/rfq", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_rfq_create_api(mr_id):
    data = request.get_json(silent=True) or {}
    rfq_no = " ".join(str(data.get("rfq_no") or "").strip().upper().split())
    due_raw = (data.get("quote_due_date") or "").strip()
    if not rfq_no or len(rfq_no) > 40:
        return jsonify({"ok": False, "error": "Enter a valid RFQ reference (40 characters or fewer)."}), 400
    try:
        quote_due_date = date.fromisoformat(due_raw) if due_raw else None
    except ValueError:
        return jsonify({"ok": False, "error": "Quotation deadline must use YYYY-MM-DD."}), 400
    if quote_due_date and quote_due_date < date.today():
        return jsonify({"ok": False, "error": "Quotation deadline cannot be in the past."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "material_request", mr_id)
        cursor.execute(
            "SELECT id, mr_no, project_code, status FROM ops_material_requests WHERE id = %s FOR UPDATE",
            (mr_id,),
        )
        mr = cursor.fetchone()
        if not mr:
            return jsonify({"ok": False, "error": "Material request not found."}), 404
        if mr["status"] != "Approved":
            return jsonify({"ok": False, "error": "Only approved material requests can be sent for quotation."}), 409

        cursor.execute(
            """
            INSERT INTO ops_procurement_rfqs
                (rfq_no, material_request_id, project_code, status, quote_due_date, issued_at, created_by)
            VALUES (%s, %s, %s, 'Issued', %s, NOW(), %s)
            """,
            (rfq_no, mr_id, mr["project_code"], quote_due_date, actor),
        )
        rfq_id = cursor.lastrowid
        cursor.execute(
            "UPDATE ops_material_requests SET status = 'RFQ Issued' WHERE id = %s AND status = 'Approved'",
            (mr_id,),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The material request changed before the RFQ was issued."}), 409
        _write_ops_audit(cursor, "OPS_RFQ_ISSUED", "Procurement", rfq_no, f"RFQ issued for {mr['mr_no']} / {mr['project_code']}")
        conn.commit()
        return jsonify({"ok": True, "id": rfq_id, "rfq_no": rfq_no, "status": "Issued"})
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("RFQ creation failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "RFQ reference or material request already exists."}), 409
        return jsonify({"ok": False, "error": "The RFQ could not be issued. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/rfqs/<int:rfq_id>/quotations", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_supplier_quote_create_api(rfq_id):
    data = request.get_json(silent=True) or {}
    quote_no = " ".join(str(data.get("quote_no") or "").strip().upper().split())
    payment_terms = " ".join(str(data.get("payment_terms") or "").strip().split()) or None
    notes = str(data.get("notes") or "").strip() or None
    try:
        supplier_id = int(data.get("supplier_id") or 0)
        quoted_qty = Decimal(str(data.get("quoted_qty")))
        unit_price = Decimal(str(data.get("unit_price")))
        tax_percent = Decimal(str(data.get("tax_percent") or "0"))
        delivery_days = int(data.get("delivery_days") or 0)
        valid_until = date.fromisoformat(str(data.get("valid_until") or ""))
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Enter valid supplier, quantity, price, tax, lead time and validity details."}), 400

    if (
        not quote_no or len(quote_no) > 60 or supplier_id <= 0
        or not quoted_qty.is_finite() or quoted_qty <= 0
        or not unit_price.is_finite() or unit_price < 0
        or not tax_percent.is_finite() or tax_percent < 0 or tax_percent > 100
        or delivery_days < 0 or delivery_days > 65535
        or (payment_terms and len(payment_terms) > 120)
        or (notes and len(notes) > 65535)
    ):
        return jsonify({"ok": False, "error": "Quotation details are outside the permitted limits."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            "SELECT id, project_code, status, quote_due_date, material_request_id FROM ops_procurement_rfqs WHERE id = %s FOR UPDATE",
            (rfq_id,),
        )
        rfq = cursor.fetchone()
        if not rfq:
            return jsonify({"ok": False, "error": "RFQ not found."}), 404
        _require_project_code(cursor, rfq["project_code"])
        if rfq["status"] != "Issued":
            return jsonify({"ok": False, "error": "Quotations can only be recorded against an open RFQ."}), 409
        if valid_until < date.today() or (rfq.get("quote_due_date") and valid_until < rfq["quote_due_date"]):
            return jsonify({"ok": False, "error": "The quotation must remain valid through the RFQ deadline."}), 400

        cursor.execute(
            "SELECT id, qty FROM ops_material_requests WHERE id = %s AND project_code = %s",
            (rfq["material_request_id"], rfq["project_code"]),
        )
        mr = cursor.fetchone()
        if not mr or quoted_qty < Decimal(str(mr["qty"])):
            return jsonify({"ok": False, "error": "The supplier must quote at least the requested quantity."}), 400

        cursor.execute(
            "SELECT id, name FROM contractors_suppliers WHERE id = %s AND type = 'Supplier' AND status = 'Active' LIMIT 1",
            (supplier_id,),
        )
        supplier = cursor.fetchone()
        if not supplier:
            return jsonify({"ok": False, "error": "Select an active supplier from the supplier register."}), 400

        cursor.execute(
            """
            INSERT INTO ops_supplier_quotations
                (rfq_id, supplier_id, supplier_name, quote_no, quoted_qty, unit_price,
                 tax_percent, delivery_days, valid_until, payment_terms, notes, status, submitted_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Submitted', %s)
            """,
            (rfq_id, supplier_id, supplier["name"], quote_no, quoted_qty, unit_price,
             tax_percent, delivery_days, valid_until, payment_terms, notes, actor),
        )
        quote_id = cursor.lastrowid
        _write_ops_audit(cursor, "OPS_QUOTE_RECEIVED", "Procurement", quote_no, f"Supplier {supplier['name']} quoted for RFQ #{rfq_id}")
        conn.commit()
        return jsonify({"ok": True, "id": quote_id, "status": "Submitted"})
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Supplier quotation creation failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Quotation reference already exists."}), 409
        return jsonify({"ok": False, "error": "The supplier quotation could not be saved. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/rfqs/<int:rfq_id>/award", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_rfq_award_api(rfq_id):
    data = request.get_json(silent=True) or {}
    po_no = " ".join(str(data.get("po_no") or "").strip().upper().split())
    try:
        quotation_id = int(data.get("quotation_id") or 0)
    except (TypeError, ValueError):
        quotation_id = 0
    if not po_no or len(po_no) > 40 or quotation_id <= 0:
        return jsonify({"ok": False, "error": "Select a quotation and enter a valid purchase order number."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT r.id, r.rfq_no, r.project_code, r.status, r.material_request_id,
                   m.mr_no, m.item_name, m.unit, m.qty, m.status AS request_status
            FROM ops_procurement_rfqs r
            JOIN ops_material_requests m ON m.id = r.material_request_id
            WHERE r.id = %s
            FOR UPDATE
            """,
            (rfq_id,),
        )
        rfq = cursor.fetchone()
        if not rfq:
            return jsonify({"ok": False, "error": "RFQ not found."}), 404
        _require_project_code(cursor, rfq["project_code"])
        if rfq["status"] != "Issued" or rfq["request_status"] != "RFQ Issued":
            return jsonify({"ok": False, "error": "This RFQ is no longer open for award."}), 409

        cursor.execute(
            """
            SELECT id, supplier_id, supplier_name, quote_no, quoted_qty,
                   unit_price, tax_percent, valid_until, status
            FROM ops_supplier_quotations
            WHERE id = %s AND rfq_id = %s
            FOR UPDATE
            """,
            (quotation_id, rfq_id),
        )
        quote = cursor.fetchone()
        if not quote or quote["status"] != "Submitted":
            return jsonify({"ok": False, "error": "Select an active quotation belonging to this RFQ."}), 400
        if quote["valid_until"] < date.today() or Decimal(str(quote["quoted_qty"])) < Decimal(str(rfq["qty"])):
            return jsonify({"ok": False, "error": "The selected quotation is expired or does not cover the requested quantity."}), 409

        requested_qty = Decimal(str(rfq["qty"]))
        unit_price = Decimal(str(quote["unit_price"]))
        tax_percent = Decimal(str(quote["tax_percent"]))
        subtotal = (requested_qty * unit_price).quantize(Decimal("0.01"))
        tax_amount = (subtotal * tax_percent / Decimal("100")).quantize(Decimal("0.01"))
        total_amount = subtotal + tax_amount

        cursor.execute(
            """
            INSERT INTO ops_purchase_orders
                (po_no, rfq_id, material_request_id, project_code, supplier_id,
                 supplier_name, status, subtotal, tax_amount, total_amount,
                 ordered_at, approved_by, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, 'Approved', %s, %s, %s, NOW(), %s, %s)
            """,
            (po_no, rfq_id, rfq["material_request_id"], rfq["project_code"],
             quote["supplier_id"], quote["supplier_name"], subtotal, tax_amount,
             total_amount, actor, actor),
        )
        po_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO ops_purchase_order_items
                (po_id, material_request_id, item_name, unit, ordered_qty,
                 received_qty, unit_price, tax_percent, line_subtotal, line_tax, line_total)
            VALUES (%s, %s, %s, %s, %s, 0, %s, %s, %s, %s, %s)
            """,
            (po_id, rfq["material_request_id"], rfq["item_name"], rfq["unit"],
             requested_qty, unit_price, tax_percent, subtotal, tax_amount, total_amount),
        )
        cursor.execute(
            "UPDATE ops_supplier_quotations SET status = 'Selected' WHERE id = %s AND status = 'Submitted'",
            (quotation_id,),
        )
        cursor.execute(
            "UPDATE ops_supplier_quotations SET status = 'Not Selected' WHERE rfq_id = %s AND id <> %s AND status = 'Submitted'",
            (rfq_id, quotation_id),
        )
        cursor.execute("UPDATE ops_procurement_rfqs SET status = 'Awarded', awarded_at = NOW() WHERE id = %s AND status = 'Issued'", (rfq_id,))
        cursor.execute(
            "UPDATE ops_material_requests SET status = 'PO Issued', po_ref = %s WHERE id = %s AND status = 'RFQ Issued'",
            (po_no, rfq["material_request_id"]),
        )
        _write_ops_audit(
            cursor, "OPS_PO_AWARDED", "Procurement", po_no,
            f"RFQ {rfq['rfq_no']} awarded to {quote['supplier_name']} / {quote['quote_no']} for {total_amount}",
        )
        conn.commit()
        return jsonify({"ok": True, "id": po_id, "po_no": po_no, "status": "Approved",
                        "subtotal": str(subtotal), "tax_amount": str(tax_amount), "total_amount": str(total_amount)})
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("RFQ award and purchase order creation failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Purchase order number already exists or the RFQ has already been awarded."}), 409
        return jsonify({"ok": False, "error": "The purchase order could not be issued. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/purchase-orders/<int:po_id>/goods-receipts", methods=["POST"])
@login_required
@ops_access_required
@module_required("store")
def ops_goods_receipt_create_api(po_id):
    data = request.get_json(silent=True) or {}
    grn_no = " ".join(str(data.get("grn_no") or "").strip().upper().split())
    delivery_note = " ".join(str(data.get("delivery_note") or "").strip().split()) or None
    notes = " ".join(str(data.get("notes") or "").strip().split()) or None
    try:
        quantity_received = Decimal(str(data.get("quantity_received")))
        quantity_accepted = Decimal(str(data.get("quantity_accepted")))
        quantity_rejected = Decimal(str(data.get("quantity_rejected") or "0"))
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Enter valid received, accepted and rejected quantities."}), 400
    if (
        not grn_no or len(grn_no) > 40 or (delivery_note and len(delivery_note) > 80)
        or (notes and len(notes) > 65535)
        or not quantity_received.is_finite() or not quantity_accepted.is_finite() or not quantity_rejected.is_finite()
        or quantity_received <= 0 or quantity_accepted < 0 or quantity_rejected < 0
        or quantity_accepted + quantity_rejected != quantity_received
    ):
        return jsonify({"ok": False, "error": "Received must be positive and accepted plus rejected must equal received."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "purchase_order", po_id)
        cursor.execute(
            """
            SELECT po.id, po.po_no, po.status, po.project_code,
                   poi.id AS po_item_id, poi.item_name, poi.unit, poi.ordered_qty,
                   poi.received_qty, poi.inventory_item_id, mr.id AS mr_id
            FROM ops_purchase_orders po
            JOIN ops_purchase_order_items poi ON poi.po_id = po.id
            JOIN ops_material_requests mr ON mr.id = poi.material_request_id
            WHERE po.id = %s
            FOR UPDATE
            """,
            (po_id,),
        )
        record = cursor.fetchone()
        if not record:
            return jsonify({"ok": False, "error": "Purchase order not found."}), 404
        if record["status"] not in {"Approved", "Partially Received"}:
            return jsonify({"ok": False, "error": "Only open purchase orders can receive goods."}), 409

        ordered_qty = Decimal(str(record["ordered_qty"]))
        previous_accepted = Decimal(str(record["received_qty"]))
        remaining = ordered_qty - previous_accepted
        if quantity_received > remaining:
            return jsonify({"ok": False, "error": f"Received quantity exceeds the outstanding quantity ({remaining})."}), 409
        new_accepted = previous_accepted + quantity_accepted
        if new_accepted > ordered_qty:
            return jsonify({"ok": False, "error": "Accepted quantity exceeds the outstanding order quantity."}), 409

        receipt_status = "Rejected" if quantity_accepted == 0 else ("Partially Accepted" if quantity_rejected > 0 else "Accepted")
        cursor.execute(
            """
            INSERT INTO ops_goods_receipts
                (grn_no, po_id, project_code, delivery_note, status, received_at, received_by, notes)
            VALUES (%s, %s, %s, %s, %s, NOW(), %s, %s)
            """,
            (grn_no, po_id, record["project_code"], delivery_note, receipt_status, actor, notes),
        )
        receipt_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO ops_goods_receipt_items
                (receipt_id, po_item_id, quantity_received, quantity_accepted, quantity_rejected, notes)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (receipt_id, record["po_item_id"], quantity_received, quantity_accepted, quantity_rejected, notes),
        )

        if quantity_accepted > 0:
            item_id = record.get("inventory_item_id")
            if item_id:
                cursor.execute(
                    "SELECT id, sku_code, project_code, stock_qty FROM ops_inventory_items WHERE id = %s FOR UPDATE",
                    (item_id,),
                )
                stock = cursor.fetchone()
                if not stock or stock["project_code"] != record["project_code"]:
                    conn.rollback()
                    return jsonify({"ok": False, "error": "The linked stock item is not available in this project."}), 409
            else:
                sku_code = f"PO-{record['po_item_id']}"
                cursor.execute(
                    """
                    INSERT INTO ops_inventory_items
                        (sku_code, project_code, item_name, category, unit, stock_qty,
                         reorder_level, warehouse_loc, updated_by)
                    VALUES (%s, %s, %s, 'Materials', %s, 0, 0, 'Main Yard', %s)
                    """,
                    (sku_code, record["project_code"], record["item_name"], record["unit"], actor),
                )
                item_id = cursor.lastrowid
                cursor.execute("UPDATE ops_purchase_order_items SET inventory_item_id = %s WHERE id = %s", (item_id, record["po_item_id"]))
                cursor.execute(
                    "SELECT id, sku_code, project_code, stock_qty FROM ops_inventory_items WHERE id = %s FOR UPDATE",
                    (item_id,),
                )
                stock = cursor.fetchone()

            before = Decimal(str(stock["stock_qty"]))
            after = before + quantity_accepted
            if after > Decimal("9999999999.99"):
                conn.rollback()
                return jsonify({"ok": False, "error": "The resulting stock exceeds the supported quantity range."}), 400
            cursor.execute(
                "UPDATE ops_inventory_items SET stock_qty = %s, last_checked_at = NOW(), updated_by = %s WHERE id = %s",
                (after, actor, item_id),
            )
            cursor.execute(
                """
                INSERT INTO ops_inventory_movements
                    (item_id, project_code, movement_type, quantity, quantity_before,
                     quantity_after, reference_no, reason, actor_user_id, created_by)
                VALUES (%s, %s, 'Receipt', %s, %s, %s, %s, %s, %s, %s)
                """,
                (item_id, record["project_code"], quantity_accepted, before, after,
                 grn_no, f"Accepted goods against purchase order {record['po_no']}"[:255],
                 session.get("user_id"), actor),
            )

        cursor.execute(
            "UPDATE ops_purchase_order_items SET received_qty = %s WHERE id = %s AND received_qty = %s",
            (new_accepted, record["po_item_id"], record["received_qty"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The purchase order quantity changed concurrently. Refresh and try again."}), 409

        po_status = "Received" if new_accepted == ordered_qty else ("Partially Received" if new_accepted > 0 else "Approved")
        mr_status = "Received" if po_status == "Received" else ("Partially Received" if po_status == "Partially Received" else "PO Issued")
        cursor.execute("UPDATE ops_purchase_orders SET status = %s WHERE id = %s", (po_status, po_id))
        cursor.execute("UPDATE ops_material_requests SET status = %s WHERE id = (SELECT material_request_id FROM ops_purchase_orders WHERE id = %s)", (mr_status, po_id))
        _write_ops_audit(
            cursor, "OPS_GOODS_RECEIPT", "Procurement & Inventory", grn_no,
            f"PO {record['po_no']}: received {quantity_received}, accepted {quantity_accepted}, rejected {quantity_rejected}",
        )
        conn.commit()
        return jsonify({"ok": True, "id": receipt_id, "status": receipt_status,
                        "purchase_order_status": po_status, "material_request_status": mr_status})
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Goods receipt and inventory posting failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Goods receipt number already exists."}), 409
        return jsonify({"ok": False, "error": "Goods could not be received. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@ops_overview_bp.route("/api/purchase-orders/<int:po_id>/supplier-invoice", methods=["POST"])
@login_required
@ops_access_required
@module_required("procurement")
def ops_supplier_invoice_match_api(po_id):
    data = request.get_json(silent=True) or {}
    invoice_no = " ".join(str(data.get("supplier_invoice_no") or "").strip().upper().split())
    notes = " ".join(str(data.get("notes") or "").strip().split()) or None
    try:
        invoice_date = date.fromisoformat(str(data.get("invoice_date") or ""))
        due_raw = str(data.get("due_date") or "").strip()
        due_date = date.fromisoformat(due_raw) if due_raw else None
        invoice_amount = Decimal(str(data.get("invoice_amount")))
    except (InvalidOperation, TypeError, ValueError):
        return jsonify({"ok": False, "error": "Enter a valid invoice reference, dates and amount."}), 400

    if (
        not invoice_no or len(invoice_no) > 60
        or not invoice_amount.is_finite() or invoice_amount <= 0
        or invoice_amount > Decimal("9999999999999.99")
        or invoice_amount.quantize(Decimal("0.01")) != invoice_amount
        or (due_date and due_date < invoice_date)
        or (notes and len(notes) > 65535)
    ):
        return jsonify({"ok": False, "error": "Supplier invoice details are outside the permitted limits."}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120]
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "purchase_order", po_id)
        cursor.execute(
            """
            SELECT id, po_no, project_code, supplier_id, supplier_name,
                   status, subtotal, tax_amount, total_amount
            FROM ops_purchase_orders
            WHERE id = %s
            FOR UPDATE
            """,
            (po_id,),
        )
        po = cursor.fetchone()
        if not po:
            return jsonify({"ok": False, "error": "Purchase order not found."}), 404
        if po["status"] != "Received":
            return jsonify({"ok": False, "error": "Supplier invoices can only be matched after the purchase order is fully received and accepted."}), 409

        cursor.execute(
            """
            SELECT COALESCE(SUM(ordered_qty), 0) AS ordered_qty,
                   COALESCE(SUM(received_qty), 0) AS accepted_qty
            FROM ops_purchase_order_items
            WHERE po_id = %s
            """,
            (po_id,),
        )
        quantities = cursor.fetchone() or {}
        ordered_qty = Decimal(str(quantities.get("ordered_qty") or 0))
        accepted_qty = Decimal(str(quantities.get("accepted_qty") or 0))
        if ordered_qty <= 0 or accepted_qty != ordered_qty:
            return jsonify({"ok": False, "error": "The purchase order does not yet have a complete accepted goods receipt."}), 409

        expected_amount = Decimal(str(po["total_amount"])).quantize(Decimal("0.01"))
        if abs(invoice_amount - expected_amount) > Decimal("0.01"):
            return jsonify({
                "ok": False,
                "error": f"Invoice amount must match the approved PO total of {expected_amount} PKR.",
            }), 409

        cursor.execute(
            """
            SELECT id
            FROM ops_supplier_invoices
            WHERE purchase_order_id = %s OR supplier_invoice_no = %s
            LIMIT 1
            FOR UPDATE
            """,
            (po_id, invoice_no),
        )
        if cursor.fetchone():
            return jsonify({"ok": False, "error": "This purchase order or supplier invoice number has already been matched."}), 409

        finance_notes = (
            f"Supplier: {po['supplier_name']}; PO: {po['po_no']}; "
            f"Project: {po['project_code']}; Supplier invoice: {invoice_no}. "
            f"{notes or ''}"
        ).strip()
        cursor.execute(
            """
            INSERT INTO finance_transactions
                (entry_date, month_label, entry_type, category, title, amount, status, notes)
            VALUES (%s, %s, 'Expense', 'Materials Procurement', %s, %s, 'Pending', %s)
            """,
            (
                invoice_date,
                invoice_date.strftime("%b %Y"),
                f"Supplier invoice {invoice_no} / {po['po_no']}",
                invoice_amount,
                finance_notes[:65535],
            ),
        )
        finance_transaction_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO ops_supplier_invoices
                (supplier_invoice_no, purchase_order_id, project_code, supplier_id,
                 supplier_name, invoice_date, due_date, invoice_amount, status,
                 finance_transaction_id, matched_at, notes, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'Matched', %s, NOW(), %s, %s)
            """,
            (
                invoice_no, po_id, po["project_code"], po["supplier_id"],
                po["supplier_name"], invoice_date, due_date, invoice_amount,
                finance_transaction_id, notes, actor,
            ),
        )
        invoice_id = cursor.lastrowid
        _write_ops_audit(
            cursor, "OPS_SUPPLIER_INVOICE_MATCHED", "Procurement & Finance",
            invoice_no,
            f"Matched invoice to PO {po['po_no']} at {invoice_amount} PKR; finance entry {finance_transaction_id} awaits clearance.",
        )
        conn.commit()
        return jsonify({
            "ok": True,
            "id": invoice_id,
            "finance_transaction_id": finance_transaction_id,
            "status": "Matched",
            "finance_status": "Pending",
        })
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Supplier invoice matching failed.")
        if conn:
            conn.rollback()
        if getattr(exc, "errno", None) == 1062:
            return jsonify({"ok": False, "error": "Supplier invoice or purchase order has already been matched."}), 409
        return jsonify({"ok": False, "error": "Supplier invoice could not be matched. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()



@ops_overview_bp.route("/inventory", methods=["GET"])
@login_required
@ops_access_required
@module_required("store")
def ops_inventory_page():
    selected_project = (request.args.get("project") or "ALL").strip()
    conn = None
    cursor = None
    db_connected = False
    items = []
    movements = []
    projects = []
    unread_alerts_count = 0

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        projects, allowed_codes, _ = _project_scope(cursor, selected_project)

        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_overview_alerts WHERE is_read = 0"
        )
        unread_alerts_count = int((cursor.fetchone() or {}).get("cnt") or 0)

        scope_sql, scope_params = _project_filter_sql(allowed_codes)
        cursor.execute(
            f"SELECT * FROM ops_inventory_items WHERE {scope_sql} ORDER BY id DESC",
            scope_params,
        )
        items = cursor.fetchall() or []

        movement_scope_sql, movement_scope_params = _project_filter_sql(
            allowed_codes, column="m.project_code"
        )
        cursor.execute(
            f"""
            SELECT m.movement_type, m.quantity, m.quantity_before, m.quantity_after,
                   m.reference_no, m.reason, m.created_by, m.created_at,
                   i.sku_code, i.item_name, i.unit, m.project_code
            FROM ops_inventory_movements m
            JOIN ops_inventory_items i ON i.id = m.item_id
            WHERE {movement_scope_sql}
            ORDER BY m.created_at DESC, m.id DESC
            LIMIT 100
            """,
            movement_scope_params,
        )
        movements = cursor.fetchall() or []
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Could not load inventory items.")
        flash("Could not load inventory items. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    total_items = len(items)
    low_stock_cnt = sum(
        1 for i in items if float(i.get("stock_qty") or 0) <= float(i.get("reorder_level") or 0)
    )
    out_of_stock_cnt = sum(1 for i in items if float(i.get("stock_qty") or 0) <= 0)
    total_qty = sum(float(i.get("stock_qty") or 0) for i in items)

    return render_template(
        "operations/inventory.html",
        company=get_company_settings(),
        active_nav="inventory",
        db_connected=db_connected,
        projects=projects,
        selected_project=selected_project,
        items=items,
        movements=movements,
        unread_alerts_count=unread_alerts_count,
        inventory_summary={
            "total_skus": total_items,
            "low_stock": low_stock_cnt,
            "out_of_stock": out_of_stock_cnt,
            "total_qty": total_qty,
        },
    )


@ops_overview_bp.route("/api/inventory", methods=["POST"])
@login_required
@ops_access_required
@module_required("store")
def ops_inventory_create_api():
    data = request.get_json(silent=True) or {}
    sku_code = (data.get("sku_code") or "").strip()
    project_code = (data.get("project_code") or "").strip()
    item_name = (data.get("item_name") or "").strip()
    category = (data.get("category") or "General").strip()
    unit = (data.get("unit") or "Nos").strip()
    warehouse_loc = (data.get("warehouse_loc") or "Main Yard").strip()

    if not all([sku_code, project_code, item_name]):
        return jsonify({"ok": False, "error": "SKU code, project, and item name are required."}), 400
    if (
        len(sku_code) > 40 or len(project_code) > 40 or len(item_name) > 200
        or len(category) > 80 or len(unit) > 24 or len(warehouse_loc) > 100
    ):
        return jsonify({"ok": False, "error": "One or more inventory fields exceed the permitted length."}), 400
    try:
        stock_qty = _inventory_decimal(data.get("stock_qty"), default="0")
        reorder_level = _inventory_decimal(data.get("reorder_level"), default="0")
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120] or "system"
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute(
            """
            INSERT INTO ops_inventory_items
            (sku_code, project_code, item_name, category, unit, stock_qty,
             reorder_level, warehouse_loc, last_checked_at, updated_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s)
            """,
            (
                sku_code, project_code, item_name, category, unit,
                stock_qty, reorder_level, warehouse_loc, actor,
            ),
        )
        item_id = cursor.lastrowid
        if stock_qty > 0:
            cursor.execute(
                """
                INSERT INTO ops_inventory_movements
                    (item_id, project_code, movement_type, quantity,
                     quantity_before, quantity_after, reason, actor_user_id, created_by)
                VALUES (%s, %s, 'Opening', %s, 0, %s, %s, %s, %s)
                """,
                (
                    item_id, project_code, stock_qty, stock_qty,
                    "Opening balance at SKU creation", session.get("user_id"), actor,
                ),
            )
        _write_ops_audit(
            cursor, "OPS_INV_CREATE", "Inventory", sku_code,
            f"{project_code} - {item_name}; opening quantity {stock_qty}",
        )
        conn.commit()
        return jsonify({"ok": True, "item_id": item_id})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/inventory/<int:item_id>/adjust", methods=["POST"])
@login_required
@ops_access_required
@module_required("store")
def ops_inventory_adjust_api(item_id):
    data = request.get_json(silent=True) or {}
    mode = (data.get("mode") or "set").strip()  # set | issue | receive
    reason = " ".join(str(data.get("reason") or "").strip().split())
    reference_no = (data.get("reference_no") or "").strip() or None
    actor = str(session.get("username") or session.get("full_name") or "user").strip()[:120] or "system"

    if mode not in {"set", "issue", "receive"}:
        return jsonify({"ok": False, "error": "Invalid inventory adjustment mode."}), 400
    try:
        qty = _inventory_decimal(data.get("qty"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if mode in {"issue", "receive"} and qty == 0:
        return jsonify({"ok": False, "error": "Issue and receipt quantities must be greater than zero."}), 400
    if mode == "set" and len(reason) < 5:
        return jsonify({"ok": False, "error": "Enter a reason of at least five characters for a stock count adjustment."}), 400
    if len(reason) > 255 or (reference_no and len(reference_no) > 80):
        return jsonify({"ok": False, "error": "Reason or reference exceeds the permitted length."}), 400
    if not reason:
        reason = "Stock receipt" if mode == "receive" else "Material issued to site"

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "inventory_item", item_id)
        cursor.execute(
            "SELECT id, sku_code, project_code, stock_qty FROM ops_inventory_items WHERE id = %s FOR UPDATE",
            (item_id,),
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"ok": False, "error": "Item not found."}), 404

        current_qty = _inventory_decimal(row.get("stock_qty"))
        if mode == "issue":
            if qty > current_qty:
                conn.rollback()
                return jsonify({"ok": False, "error": "Issued quantity exceeds available stock."}), 409
            new_qty = current_qty - qty
            movement_type = "Issue"
            activity_msg = f"Site issue ({row['sku_code']}): -{qty}"
        elif mode == "receive":
            new_qty = current_qty + qty
            movement_type = "Receipt"
            activity_msg = f"Stock receipt ({row['sku_code']}): +{qty}"
        else:
            new_qty = qty
            movement_type = "Adjustment"
            activity_msg = f"Stock count adjustment ({row['sku_code']}): {current_qty} -> {new_qty}"

        if new_qty > Decimal("9999999999.99"):
            conn.rollback()
            return jsonify({"ok": False, "error": "The resulting stock exceeds the supported quantity range."}), 400
        movement_qty = abs(new_qty - current_qty)
        if movement_qty == 0:
            conn.rollback()
            return jsonify({"ok": False, "error": "The counted quantity is unchanged; no adjustment was recorded."}), 409

        cursor.execute(
            """
            UPDATE ops_inventory_items
            SET stock_qty = %s, last_checked_at = NOW(), updated_by = %s
            WHERE id = %s
            """,
            (new_qty, actor, item_id),
        )
        cursor.execute(
            """
            INSERT INTO ops_inventory_movements
                (item_id, project_code, movement_type, quantity,
                 quantity_before, quantity_after, reference_no, reason,
                 actor_user_id, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                item_id, row["project_code"], movement_type, movement_qty,
                current_qty, new_qty, reference_no, reason,
                session.get("user_id"), actor,
            ),
        )
        cursor.execute(
            """
            INSERT INTO ops_overview_activities (project_code, module_tag, activity_text, tone)
            VALUES (%s, 'Inventory', %s, 'info')
            """,
            (row["project_code"], activity_msg[:180]),
        )
        _write_ops_audit(
            cursor, "OPS_INV_ADJUST", "Inventory", row["sku_code"],
            f"{movement_type}: {current_qty} -> {new_qty}; {reason}; reference={reference_no or '-'}",
        )
        conn.commit()
        return jsonify({
            "ok": True,
            "movement_type": movement_type,
            "quantity_before": str(current_qty),
            "quantity_after": str(new_qty),
        })
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/quality-safety", methods=["GET"])
@login_required
@ops_access_required
@module_required("quality_safety")
def ops_quality_safety_page():
    selected_project = (request.args.get("project") or "ALL").strip()
    conn = None
    cursor = None
    db_connected = False
    logs = []
    projects = []
    unread_alerts_count = 0

    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        db_connected = True

        projects, allowed_codes, _ = _project_scope(cursor, selected_project)

        cursor.execute(
            "SELECT COUNT(*) AS cnt FROM ops_overview_alerts WHERE is_read = 0"
        )
        unread_alerts_count = int((cursor.fetchone() or {}).get("cnt") or 0)

        scope_sql, scope_params = _project_filter_sql(allowed_codes)
        cursor.execute(
            f"SELECT * FROM ops_quality_safety_logs WHERE {scope_sql} ORDER BY log_date DESC, id DESC",
            scope_params,
        )
        logs = cursor.fetchall() or []
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Could not load quality and safety logs.")
        flash("Could not load quality and safety logs. Please try again.", "danger")
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()

    open_cnt = sum(1 for l in logs if l.get("status") == "Open")
    in_progress_cnt = sum(1 for l in logs if l.get("status") == "In Progress")
    high_crit_cnt = sum(1 for l in logs if l.get("severity") in ("High", "Critical") and l.get("status") != "Closed")
    closed_cnt = sum(1 for l in logs if l.get("status") == "Closed")

    return render_template(
        "operations/quality_safety.html",
        company=get_company_settings(),
        active_nav="quality_safety",
        db_connected=db_connected,
        projects=projects,
        selected_project=selected_project,
        logs=logs,
        unread_alerts_count=unread_alerts_count,
        qs_summary={
            "total": len(logs),
            "open": open_cnt,
            "in_progress": in_progress_cnt,
            "high_critical": high_crit_cnt,
            "closed": closed_cnt,
        },
    )


@ops_overview_bp.route("/api/quality-safety", methods=["POST"])
@login_required
@ops_access_required
@module_required("quality_safety")
def ops_qs_create_api():
    data = request.get_json(silent=True) or {}
    log_no = (data.get("log_no") or "").strip()
    project_code = (data.get("project_code") or "").strip()
    log_type = (data.get("log_type") or "Site Log").strip()
    title = (data.get("title") or "").strip()
    details = (data.get("details") or "").strip()
    severity = (data.get("severity") or "Low").strip()
    raw_log_date = (data.get("log_date") or datetime.now().strftime("%Y-%m-%d")).strip()
    try:
        datetime.strptime(raw_log_date, "%Y-%m-%d")
        log_date = raw_log_date
    except ValueError:
        return jsonify({"ok": False, "error": "Log date must use YYYY-MM-DD."}), 400

    if log_type not in {"Quality Check", "Safety Incident", "Near Miss", "Site Log"}:
        log_type = "Site Log"
    if severity not in {"Low", "Medium", "High", "Critical"}:
        severity = "Low"
    if not all([log_no, project_code, title]):
        return jsonify({"ok": False, "error": "Log number, project, and title are required."}), 400

    actor = (session.get("username") or session.get("full_name") or "user").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute(
            """
            INSERT INTO ops_quality_safety_logs
            (log_no, project_code, log_type, title, details, severity, status, reported_by, log_date)
            VALUES (%s, %s, %s, %s, %s, %s, 'Open', %s, %s)
            """,
            (log_no, project_code, log_type, title, details, severity, actor, log_date),
        )
        cursor.execute(
            """
            INSERT INTO ops_overview_activities (project_code, module_tag, activity_text, tone)
            VALUES (%s, 'QA/HSE', %s, %s)
            """,
            (
                project_code,
                f"{log_type}: {title[:160]}",
                "warn" if severity in ("High", "Critical") else "info",
            ),
        )
        _write_ops_audit(cursor, "OPS_QS_CREATE", "Quality & Safety", log_no, f"{log_type} ({severity}) - {title}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()


@ops_overview_bp.route("/api/quality-safety/<int:log_id>/status", methods=["POST"])
@login_required
@ops_access_required
@module_required("quality_safety")
def ops_qs_status_api(log_id):
    data = request.get_json(silent=True) or {}
    new_status = (data.get("status") or "").strip()
    if new_status not in {"Open", "In Progress", "Closed"}:
        return jsonify({"ok": False, "error": "Invalid status."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "quality_safety_log", log_id)
        cursor.execute(
            "UPDATE ops_quality_safety_logs SET status = %s WHERE id = %s",
            (new_status, log_id),
        )
        _write_ops_audit(cursor, "OPS_QS_STATUS", "Quality & Safety", f"QSL-{log_id}", f"Status set to {new_status}")
        conn.commit()
        return jsonify({"ok": True})
    except HTTPException:
        raise
    except Exception:
        current_app.logger.exception("Operational database operation failed.")
        if conn:
            try:
                conn.rollback()
            except HTTPException:
                raise
            except Exception:
                pass
        return jsonify({"ok": False, "error": "The operation could not be completed. Please try again."}), 500
    finally:
        if cursor:
            cursor.close()
        if conn and conn.is_connected():
            conn.close()
