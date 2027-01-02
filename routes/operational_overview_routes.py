from datetime import date, datetime
import math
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
    avg_planned = round(sum(float(t.get("planned_pct") or 0) for t in tasks) / total_tasks, 1) if total_tasks else 0
    avg_actual = round(sum(float(t.get("actual_pct") or 0) for t in tasks) / total_tasks, 1) if total_tasks else 0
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
        unread_alerts_count=unread_alerts_count,
        schedule_summary={
            "total": total_tasks,
            "avg_planned": avg_planned,
            "avg_actual": avg_actual,
            "delayed": delayed_tasks,
            "completed": completed_tasks,
        },
    )


@ops_overview_bp.route("/api/schedule-tasks", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_schedule_task_create_api():
    data = request.get_json(silent=True) or {}
    task_code = (data.get("task_code") or "").strip()
    project_code = (data.get("project_code") or "").strip()
    wbs_code = (data.get("wbs_code") or "1.0").strip()
    task_title = (data.get("task_title") or "").strip()
    owner_role = (data.get("owner_role") or "Planning Engineer").strip()
    start_date = (data.get("start_date") or "").strip()
    due_date = (data.get("due_date") or "").strip()

    if not all([task_code, project_code, task_title, start_date, due_date]):
        return jsonify({"ok": False, "error": "Task code, project, title, and dates are required."}), 400
    if len(task_code) > 40 or len(project_code) > 40 or len(wbs_code) > 40 or len(task_title) > 200 or len(owner_role) > 80:
        return jsonify({"ok": False, "error": "One or more schedule fields exceed the permitted length."}), 400
    try:
        planned_pct = float(data.get("planned_pct") or 0)
        actual_pct = float(data.get("actual_pct") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid progress percentage."}), 400
    if (
        not math.isfinite(planned_pct) or not math.isfinite(actual_pct)
        or not 0 <= planned_pct <= 100 or not 0 <= actual_pct <= 100
    ):
        return jsonify({"ok": False, "error": "Progress percentages must be between 0 and 100."}), 400
    try:
        parsed_start = datetime.strptime(start_date, "%Y-%m-%d").date()
        parsed_due = datetime.strptime(due_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"ok": False, "error": "Task dates must use YYYY-MM-DD."}), 400
    if parsed_start > parsed_due:
        return jsonify({"ok": False, "error": "Task due date cannot be before its start date."}), 400
    status = _derive_schedule_status(actual_pct, parsed_due)

    actor = (session.get("username") or session.get("full_name") or "user").strip()
    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_project_code(cursor, project_code)
        cursor.execute(
            """
            INSERT INTO ops_schedule_tasks
            (task_code, project_code, wbs_code, task_title, owner_role,
             start_date, due_date, planned_pct, actual_pct, status, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (task_code, project_code, wbs_code, task_title, owner_role,
             start_date, due_date, planned_pct, actual_pct, status, actor),
        )
        _write_ops_audit(
            cursor, "OPS_SCHEDULE_CREATE", "Planning & Scheduling", task_code,
            f"{project_code} - {task_title}; {actual_pct}% ({status})",
        )
        conn.commit()
        return jsonify({"ok": True, "status": status})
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


@ops_overview_bp.route("/api/schedule-tasks/<int:task_id>/progress", methods=["POST"])
@login_required
@ops_access_required
@module_required("schedule")
def ops_schedule_task_progress_api(task_id):
    data = request.get_json(silent=True) or {}
    try:
        actual_pct = float(data.get("actual_pct"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid actual percentage."}), 400
    if not math.isfinite(actual_pct) or not 0 <= actual_pct <= 100:
        return jsonify({"ok": False, "error": "Actual percentage must be between 0 and 100."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "schedule_task", task_id)
        cursor.execute(
            "SELECT task_code, due_date, actual_pct FROM ops_schedule_tasks WHERE id = %s FOR UPDATE",
            (task_id,),
        )
        task = cursor.fetchone()
        if not task:
            return jsonify({"ok": False, "error": "Schedule task not found."}), 404
        status = _derive_schedule_status(actual_pct, task["due_date"])
        cursor.execute(
            "UPDATE ops_schedule_tasks SET actual_pct = %s, status = %s WHERE id = %s",
            (actual_pct, status, task_id),
        )
        _write_ops_audit(
            cursor, "OPS_SCHEDULE_PROGRESS", "Planning & Scheduling",
            task["task_code"], f"{task.get('actual_pct')}% -> {actual_pct}% ({status})",
        )
        conn.commit()
        return jsonify({"ok": True, "status": status})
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
            f"SELECT * FROM ops_material_requests WHERE {scope_sql} ORDER BY id DESC",
            scope_params,
        )
        requests_list = cursor.fetchall() or []
    except HTTPException:
        raise
    except Exception as exc:
        current_app.logger.exception("Could not load material requests.")
        flash("Could not load material requests. Please try again.", "danger")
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
        selected_project=selected_project,
        requests_list=requests_list,
        unread_alerts_count=unread_alerts_count,
        procurement_summary={
            "total": len(requests_list),
            "pending": pending_cnt,
            "approved": approved_cnt,
            "po_issued": po_cnt,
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
    po_ref = (data.get("po_ref") or "").strip() or None

    if new_status not in {"Approved", "PO Issued", "Rejected"}:
        return jsonify({"ok": False, "error": "Invalid material request decision."}), 400
    if po_ref and len(po_ref) > 60:
        return jsonify({"ok": False, "error": "Purchase order reference must be 60 characters or fewer."}), 400

    conn = None
    cursor = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor(dictionary=True)
        _require_record_project(cursor, "material_request", mr_id)
        cursor.execute(
            "SELECT mr_no, status, po_ref FROM ops_material_requests WHERE id = %s FOR UPDATE",
            (mr_id,),
        )
        record = cursor.fetchone()
        if not record:
            return jsonify({"ok": False, "error": "Material request not found."}), 404
        previous = record["status"]
        allowed = {
            "Pending": {"Approved", "Rejected"},
            "Approved": {"PO Issued", "Rejected"},
            "PO Issued": set(),
            "Rejected": set(),
        }
        if new_status not in allowed.get(previous, set()):
            return jsonify({"ok": False, "error": f"Cannot change a {previous} request to {new_status}."}), 409
        effective_po_ref = po_ref or record.get("po_ref")
        if new_status == "PO Issued" and not effective_po_ref:
            return jsonify({"ok": False, "error": "Enter the purchase order reference before issuing the order."}), 400

        cursor.execute(
            """
            UPDATE ops_material_requests SET status = %s, po_ref = %s
            WHERE id = %s AND status = %s
            """,
            (new_status, effective_po_ref, mr_id, previous),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return jsonify({"ok": False, "error": "The material request changed concurrently. Refresh and try again."}), 409
        _write_ops_audit(
            cursor, "OPS_MR_STATUS", "Procurement", record["mr_no"],
            f"{previous} -> {new_status}; PO: {effective_po_ref or '-'}",
        )
        conn.commit()
        return jsonify({"ok": True, "status": new_status, "po_ref": effective_po_ref})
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
