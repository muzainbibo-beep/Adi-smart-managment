import hashlib
import importlib.util
import os
import re
import secrets
import time
from pathlib import Path
import click
from flask import Blueprint, Flask, abort, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from . import core

main = Blueprint("main", __name__)
# Used only when checking an unknown login to avoid skipping password verification.
DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(24))

@main.get("/")
def home():
    sql = "SELECT id,name FROM branches"
    params = ()
    if g.user and g.user["role"] != "admin":
        sql += " WHERE id=?"
        params = (g.user["branch_id"],)
    rows = core.db().execute(sql+" ORDER BY name",params).fetchall()
    return render_template("home.html", branches=rows)

@main.route("/login", methods=["GET","POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")
    username = request.form.get("username","").strip()
    password = request.form.get("password","")
    if len(username)>100 or len(password)>256:
        abort(400)
    conn = core.db()
    now = int(time.time())
    # Rate limit both source and source-account; the application must not trust unverified forwarding headers.
    addr = request.remote_addr or "local"
    keys = [hashlib.sha256(key.encode()).hexdigest() for key in
            (f"ip:{addr}", f"login:{addr}:{username.lower()}")]
    with conn:
        conn.execute("DELETE FROM login_attempts WHERE since < ?",(now-900,))
        for key, limit in zip(keys,(45,8)):
            prev = conn.execute("SELECT attempt_count FROM login_attempts WHERE bucket=?",(key,)).fetchone()
            if prev and prev["attempt_count"]>=limit:
                abort(429)
        for key in keys:
            conn.execute("INSERT INTO login_attempts VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET attempt_count=attempt_count+1",(key,now))
    u=conn.execute("SELECT id,password_hash FROM users WHERE username=? AND active=1",(username,)).fetchone()
    checked=check_password_hash(u["password_hash"] if u else DUMMY_HASH,password)
    if u is None or not checked:
        return render_template("login.html",failed=True),401
    conn.execute("DELETE FROM login_attempts WHERE bucket=?",(keys[1],))
    conn.commit()
    session.clear()
    session["uid"]=u["id"]
    session.permanent=True
    return redirect(url_for("main.home"))

@main.post("/logout")
@core.require_roles()
def logout():
    session.clear()
    return redirect(url_for("main.home"))

@main.get("/health")
def health():
    core.db().execute("SELECT 1 FROM branches")
    return {"status":"ok"}

def create_app(config=None):
    app=Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
      DATABASE=os.environ.get("ADI_DATABASE", str(Path(app.instance_path)/"adi.sqlite3")),
      SECRET_KEY=os.environ.get("ADI_SECRET_KEY"),
      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
      SESSION_COOKIE_SECURE=os.environ.get("ADI_COOKIE_SECURE") == "1",
      PERMANENT_SESSION_LIFETIME=8*60*60, MAX_CONTENT_LENGTH=2*1024*1024,
      MAX_FORM_MEMORY_SIZE=1024*1024,
      PUBLIC_BASE_URL=os.environ.get("ADI_PUBLIC_BASE_URL"),
    )
    if config:
        app.config.update(config)
    if not app.config["SECRET_KEY"] or len(app.config["SECRET_KEY"])<32:
        raise RuntimeError("Set ADI_SECRET_KEY to at least 32 random characters.")
    app.teardown_appcontext(core.close_db)
    app.before_request(core.load_user)
    app.before_request(core.enforce_csrf)
    app.jinja_env.globals["csrf_token"]=core.csrf_token

    @app.context_processor
    def language():
        lang = request.args.get("lang")
        lang = lang if lang in {"en","ar"} else "en"
        return {"lang":lang}

    @app.after_request
    def secure_response(resp):
        resp.headers.setdefault("X-Content-Type-Options","nosniff")
        resp.headers.setdefault("X-Frame-Options","DENY")
        resp.headers.setdefault("Referrer-Policy","same-origin")
        resp.headers.setdefault("Content-Security-Policy",
             "default-src 'self'; img-src 'self' data: https:; style-src 'self'; "
             "script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if g.get("user") or request.endpoint=="main.login":
            resp.headers["Cache-Control"]="no-store"
        return resp

    app.register_blueprint(main)
    schemas=[]
    for name in ("catalogue","kpi","operations"):
        qualified=f"{__package__}.{name}"
        if importlib.util.find_spec(qualified):
            module=__import__(qualified,fromlist=["bp"])
            app.register_blueprint(module.bp)
            schemas.append(module.init_schema)

    @app.cli.command("init-db")
    def init_db():
        Path(app.config["DATABASE"]).parent.mkdir(parents=True,exist_ok=True)
        conn=core.db()
        core.init_schema(conn)
        for init in schemas:
            init(conn)
        conn.commit()
        click.echo("Database initialized.")

    @app.cli.command("add-branch")
    @click.argument("branch_id")
    @click.argument("name")
    def add_branch(branch_id,name):
        if not re.fullmatch(r"[a-z0-9-]{1,40}",branch_id) or not 1<=len(name.strip())<=100:
            raise click.ClickException("Invalid branch identifier or name.")
        conn=core.db()
        conn.execute("INSERT INTO branches(id,name) VALUES (?,?)",(branch_id,name.strip()))
        conn.commit()
        click.echo("Branch created.")

    @app.cli.command("add-user")
    @click.argument("username")
    @click.option("--role",required=True,type=click.Choice(core.ROLES))
    @click.option("--branch")
    @click.password_option(confirmation_prompt=True)
    def add_user(username,role,branch,password):
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{3,64}",username) or not 12<=len(password)<=256:
            raise click.ClickException("Use a valid username and a password of at least 12 characters.")
        if role!="admin" and not branch:
            raise click.ClickException("--branch is required for non-admin users.")
        conn=core.db()
        conn.execute("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,?,?)",
            (username,generate_password_hash(password),role,branch))
        conn.commit()
        click.echo("User created.")
    return app
