import csv
import io
import json
import re
import sqlite3
from decimal import Decimal
from flask import Blueprint, abort, current_app, g, redirect, render_template, request, send_file, url_for
from .core import audit, db, require_roles, scope_branch

bp = Blueprint("catalogue", __name__)
FIELDS = ("sku","name","name_ar","category","price","currency","available")
EDITORS = ("admin","manager","supervisor","lead")
REVIEWERS = ("admin","manager")

def init_schema(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS catalogue_items(
      branch TEXT NOT NULL REFERENCES branches(id), sku TEXT NOT NULL,
      draft TEXT NOT NULL, published TEXT, editor INTEGER NOT NULL REFERENCES users(id),
      stage TEXT NOT NULL CHECK(stage IN ('draft','approved','published','archive_pending','archive_approved','archived')),
      PRIMARY KEY(branch,sku)
    );
    CREATE TABLE IF NOT EXISTS catalogue_history(
      id INTEGER PRIMARY KEY, branch TEXT NOT NULL, sku TEXT NOT NULL,
      snapshot TEXT NOT NULL, publisher INTEGER NOT NULL REFERENCES users(id),
      published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
      FOREIGN KEY(branch,sku) REFERENCES catalogue_items(branch,sku)
    );
    CREATE INDEX IF NOT EXISTS catalogue_history_by_product ON catalogue_history(branch,sku,id);
    """)

def product(data):
    p={k:str(data.get(k) or "").strip() for k in FIELDS}
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}",p["sku"]):
        raise ValueError("Enter a valid SKU.")
    if not p["name"] or not p["category"] or any(len(p[k])>100 for k in ("name","name_ar","category")):
        raise ValueError("Name and category are required; maximum 100 characters.")
    if not re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,2})?",p["price"]):
        raise ValueError("Enter a non-negative price with up to two decimals.")
    if p["currency"] not in ("USD","LBP") or p["available"] not in ("0","1"):
        raise ValueError("Use USD or LBP and set availability to 0 or 1.")
    p["price"]=f'{Decimal(p["price"]):.2f}'
    return p

def save(conn, branch, p):
    conn.execute("""INSERT INTO catalogue_items(branch,sku,draft,editor,stage) VALUES (?,?,?,?,'draft')
        ON CONFLICT(branch,sku) DO UPDATE SET draft=excluded.draft, stage='draft', editor=excluded.editor""",
        (branch,p["sku"],json.dumps(p,ensure_ascii=False),g.user["id"]))

def read_csv():
    f=request.files.get("catalogue_csv")
    data=f.read(128001) if f else b""
    if not data or len(data)>128000:
        raise ValueError("Upload a UTF-8 CSV of at most 128 KB.")
    try:
        reader=csv.DictReader(io.StringIO(data.decode("utf-8-sig"),newline=""),strict=True)
        if not reader.fieldnames or len(reader.fieldnames)!=len(FIELDS) or set(reader.fieldnames)!=set(FIELDS):
            raise ValueError("CSV header: "+",".join(FIELDS))
        batch=[]
        for row in reader:
            if None in row or len(batch)>=500:
                raise ValueError("CSV contains extra columns or more than 500 rows.")
            batch.append(product(row))
    except (UnicodeError,csv.Error) as exc:
        raise ValueError("Invalid UTF-8 CSV.") from exc
    if not batch or len({x["sku"] for x in batch})!=len(batch):
        raise ValueError("CSV must contain rows with unique SKUs.")
    return batch

def transition(conn, branch, sku, action):
    if action in ("approve","publish") and g.user["role"] not in REVIEWERS:
        abort(403)
    row=conn.execute("SELECT * FROM catalogue_items WHERE branch=? AND sku=?",(branch,sku)).fetchone()
    if row is None:
        abort(404)
    actor=g.user["id"]
    stage,published,editor=row["stage"],row["published"],row["editor"]
    owns_review=current_app.config.get("SINGLE_OWNER") and g.user["role"]=="admin"
    if action=="archive" and stage in ("draft","approved","published"):
        stage,editor="archive_pending",actor
    elif action=="approve" and stage in ("draft","archive_pending"):
        if editor==actor and not owns_review:
            raise ValueError("A different authorized user must approve this change.")
        stage="approved" if stage=="draft" else "archive_approved"
    elif action=="publish" and stage in ("approved","archive_approved"):
        if editor==actor and not owns_review:
            raise ValueError("A different authorized user must publish this change.")
        stage,published=("published",row["draft"]) if stage=="approved" else ("archived",None)
        if published is not None:
            conn.execute("INSERT INTO catalogue_history(branch,sku,snapshot,publisher) VALUES(?,?,?,?)",
                         (branch,sku,published,actor))
    else:
        raise ValueError("That action is not valid for the current stage.")
    conn.execute("UPDATE catalogue_items SET stage=?,published=?,editor=? WHERE branch=? AND sku=?",
                 (stage,published,editor,branch,sku))
    audit("catalogue."+action+(".single_owner" if owns_review and editor==actor and action in ("approve","publish") else ""),branch,sku)

@bp.get("/menu/<branch_id>")
def menu(branch_id):
    conn=db()
    branch=conn.execute("SELECT name FROM branches WHERE id=?",(branch_id,)).fetchone()
    if branch is None:
        abort(404)
    q=request.args.get("q","").strip()[:100]
    category=request.args.get("category","").strip()[:100]
    rows=[json.loads(r["published"]) for r in conn.execute(
        "SELECT published FROM catalogue_items WHERE branch=? AND published IS NOT NULL",(branch_id,))]
    categories=sorted({r["category"] for r in rows})
    filtered=[r for r in rows if (not category or r["category"]==category)
        and (not q or any(q.casefold() in r[k].casefold() for k in ("name","name_ar","category")))]
    filtered.sort(key=lambda r:(r["category"].casefold(),r["name"].casefold()))
    return render_template("catalogue/menu.html",branch=branch["name"],rows=filtered,categories=categories,category=category,q=q)

@bp.get("/catalogue/qr.png")
@require_roles(*EDITORS)
def qr():
    import qrcode
    from flask import current_app
    branch=scope_branch()
    base=current_app.config.get("PUBLIC_BASE_URL")
    if not base:
        abort(503,description="Configure ADI_PUBLIC_BASE_URL before creating a print QR.")
    image=qrcode.make(base.rstrip("/")+url_for("catalogue.menu",branch_id=branch))
    data=io.BytesIO()
    image.save(data,format="PNG")
    data.seek(0)
    return send_file(data,mimetype="image/png",as_attachment=True,download_name=f"menu-{branch}.png")

@bp.route("/catalogue",methods=["GET","POST"])
@require_roles(*EDITORS)
def admin():
    branch=scope_branch()
    conn=db()
    error=None
    if request.method=="POST":
        action=request.form.get("action")
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                if action=="save":
                    p=product(request.form)
                    edit_sku=request.form.get("edit_sku")
                    present=conn.execute("SELECT 1 FROM catalogue_items WHERE branch=? AND sku=?",
                                         (branch,p["sku"])).fetchone()
                    if edit_sku and (edit_sku!=p["sku"] or not present):
                        raise ValueError("Cannot edit a different or missing SKU.")
                    if present and not edit_sku:
                        raise ValueError("This SKU already exists. Open it from the list to edit.")
                    save(conn,branch,p)
                    audit("catalogue.save",branch,p["sku"])
                elif action=="import":
                    batch=read_csv()
                    for p in batch:
                        save(conn,branch,p)
                    audit("catalogue.import",branch,f"{len(batch)} rows")
                elif action=="restore":
                    if g.user["role"] not in REVIEWERS:
                        abort(403)
                    revision=request.form.get("revision","")
                    if not re.fullmatch(r"[0-9]{1,18}",revision):
                        raise ValueError("Choose a valid version.")
                    row=conn.execute("SELECT sku,snapshot FROM catalogue_history WHERE branch=? AND id=?",
                                     (branch,int(revision))).fetchone()
                    if row is None:
                        abort(404)
                    save(conn,branch,json.loads(row["snapshot"]))
                    audit("catalogue.restore_draft",branch,f'{row["sku"]}:{revision}')
                elif action in ("approve","publish","archive"):
                    transition(conn,branch,request.form.get("sku",""),action)
                else:
                    abort(400)
            return redirect(url_for("catalogue.admin",branch=branch),303)
        except ValueError as exc:
            error=str(exc)
    rows=conn.execute("SELECT * FROM catalogue_items WHERE branch=? ORDER BY sku",(branch,)).fetchall()
    edit=next((json.loads(row["draft"]) for row in rows if row["sku"]==request.args.get("sku")), {})
    history=conn.execute("SELECT id,published_at FROM catalogue_history WHERE branch=? AND sku=? ORDER BY id DESC LIMIT 30",
                         (branch,edit.get("sku"))).fetchall() if edit and g.user["role"] in REVIEWERS else []
    return render_template("catalogue/admin.html",branch=branch,rows=rows,fields=FIELDS,edit=edit,error=error,history=history,
                           can_review=g.user["role"] in REVIEWERS),400 if error else 200
