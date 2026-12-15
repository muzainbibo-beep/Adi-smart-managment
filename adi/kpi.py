"""Branch-scoped weekly reporting with immutable, deduplicated sales rows."""
import csv
import io
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from flask import Blueprint, Response, request, render_template, redirect, url_for, abort, g
from .core import db, require_roles, scope_branch, audit

bp = Blueprint("kpi", __name__)
COLS = ("reference", "date", "section", "unit", "actual", "shift", "employee_code")
UNITS = {"kg", "pcs", "lbp", "usd"}
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,59}\Z")
QUANT = Decimal("0.0001")
ZERO = Decimal(0)


def init_schema(conn):
    conn.executescript("""
      CREATE TABLE IF NOT EXISTS kpi_sales (
        branch_id TEXT NOT NULL REFERENCES branches(id), reference TEXT NOT NULL,
        day TEXT NOT NULL, section TEXT NOT NULL, unit TEXT NOT NULL,
        actual TEXT NOT NULL, shift TEXT NOT NULL, employee_code TEXT NOT NULL,
        PRIMARY KEY(branch_id, reference));
      CREATE INDEX IF NOT EXISTS kpi_sales_by_week ON kpi_sales(branch_id, day);
      CREATE TABLE IF NOT EXISTS kpi_targets (
        branch_id TEXT NOT NULL REFERENCES branches(id), week TEXT NOT NULL,
        section TEXT NOT NULL, unit TEXT NOT NULL, target TEXT NOT NULL,
        PRIMARY KEY(branch_id, week, section, unit));
    """)


def value(raw):
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,4})?", raw.strip()):
        raise ValueError("Use a nonnegative decimal with up to four decimal places.")
    try:
        return str(Decimal(raw.strip()).quantize(QUANT))
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal amount.") from exc


def code(raw, label, optional=False):
    raw = raw.strip()
    if not (optional and not raw) and not KEY.fullmatch(raw):
        raise ValueError(f"Invalid {label}; use letters, numbers, space, or ._-")
    return raw


def week_start(raw):
    try:
        d = date.fromisoformat(raw) if raw else date.today()
        if raw and (raw != d.isoformat() or d.weekday()):
            raise ValueError()
        if not 1901 <= d.year <= 9998:
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("Choose a Monday as the start of the week.") from None
    return d - timedelta(days=d.weekday())


def sales_rows(blob):
    data = blob.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(data, newline=""), strict=True)
    if tuple(reader.fieldnames or ()) != COLS:
        raise ValueError("CSV headers must match the specified order.")
    records = {}
    for i, row in enumerate(reader, 2):
        if i > 5001 or None in row or None in row.values():
            raise ValueError(f"Row {i}: invalid column count or more than 5,000 rows.")
        try:
            ref = code(row["reference"], "reference")
            day = date.fromisoformat(row["date"])
            if day.isoformat() != row["date"]:
                raise ValueError("Use YYYY-MM-DD.")
            section = code(row["section"], "section").lower()
            unit = row["unit"].strip().lower()
            shift = row["shift"].strip().lower()
            if unit not in UNITS or shift not in {"am", "pm", "between"}:
                raise ValueError("Invalid unit or shift.")
            record = (day.isoformat(), section, unit, value(row["actual"]), shift,
                      code(row["employee_code"], "employee code", True))
            if unit == "pcs" and Decimal(record[3]) % 1:
                raise ValueError("Pieces must be whole numbers.")
            if ref in records and records[ref] != record:
                raise ValueError("Conflicting duplicate reference.")
            records[ref] = record
        except ValueError as exc:
            raise ValueError(f"Row {i}: {exc}") from exc
    if not records:
        raise ValueError("CSV contains no data rows.")
    return records


