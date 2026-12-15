import io
import re
import sqlite3

from PIL import Image
from werkzeug.security import generate_password_hash
from adi import create_app
from adi.core import db


def make_app(tmp_path, **opts):
    app=create_app({"TESTING":True,"SECRET_KEY":"s"*40,"DATABASE":str(tmp_path/"app.sqlite3"),**opts})
    cli=app.test_cli_runner()
    assert cli.invoke(args=["init-db"]).exit_code==0
    assert cli.invoke(args=["add-branch","demo","Demo"]).exit_code==0
    return app


def test_install_assets_and_private_routes(tmp_path):
    c=make_app(tmp_path).test_client()
    res=c.get("/app.webmanifest")
    assert res.status_code==200 and res.mimetype=="application/manifest+json"
    assert res.json["display"]=="standalone"
    assert res.json["start_url"]=="/" and res.json["scope"]=="/"
    for icon in res.json["icons"]:
        pixels=Image.open(io.BytesIO(c.get(icon["src"]).data))
        assert icon["sizes"]==f"{pixels.width}x{pixels.height}"
    page=c.get("/")
    assert b"/app.webmanifest" in page.data and b"apple-touch-icon" in page.data
    assert b"Add to Home Screen" in c.get("/install").data
    assert c.get("/service-worker.js").status_code==200
    assert c.get("/catalogue").status_code==302


def test_single_owner_only_when_explicit_and_only_admin(tmp_path):
    a=make_app(tmp_path,SINGLE_OWNER=True)
    with a.app_context(), db() as conn:
        conn.executemany("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,?,?)",[
            ("owner",generate_password_hash("example owner password"),"admin",None),
            ("manager",generate_password_hash("example staff password"),"manager","demo"),
        ])
    def sign_in(user,password):
        c=a.test_client()
        tok=re.search(rb'name="csrf_token"[^>]*value="([^"]+)"',c.get("/login").data)[1].decode()
        assert c.post("/login",data={"csrf_token":tok,"username":user,"password":password}).status_code==302
        tok=re.search(rb'name="csrf_token"[^>]*value="([^"]+)"',c.get("/catalogue?branch=demo").data)[1].decode()
        return c,tok
    for user,role,res in [("owner","owner",303),("manager","staff",400)]:
        c,tok=sign_in(user,f"example {role} password")
        def perform(action,**kwargs):
            return c.post("/catalogue",data={"csrf_token":tok,"branch":"demo","action":action,"sku":user,**kwargs})
        assert perform("save",name=user,name_ar="",category="Sample",price="3",currency="USD",available="1").status_code==303
        assert perform("approve").status_code==res
        if res==303:
            assert perform("publish").status_code==303
    with a.app_context():
        entries=db().execute("SELECT action FROM audit_log WHERE action LIKE '%.single_owner'").fetchall()
        assert [r[0] for r in entries]==["catalogue.approve.single_owner","catalogue.publish.single_owner"]


def test_backup_valid_and_never_overwrites(tmp_path):
    a=make_app(tmp_path)
    cli=a.test_cli_runner()
    destination=tmp_path/"copy.sqlite3"
    assert cli.invoke(args=["backup-db",str(destination)]).exit_code==0
    first=destination.read_bytes()
    assert cli.invoke(args=["backup-db",str(destination)]).exit_code!=0
    assert first==destination.read_bytes()
    with sqlite3.connect(destination) as restored:
        assert restored.execute("SELECT name FROM branches WHERE id='demo'").fetchone()==("Demo",)
