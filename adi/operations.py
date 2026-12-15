"""Branch-scoped operational workflows; never exposes records publicly."""
from datetime import date
from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from .core import db, require_roles, scope_branch, audit

bp = Blueprint("operations", __name__)
ROLES = ("admin", "manager", "supervisor", "lead", "staff")
ELEVATED = ROLES[:-1]
KINDS = {
    "handover": ("AM", "PM", "Between"),
    "checklist": ("Opening", "Closing", "Cleaning"),
    "ticket": ("Maintenance", "Incident"),
    "schedule": ("AM", "PM", "Between", "Attendance exception"),
    "stock": ("Inventory", "Waste", "Expiry"),
    "quality": ("Training", "Service", "Feedback"),
}

def init_schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS ops_records (
      id INTEGER PRIMARY KEY,
      branch_id TEXT NOT NULL REFERENCES branches(id),
      kind TEXT NOT NULL,
      category TEXT NOT NULL,
      applies_on TEXT NOT NULL,
      title TEXT NOT NULL,
      note TEXT NOT NULL,
      assignee_id INTEGER REFERENCES users(id),
      created_by INTEGER NOT NULL REFERENCES users(id),
      status TEXT NOT NULL DEFAULT 'open'
        CHECK(status IN ('open','acknowledged','closed')),
      acknowledged_by INTEGER REFERENCES users(id),
      acknowledged_at TEXT,
      closed_at TEXT,
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS ops_records_branch_id
      ON ops_records(branch_id, kind, applies_on);
    """)

def value(key, limit, required=True):
    v = request.form.get(key, "").strip()
    if len(v) > limit or (required and not v):
        abort(400, f"Invalid {key}")
    return v

def assignee_for_branch(branch, raw_assignee):
    if not raw_assignee:
        return None
    if not raw_assignee.isascii() or not raw_assignee.isdecimal():
        abort(400, "Invalid assignee")
    assignee = int(raw_assignee)
    if assignee >= 2**63 or not db().execute(
        "SELECT id FROM users WHERE id=? AND branch_id=? AND active=1", (assignee, branch)
    ).fetchone():
        abort(400, "Assignee is not in this branch")
    return assignee

def get_record(branch, record_id):
    row = db().execute("SELECT * FROM ops_records WHERE branch_id=? AND id=?", (branch, record_id)).fetchone()
    if row is None:
        abort(404)
    return row

@bp.get("/operations")
@require_roles(*ROLES)
def index():
    branch = scope_branch()
    kind = request.args.get("kind", "")
    state = request.args.get("status", "")
    q = request.args.get("q", "").strip()[:100]
    if kind and kind not in KINDS or state and state not in ("open","acknowledged","closed"):
        abort(400)
    sql = """SELECT r.*, u.username AS assignee
      FROM ops_records r LEFT JOIN users u ON r.assignee_id=u.id AND u.branch_id=r.branch_id
      WHERE r.branch_id=?"""
    params = [branch]
    if g.user["role"] == "staff":
        sql += " AND (r.created_by=? OR r.assignee_id=?)"
        params.extend([g.user["id"], g.user["id"]])
    if kind:
        sql += " AND r.kind=?"
        params.append(kind)
    if state:
        sql += " AND r.status=?"
        params.append(state)
    if q:
        sql += " AND instr(lower(r.title || ' ' || r.note), lower(?))>0"
        params.append(q)
    records = db().execute(sql + " ORDER BY r.applies_on DESC, r.id DESC LIMIT 100", params).fetchall()
    members = db().execute("SELECT id, username FROM users WHERE branch_id=? AND active=1 ORDER BY username", (branch,)).fetchall() if g.user["role"] in ELEVATED else []
    return render_template("operations/index.html", branch=branch, kinds=KINDS, kind=kind,
      status=state, q=q, records=records, members=members, today=date.today().isoformat(),
      elevated=g.user["role"] in ELEVATED)

@bp.post("/operations/records")
@require_roles(*ROLES)
def create():
    branch = scope_branch()
    kind = value("kind", 20)
    category = value("category", 35)
    if kind not in KINDS or category not in KINDS[kind]:
        abort(400, "Invalid record type")
    if g.user["role"] == "staff" and kind not in ("handover", "ticket"):
        abort(403)
    try:
        day = date.fromisoformat(value("applies_on", 10))
    except ValueError:
        abort(400, "Invalid date")
    assignee = None
    raw_assignee = value("assignee_id", 12, False)
    if raw_assignee:
        if g.user["role"] not in ELEVATED:
            abort(403)
        assignee = assignee_for_branch(branch, raw_assignee)
    conn = db()
    cur = conn.execute("""INSERT INTO ops_records
       (branch_id,kind,category,applies_on,title,note,assignee_id,created_by)
       VALUES (?,?,?,?,?,?,?,?)""",
       (branch, kind, category, day.isoformat(), value("title",120), value("note",3000,False), assignee, g.user["id"]))
    audit("ops.create", branch, f"{kind}:{cur.lastrowid}")
    conn.commit()
    return redirect(url_for("operations.index", branch=branch, kind=kind), 303)

@bp.post("/operations/records/<int:record_id>/<action>")
@require_roles(*ROLES)
def transition(record_id, action):
    branch = scope_branch()
    if record_id >= 2**63:
        abort(404)
    row = get_record(branch, record_id)
    uid = g.user["id"]
    conn = db()
    if action == "acknowledge":
        if row["assignee_id"] != uid:
            abort(403)
        cur = conn.execute("""UPDATE ops_records SET status='acknowledged',
          acknowledged_by=?, acknowledged_at=CURRENT_TIMESTAMP
          WHERE id=? AND branch_id=? AND status='open' AND assignee_id=?""", (uid, record_id, branch, uid))
    elif action == "assign":
        if g.user["role"] not in ELEVATED:
            abort(403)
        assignee = assignee_for_branch(branch, value("assignee_id", 12))
        cur = conn.execute("""UPDATE ops_records SET assignee_id=?
          WHERE id=? AND branch_id=? AND status='open'""", (assignee, record_id, branch))
    elif action == "close":
        if g.user["role"] not in ELEVATED:
            abort(403)
        cur = conn.execute("""UPDATE ops_records SET status='closed', closed_at=CURRENT_TIMESTAMP
          WHERE id=? AND branch_id=? AND (status='acknowledged' OR (status='open' AND assignee_id IS NULL))""", (record_id, branch))
    else:
        abort(404)
    if cur.rowcount != 1:
        abort(409, "This record is not available for that action")
    audit(f"ops.{action}", branch, str(record_id))
    conn.commit()
    return redirect(url_for("operations.index", branch=branch, kind=row["kind"]), 303)
