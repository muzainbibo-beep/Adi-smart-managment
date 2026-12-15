import functools
import secrets
import sqlite3
from flask import abort, current_app, g, redirect, request, session, url_for

ROLES = ("admin", "manager", "supervisor", "lead", "staff")

def db():
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE"], timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        g.db = conn
    return g.db

def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()

def init_schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS branches(id TEXT PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
      password_hash TEXT NOT NULL, role TEXT NOT NULL
        CHECK(role IN ('admin','manager','supervisor','lead','staff')),
      branch_id TEXT REFERENCES branches(id), active INTEGER NOT NULL DEFAULT 1,
      CHECK(role='admin' OR branch_id IS NOT NULL)
    );
    CREATE TABLE IF NOT EXISTS audit_log(
      id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), action TEXT NOT NULL,
      branch_id TEXT REFERENCES branches(id), detail TEXT NOT NULL,
      created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS login_attempts(
      bucket TEXT PRIMARY KEY, attempt_count INTEGER NOT NULL, since INTEGER NOT NULL
    );
    """)

def load_user():
    uid = session.get("uid")
    g.user = None if uid is None else db().execute(
        "SELECT id, username, role, branch_id FROM users WHERE id=? AND active=1",(uid,)
    ).fetchone()
    if uid is not None and g.user is None:
        session.clear()

def require_roles(*roles):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            if g.user is None:
                if request.method == "GET":
                    return redirect(url_for("main.login"))
                abort(401)
            if roles and g.user["role"] not in roles:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorator

def scope_branch(explicit=None):
    if g.user is None:
        abort(401)
    branch = (explicit if explicit is not None else
        request.form.get("branch") or request.args.get("branch") or g.user["branch_id"])
    if g.user["role"] != "admin" and branch != g.user["branch_id"]:
        abort(403)
    if branch is None:
        row = db().execute("SELECT id FROM branches ORDER BY id LIMIT 1").fetchone()
        branch = None if row is None else row["id"]
    if not branch or not db().execute("SELECT 1 FROM branches WHERE id=?",(branch,)).fetchone():
        abort(404)
    return branch

def audit(action, branch_id, detail):
    db().execute("INSERT INTO audit_log(user_id,action,branch_id,detail) VALUES (?,?,?,?)",
                 (g.user["id"] if g.user else None, action, branch_id, str(detail)[:1000]))

def csrf_token():
    token = session.get("csrf")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token

def enforce_csrf():
    if request.method in {"POST","PUT","PATCH","DELETE"}:
        expected = session.get("csrf")
        provided = request.form.get("csrf_token", "") or request.headers.get("X-CSRF-Token","")
        if not expected or not secrets.compare_digest(expected.encode(), provided.encode()):
            abort(400)
