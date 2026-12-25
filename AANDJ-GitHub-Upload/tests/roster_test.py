"""Roster + check-in machine: shifts, machine push (API), file import, Late / No-show, alerts, access, Chinese.

    python tests/roster_test.py
"""
import io
import os
import re
import sys
import tempfile
from datetime import date, timedelta

WORK = tempfile.mkdtemp()
os.environ.update(AANDJ_DB=os.path.join(WORK, "t.db"), AANDJ_NO_SCHEDULER="1", AANDJ_NOW="2026-11-23 13:00:00", AANDJ_SHIFTS="1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
import automation  # noqa: E402

ok = 0


def check(name, cond):
    global ok
    assert cond, name
    ok += 1
    print("✓", name)


def client(user):
    cl = A.app.test_client()
    cl.get("/login")
    with cl.session_transaction() as s:
        csrf = s["csrf"]
    r = cl.post("/login", data={"_csrf": csrf, "username": user, "password": "aandj123"})
    assert r.status_code in (302, 303), r.status_code
    with cl.session_transaction() as s:
        return cl, s["csrf"]


c = A.connect()
shop = c.execute("SELECT * FROM shops ORDER BY id LIMIT 1").fetchone()
staff = c.execute("SELECT * FROM staff WHERE shop_id=? AND active=1 ORDER BY id LIMIT 3", (shop["id"],)).fetchall()
mgr = c.execute("SELECT username FROM users WHERE role='manager' AND shop_id=?", (shop["id"],)).fetchone()["username"]
token = c.execute("SELECT value FROM settings WHERE key='checkin_token'").fetchone()["value"]
c.close()
monday = date(2026, 11, 23)

gm, gcsrf = client("joe")
for i, s in enumerate(staff):
    r = gm.post("/staff", data={"_csrf": gcsrf, "id": s["id"], "shop_id": shop["id"], "name": s["name"], "position": s["position"] or "",
                                "employment": s["employment"], "monthly_pay": s["monthly_pay"], "hourly_rate": s["hourly_rate"],
                                "cpf_rate": s["cpf_rate"], "commission_rate": s["commission_rate"], "active": "1", "badge": f"10{i}"})
check("Staff page saves the check-in machine ID", b"10" in gm.get("/staff").data and A.connect().execute(
    "SELECT COUNT(*) FROM staff WHERE badge IS NOT NULL").fetchone()[0] == 3)

m, mcsrf = client(mgr)
check("Roster is in the manager's main menu", b'href="/roster"' in m.get("/flash").data)
for s in staff:
    m.post(f"/roster?shop={shop['id']}&week={monday}", data={"_csrf": mcsrf, "action": "add", "staff_id": s["id"], "start": "10:00", "end": "19:00",
                                                              "day": [str(monday + timedelta(days=i)) for i in range(5)]})
n = A.connect().execute("SELECT COUNT(*) FROM shifts WHERE shop_id=?", (shop["id"],)).fetchone()[0]
check("manager adds Mon–Fri shifts for 3 staff (15 shifts)", n == 15)

bad = gm.post("/api/checkin", json={"badge": "100", "time": "2026-11-23 09:55:00"}, headers={"X-AANDJ-Token": "wrong"})
check("machine push with a wrong token is refused (401)", bad.status_code == 401)
r = gm.post("/api/checkin", headers={"X-AANDJ-Token": token}, json=[
    {"badge": "100", "time": "2026-11-23 09:55:00", "device": "door"},
    {"badge": "101", "time": "2026-11-23 10:25:00", "device": "door"},
    {"badge": "999", "time": "2026-11-23 10:01:00"}])
res = [x["result"] for x in r.get_json()["results"]]
check("machine push: on time, Late (25 min), unknown ID reported", res == ["Checked in", "Late", "unknown badge"])
r = gm.post("/api/checkin", headers={"X-AANDJ-Token": token}, json={"badge": "100", "time": "2026-11-23 09:55:00"})
check("the same punch sent twice is ignored", r.get_json()["results"][0]["result"] == "duplicate")
r = gm.post("/api/checkin", headers={"X-AANDJ-Token": token}, json={"badge": "100", "time": "2026-11-23 19:04:00"})
check("a later punch is the check-out", r.get_json()["results"][0]["result"] == "checked out")

conn = A.connect()
automation.run_all(conn)
st = dict(conn.execute("SELECT staff_id, status FROM shifts WHERE date='2026-11-23'").fetchall())
check("3rd person never checked in -> No-show after 60 min", st[staff[2]["id"]] == "no_show" and st[staff[0]["id"]] == "on_time")
check("No-show raises an alert", conn.execute("SELECT COUNT(*) FROM alerts WHERE kind='no_show'").fetchone()[0] == 1)
check("shop manager is told in the Inbox", conn.execute(
    "SELECT COUNT(*) FROM outbox o JOIN users u ON u.id=o.to_user WHERE o.kind='no_show' AND u.username=?", (mgr,)).fetchone()[0] == 1)
check("tomorrow's shifts are untouched", conn.execute("SELECT COUNT(*) FROM shifts WHERE date='2026-11-24' AND status='scheduled'").fetchone()[0] == 3)
conn.close()

csv_data = "AC-No.,Name,Date,Time\n101,x,24/11/2026,09:58\n102,y,24/11/2026,10:31\n"
r = m.post(f"/roster?shop={shop['id']}&week={monday}", data={"_csrf": mcsrf, "action": "import", "file": (io.BytesIO(csv_data.encode()), "attlog.csv")},
           content_type="multipart/form-data", follow_redirects=True)
st = dict(A.connect().execute("SELECT staff_id, status FROM shifts WHERE date='2026-11-24'").fetchall())
check("attendance file import (CSV, separate Date / Time columns)", st[staff[1]["id"]] == "on_time" and st[staff[2]["id"]] == "late")
import openpyxl  # noqa: E402
wb = openpyxl.Workbook()
wb.active.append(["User ID", "Date/Time"])
from datetime import datetime  # noqa: E402
wb.active.append([100, datetime(2026, 11, 24, 10, 2)])
buf = io.BytesIO()
wb.save(buf)
m.post(f"/roster?shop={shop['id']}&week={monday}", data={"_csrf": mcsrf, "action": "import", "file": (io.BytesIO(buf.getvalue()), "att.xlsx")},
       content_type="multipart/form-data")
check("attendance file import (Excel)", A.connect().execute(
    "SELECT status FROM shifts WHERE staff_id=? AND date='2026-11-24'", (staff[0]["id"],)).fetchone()[0] == "on_time")

page = m.get(f"/roster?shop={shop['id']}&week={monday}").data.decode()
check("roster grid shows statuses and times", "Late" in page and "No-show" in page and "09:55" in page)
check("machine link details are GM-only", "X-AANDJ-Token" not in page and "X-AANDJ-Token" in gm.get(f"/roster?shop={shop['id']}").data.decode())
m.post(f"/roster?shop={shop['id']}&week={monday + timedelta(days=7)}", data={"_csrf": mcsrf, "action": "copy"})
check("copy last week's roster", A.connect().execute("SELECT COUNT(*) FROM shifts WHERE date>='2026-11-30'").fetchone()[0] == 15)
other = A.connect().execute("SELECT id FROM shops WHERE id!=? LIMIT 1", (shop["id"],)).fetchone()[0]
check("manager cannot open another shop's roster", m.get(f"/roster?shop={other}").status_code == 403)
mk, _ = client("jade")
check("Marketing has no roster access", mk.get("/roster").status_code == 403)
m.get("/lang/zh")
zh = m.get(f"/roster?shop={shop['id']}&week={monday}").data.decode()
check("roster page in Chinese", "排班" in zh and "迟到" in zh and "缺勤" in zh)

r = gm.post("/staff", data={"_csrf": gcsrf, "action": "remove", "id": staff[2]["id"]}, follow_redirects=True)
check("Staff page has a working remove button", b"removed" in r.data and A.connect().execute(
    "SELECT active FROM staff WHERE id=?", (staff[2]["id"],)).fetchone()[0] == 0)
print(f"\nAll {ok} checks passed.")
