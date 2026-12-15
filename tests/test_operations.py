"""Exercise the operations blueprint over HTTP with a minimal isolated core."""
import importlib.util
import sqlite3
import sys
import types
import unittest
from functools import wraps
from pathlib import Path
from unittest.mock import patch

from flask import Flask, abort, g, request
from jinja2 import ChoiceLoader, DictLoader

PATH = Path(__file__).resolve().parents[1] / "adi"


class OperationsRoutes(unittest.TestCase):
    def setUp(self):
        self.conn = conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE branches(id TEXT PRIMARY KEY, name TEXT);
        CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, role TEXT, branch_id TEXT, active INTEGER DEFAULT 1);
        CREATE TABLE audit_log(action TEXT, branch TEXT, detail TEXT);
        INSERT INTO branches VALUES('a','Alpha'),('b','Beta');
        INSERT INTO users(id,username,role,branch_id) VALUES(1,'manager','manager','a'),(2,'staff','staff','a'),
          (3,'another-staff','staff','a'),(4,'elsewhere','manager','b');
        """)
        pkg = types.ModuleType("_ops_fixture")
        core = types.ModuleType("_ops_fixture.core")
        core.db = lambda: conn

        def scope(explicit=None):
            branch = explicit or request.values.get("branch") or g.user["branch_id"]
            if branch != g.user["branch_id"]:
                abort(403)
            return branch

        def roles(*allowed):
            def wrapper(fn):
                @wraps(fn)
                def check(*args, **kwargs):
                    if g.user is None:
                        abort(401)
                    if g.user["role"] not in allowed:
                        abort(403)
                    return fn(*args, **kwargs)
                return check
            return wrapper

        core.scope_branch = scope
        core.require_roles = roles
        core.audit = lambda *args: conn.execute("INSERT INTO audit_log VALUES(?,?,?)", args)
        spec = importlib.util.spec_from_file_location("_ops_fixture.operations", PATH / "operations.py")
        ops = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {pkg.__name__: pkg, core.__name__: core}):
            spec.loader.exec_module(ops)
        ops.init_schema(conn)
        app = Flask(__name__, template_folder=str(PATH / "templates"))
        app.jinja_loader = ChoiceLoader([DictLoader({"base.html": "{% block content %}{% endblock %}"}), app.jinja_loader])
        app.jinja_env.globals.update(csrf_token=lambda: "test-token", lang="en")

        @app.before_request
        def get_user():
            row = conn.execute("SELECT * FROM users WHERE id=?", (request.headers.get("X-Test-User"),)).fetchone()
            g.user = dict(row) if row else None

        app.register_blueprint(ops.bp)
        self.client = app.test_client()

    def tearDown(self):
        self.conn.close()

    def post(self, user, path="/operations/records", **data):
        return self.client.post(path, data=data, headers={"X-Test-User": str(user)})

    def create_record(self, **extra):
        defaults = dict(kind="handover", category="AM", applies_on="2026-12-14", title="Escaped <x>", note="Check the counter", assignee_id="2")
        return self.post(1, **(defaults | extra))

    def test_handover_lifecycle_and_conflict(self):
        self.assertEqual(self.create_record().status_code, 303)
        self.assertEqual(self.post(1, "/operations/records/1/close").status_code, 409)
        self.assertEqual(self.post(3, "/operations/records/1/acknowledge").status_code, 403)
        self.assertEqual(self.post(2, "/operations/records/1/acknowledge").status_code, 303)
        self.assertEqual(self.post(2, "/operations/records/1/acknowledge").status_code, 409)
        self.assertEqual(self.post(1, "/operations/records/1/close").status_code, 303)
        row = self.conn.execute("SELECT status,acknowledged_by FROM ops_records").fetchone()
        self.assertEqual(tuple(row), ("closed", 2))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM audit_log").fetchone()[0], 3)

    def test_branch_scope_search_and_view_permissions(self):
        self.assertEqual(self.create_record().status_code, 303)
        mine = self.client.get("/operations?kind=handover&q=counter", headers={"X-Test-User":"2"})
        self.assertEqual(mine.status_code, 200)
        self.assertIn(b"Escaped &lt;x&gt;", mine.data)
        for uid in (3,4):
            self.assertNotIn(b"Escaped", self.client.get("/operations", headers={"X-Test-User":str(uid)}).data)
        self.assertEqual(self.post(4, "/operations/records/1/close").status_code, 404)
        self.assertEqual(self.post(4, "/operations/records/1/close", branch="a").status_code, 403)
        self.assertEqual(self.create_record(assignee_id="4").status_code, 400)
        self.assertEqual(self.create_record(applies_on="invalid").status_code, 400)
        self.assertEqual(self.client.get("/operations").status_code, 401)


if __name__ == "__main__":
    unittest.main()
