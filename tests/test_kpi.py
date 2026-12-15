import io
import sqlite3
import unittest
from datetime import date
from decimal import Decimal

from adi.kpi import COLS, init_schema, report, sales_rows, week_start


def csv_bytes(*lines):
    return (",".join(COLS) + "\n" + "\n".join(lines)).encode()


class KPIDataTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("CREATE TABLE branches(id TEXT PRIMARY KEY)")
        self.conn.executemany("INSERT INTO branches(id) VALUES(?)", [("one",), ("two",)])
        init_schema(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_csv_normalization_and_deduplication(self):
        row = "REF1,2026-12-14,Bakery,kg,2.25,AM,E1"
        self.assertEqual(sales_rows(csv_bytes(row, row)), {
            "REF1": ("2026-12-14", "bakery", "kg", "2.2500", "am", "E1")})
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            sales_rows(csv_bytes(row, row.replace("2.25", "3.5")))

    def test_csv_rejects_invalid_values_and_formulas(self):
        lines = [
            "R1,2026-12-14,=DANGEROUS,kg,2,am,",
            "R1,2026-12-14,Bakery,kg,2e6,am,",
            "R1,2026-12-14,Bakery,pcs,0.5,am,",
            "R1,2026-12-14,Bakery,kg,-2,am,",
            "R1,2026-12-14,Bakery,kg,2,night,",
            "R1,2026-12-14,Bakery,kg,2,am,,extra",
            "R1,2026-12-14,Bakery,kg,2",
        ]
        for line in lines:
            with self.subTest(line=line), self.assertRaises(ValueError):
                sales_rows(csv_bytes(line))

    def test_decimal_totals_scoped_and_units_separate(self):
        self.conn.executemany("INSERT INTO kpi_sales VALUES (?,?,?,?,?,?,?,?)", [
            ("one", "R1", "2026-12-07", "bakery", "kg", "8.5000", "am", "E1"),
            ("one", "R2", "2026-12-11", "bakery", "kg", "800.0000", "am", "E1"),
            ("one", "R3", "2026-12-14", "bakery", "kg", "0.1000", "am", "E1"),
            ("one", "R4", "2026-12-15", "bakery", "kg", "0.2000", "pm", "E2"),
            ("one", "R5", "2026-12-15", "bakery", "pcs", "3.0000", "pm", "E2"),
            ("two", "R3", "2026-12-14", "bakery", "kg", "199.0000", "am", "E1"),
        ])
        self.conn.execute("INSERT INTO kpi_targets VALUES (?,?,?,?,?)",
                          ("one", "2026-12-14", "bakery", "kg", "0.4000"))
        rows, totals, split = report(self.conn, "one", date(2026, 12, 14))
        self.assertEqual(rows[0]["actual"], Decimal("0.30"))
        self.assertEqual(rows[0]["mon_thu_baseline"], Decimal("2.1250"))
        self.assertEqual(rows[0]["achievement"], Decimal("75"))
        self.assertEqual(rows[0]["gap"], Decimal("-0.10"))
        self.assertEqual([x["unit"] for x in totals], ["kg", "pcs"])
        self.assertIsNone(totals[1]["target"])
        self.assertEqual(split[0][-1], Decimal("33.33"))

    def test_missing_actual_is_not_zero(self):
        self.conn.execute("INSERT INTO kpi_targets VALUES (?,?,?,?,?)",
                          ("one", "2026-12-14", "bakery", "kg", "1.0000"))
        rows, totals, _ = report(self.conn, "one", date(2026, 12, 14))
        self.assertIsNone(rows[0]["actual"])
        self.assertIsNone(rows[0]["gap"])
        self.assertIsNone(totals[0]["achievement"])
        self.conn.execute("INSERT INTO kpi_sales VALUES (?,?,?,?,?,?,?,?)",
                          ("one", "ZERO", "2026-12-14", "bakery", "kg", "0.0000", "am", ""))
        rows, _, _ = report(self.conn, "one", date(2026, 12, 14))
        self.assertEqual(rows[0]["actual"], Decimal("0"))
        self.assertEqual(rows[0]["gap"], Decimal("-1"))

    def test_week_must_begin_on_monday(self):
        self.assertEqual(week_start("2026-12-14"), date(2026, 12, 14))
        with self.assertRaises(ValueError):
            week_start("2026-12-15")


class KPIHTTPTest(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from adi import create_app
        from adi.core import db
        from werkzeug.security import generate_password_hash
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = create_app({"SECRET_KEY": "k"*32, "TESTING": True,
                               "DATABASE": str(Path(self.tmp.name)/"adi.sqlite3")})
        rv = self.app.test_cli_runner().invoke(args=["init-db"])
        self.assertEqual(rv.exit_code, 0, rv.output)
        with self.app.app_context():
            conn = db()
            conn.executemany("INSERT INTO branches VALUES(?,?)", [("one","Branch A"),("two","Branch B")])
            conn.execute("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,?,?)",
                         ("sample-manager",generate_password_hash("test-only-Password!"),"manager","one"))
            conn.commit()
        self.client = self.app.test_client()
        self.assertEqual(self.client.get("/kpi").status_code, 302)
        self.assertEqual(self.client.get("/login").status_code, 200)
        rv = self.client.post("/login", data={"username":"sample-manager",
                  "password":"test-only-Password!", "csrf_token":self.csrf()})
        self.assertEqual(rv.status_code, 302)
        self.assertEqual(self.client.get("/kpi?week=2026-12-14").status_code, 200)

    def csrf(self):
        with self.client.session_transaction() as s:
            return s["csrf"]

    def send_csv(self, *lines):
        return self.client.post("/kpi/import", data={"branch":"one","week":"2026-12-14",
                "csrf_token":self.csrf(), "sales":(io.BytesIO(csv_bytes(*lines)),"test.csv")})

    def test_normal_transport_duplicates_and_atomic_conflict(self):
        row = "R1,2026-12-14,Bakery,kg,2.25,am,E1"
        self.assertEqual(self.send_csv(row).status_code, 303)
        self.assertEqual(self.send_csv(row).status_code, 303)
        self.assertEqual(self.send_csv(row.replace("R1", "R2"), row.replace("2.25", "3.25")).status_code, 409)
        self.assertEqual(self.client.post("/kpi/target", data={"branch":"one","week":"2026-12-14",
                "csrf_token":self.csrf(),"section":"bakery","unit":"kg","target":"3"}).status_code, 303)
        result = self.client.get("/kpi/export?branch=one&week=2026-12-14")
        self.assertEqual(result.status_code, 200)
        self.assertIn("bakery,kg,2.2500,3.0000,,-0.7500,75.00", result.get_data(as_text=True))
        self.assertEqual(self.client.get("/kpi/export?branch=two&week=2026-12-14").status_code, 403)
        self.assertEqual(self.client.post("/kpi/target",data={}).status_code, 400)