def report(conn, branch, monday):
    since = monday - timedelta(days=7)
    end = monday + timedelta(days=7)
    current, previous, shifts = {}, {}, {}
    for rec in conn.execute(
        "SELECT * FROM kpi_sales WHERE branch_id=? AND day>=? AND day<?",
        (branch, since.isoformat(), end.isoformat()),
    ):
        day = date.fromisoformat(rec["day"])
        key = rec["section"], rec["unit"]
        amount = Decimal(rec["actual"])
        if day >= monday:
            current[key] = current.get(key, ZERO) + amount
            subgroup = key + (rec["shift"], rec["employee_code"])
            shifts[subgroup] = shifts.get(subgroup, ZERO) + amount
        elif day.weekday() <= 3:
            previous[key] = previous.get(key, ZERO) + amount
    targets = {(r["section"], r["unit"]): Decimal(r["target"]) for r in conn.execute(
        "SELECT * FROM kpi_targets WHERE branch_id=? AND week=?", (branch, monday.isoformat()))}
    def metrics(section, unit, actual, target, historical):
        return dict(section=section, unit=unit, actual=actual, target=target,
                    mon_thu_baseline=None if historical is None else (historical / 4).quantize(QUANT, ROUND_HALF_UP),
                    gap=None if actual is None or target is None else actual-target,
                    achievement=None if actual is None or not target else (actual*100/target).quantize(Decimal("0.01"), ROUND_HALF_UP))
    rows = [metrics(*k, current.get(k), targets.get(k), previous.get(k))
            for k in sorted(current.keys() | previous.keys() | targets.keys())]
    totals = []
    for unit in sorted({r["unit"] for r in rows}):
        relevant = [r for r in rows if r["unit"] == unit]
        actual = sum((r["actual"] for r in relevant), ZERO) if all(r["actual"] is not None for r in relevant) else None
        complete = all(r["target"] is not None for r in relevant)
        target = sum((r["target"] for r in relevant), ZERO) if complete else None
        totals.append(metrics("TOTAL", unit, actual, target, None))
    split = []
    for key, amount in sorted(shifts.items()):
        denominator = current[key[:2]]
        pct = (amount*100/denominator).quantize(Decimal("0.01"), ROUND_HALF_UP) if denominator else None
        split.append((*key, amount, pct))
    return rows, totals, split


@bp.get("/kpi")
@require_roles("admin", "manager", "supervisor")
def index():
    branch = scope_branch()
    try:
        monday = week_start(request.args.get("week"))
    except ValueError as exc:
        abort(400, str(exc))
    rows, totals, split = report(db(), branch, monday)
    return render_template("kpi/index.html", branch=branch, monday=monday.isoformat(),
                           rows=rows, totals=totals, split=split, columns=",".join(COLS),
                           write=g.user["role"] in {"admin", "manager"})


@bp.post("/kpi/import")
@require_roles("admin", "manager")
def import_sales():
    branch = scope_branch()
    upload = request.files.get("sales")
    if upload is None:
        abort(400, "Select a CSV file.")
    data = upload.stream.read(1_000_001)
    if len(data) > 1_000_000:
        abort(413)
    try:
        records = sales_rows(data)
        monday = week_start(request.form.get("week"))
    except (ValueError, csv.Error) as exc:
        abort(400, str(exc))
    conn = db()
    inserted = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for ref, record in records.items():
            existing = conn.execute(
                """SELECT day,section,unit,actual,shift,employee_code FROM kpi_sales
                   WHERE branch_id=? AND reference=?""", (branch, ref)).fetchone()
            if existing is not None:
                if tuple(existing) != record:
                    abort(409, "Existing reference has different values. No rows were changed.")
                continue
            conn.execute("""INSERT INTO kpi_sales
                            (branch_id,reference,day,section,unit,actual,shift,employee_code)
                            VALUES(?,?,?,?,?,?,?,?)""", (branch,ref,*record))
            inserted += 1
        if inserted:
            audit("kpi.sales.import", branch, f"{inserted} sales rows")
    return redirect(url_for("kpi.index", branch=branch, week=monday.isoformat()), code=303)


@bp.post("/kpi/target")
@require_roles("admin", "manager")
def target():
    branch = scope_branch()
    try:
        monday = week_start(request.form.get("week"))
        section = code(request.form.get("section", ""), "section").lower()
        unit = request.form.get("unit", "")
        if unit not in UNITS:
            raise ValueError("Invalid target unit.")
        amount = value(request.form.get("target", ""))
        if unit == "pcs" and Decimal(amount) % 1:
            raise ValueError("Pieces must be whole numbers.")
    except ValueError as exc:
        abort(400, str(exc))
    conn = db()
    with conn:
        conn.execute("""INSERT INTO kpi_targets(branch_id,week,section,unit,target) VALUES(?,?,?,?,?)
                      ON CONFLICT(branch_id,week,section,unit) DO UPDATE SET target=excluded.target""",
                     (branch,monday.isoformat(),section,unit,amount))
        audit("kpi.target.save", branch, f"{monday} {section} {unit}")
    return redirect(url_for("kpi.index", branch=branch, week=monday.isoformat()), code=303)


@bp.get("/kpi/export")
@require_roles("admin", "manager", "supervisor")
def export():
    branch = scope_branch()
    try:
        monday = week_start(request.args.get("week"))
    except ValueError as exc:
        abort(400, str(exc))
    rows, totals, _ = report(db(), branch, monday)
    out = io.StringIO(newline="")
    columns = ["section", "unit", "actual", "target", "mon_thu_baseline", "gap", "achievement"]
    # Section/unit keys are constrained at write time; other columns are decimal values only.
    writer = csv.DictWriter(out, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows + totals)
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="weekly-kpi-{monday}.csv"'})
