import io
import re

import pytest
from werkzeug.security import generate_password_hash
from adi import create_app
from adi.core import db

@pytest.fixture
def app(tmp_path):
    app=create_app({"SECRET_KEY":"t"*40,"DATABASE":str(tmp_path/"data.sqlite"),
                    "TESTING":True,"PUBLIC_BASE_URL":"https://menu.example.invalid"})
    result=app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code==0, result.output
    with app.app_context(), db() as conn:
        conn.executemany("INSERT INTO branches VALUES (?,?)",[("demo","Demo"),("other","Other")])
        conn.executemany("INSERT INTO users(username,password_hash,role,branch_id) VALUES (?,?,?,?)",[
            ("editor",generate_password_hash("demo editor long password"),"manager","demo"),
            ("reviewer",generate_password_hash("demo review long password"),"manager","demo"),
            ("staffer",generate_password_hash("demo staff long password"),"staff","demo")])
    return app

def token(resp):
    return re.search(rb'name="csrf_token"[^>]*value="([^"]+)"',resp.data)[1].decode()

def login(client,user,password):
    tok=token(client.get("/login"))
    assert client.post("/login",data={"username":user,"password":password,"csrf_token":tok}).status_code==302

def send(client, action, sku="X-1", **data):
    tok=token(client.get("/catalogue"))
    return client.post("/catalogue",data={"csrf_token":tok,"branch":"demo","sku":sku,"action":action,**data})

def item(name):
    return dict(name=name,name_ar="تجربة",category="Drinks",price="12.34",currency="USD",available="1")

def test_draft_snapshot_review_and_archive(app):
    ed,rev,public=[app.test_client() for _ in range(3)]
    login(ed,"editor","demo editor long password")
    login(rev,"reviewer","demo review long password")
    assert send(ed,"save",**item("First version")).status_code==303
    assert b"First version" not in public.get("/menu/demo").data
    assert send(ed,"approve").status_code==400
    assert send(rev,"publish").status_code==400
    assert send(rev,"approve").status_code==303
    assert send(rev,"publish").status_code==303
    assert b"First version" in public.get("/menu/demo").data
    assert b"First version" not in public.get("/menu/demo?q=nonmatching").data
    assert "تجربة".encode() in public.get("/menu/demo?lang=ar").data
    assert send(ed,"save",**item("Already exists")).status_code==400
    assert send(ed,"save",edit_sku="X-1",**item("Second version")).status_code==303
    assert b"First version" in public.get("/menu/demo").data
    assert b"Second version" not in public.get("/menu/demo").data
    assert send(ed,"archive").status_code==303
    assert send(rev,"approve").status_code==303
    assert send(rev,"publish").status_code==303
    assert b"First version" not in public.get("/menu/demo").data
    assert send(ed,"restore",revision="1").status_code==303
    assert b"First version" not in public.get("/menu/demo").data
    assert send(rev,"approve").status_code==303
    assert send(rev,"publish").status_code==303
    assert b"First version" in public.get("/menu/demo").data

def test_invalid_import_is_atomic_and_qr_is_png(app):
    ed=app.test_client()
    login(ed,"editor","demo editor long password")
    bad=io.BytesIO(b"sku,name,name_ar,category,price,currency,available\nY-1,Valid,,Drinks,2.00,USD,1\nY-2,Invalid,,Drinks,-1,USD,1\n")
    assert send(ed,"import",catalogue_csv=(bad,"sample.csv")).status_code==400
    with app.app_context():
        assert db().execute("SELECT COUNT(*) FROM catalogue_items").fetchone()[0]==0
    res=ed.get("/catalogue/qr.png?branch=demo")
    assert res.status_code==200 and res.data.startswith(b"\x89PNG")
    assert ed.get("/catalogue/qr.png?branch=other").status_code==403

def test_private_routes_and_csrf(app):
    public=app.test_client()
    assert public.get("/catalogue").status_code==302
    assert public.get("/menu/missing").status_code==404
    ed=app.test_client()
    login(ed,"editor","demo editor long password")
    assert ed.get("/catalogue?branch=other").status_code==403
    assert ed.post("/catalogue",data={"action":"save",**item("invalid")}).status_code==400
    staff=app.test_client()
    login(staff,"staffer","demo staff long password")
    assert staff.get("/catalogue").status_code==403
    assert staff.get("/kpi").status_code==403
    assert staff.get("/operations").status_code==200
    assert staff.get("/").headers["Cache-Control"]=="no-store"
