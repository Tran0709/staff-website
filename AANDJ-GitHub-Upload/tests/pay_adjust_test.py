"""Bonuses / deductions: manager records with a reason, Finance / GM approves, payroll includes approved ones.

    python tests/pay_adjust_test.py
"""
import os
import sys
import tempfile

os.environ.update(AANDJ_DB=os.path.join(tempfile.mkdtemp(), "t.db"), AANDJ_NO_SCHEDULER="1", AANDJ_NOW="2026-11-22 13:00:00")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402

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
    cl.post("/login", data={"_csrf": csrf, "username": user, "password": "aandj123"})
    with cl.session_transaction() as s:
        return cl, s["csrf"]


c = A.connect()
shop = c.execute("SELECT * FROM shops ORDER BY id LIMIT 1").fetchone()
other = c.execute("SELECT id FROM shops WHERE id!=? LIMIT 1", (shop["id"],)).fetchone()[0]
st = c.execute("SELECT * FROM staff WHERE shop_id=? AND active=1 ORDER BY id LIMIT 2", (shop["id"],)).fetchall()
mgr = c.execute("SELECT username FROM users WHERE role='manager' AND shop_id=?", (shop["id"],)).fetchone()["username"]
c.close()
P = f"/pay-adjustments?shop={shop['id']}&month=2026-11"

m, mc = client(mgr)
check("manager can open Pay adjustments", m.get(P).status_code == 200)
r = m.post(P, data={"_csrf": mc, "action": "add", "staff_id": st[0]["id"], "kind": "deduction", "reason_type": "Late",
                    "date": "2026-11-18", "amount": "20", "reason": ""}, follow_redirects=True)
check("a reason is required", b"Write the reason" in r.data)
m.post(P, data={"_csrf": mc, "action": "add", "staff_id": st[0]["id"], "kind": "deduction", "reason_type": "Late",
                "date": "2026-11-18", "amount": "20", "reason": "Arrived 10:40, shift starts 10:00"})
m.post(P, data={"_csrf": mc, "action": "add", "staff_id": st[1]["id"], "kind": "bonus", "reason_type": "Sales target",
                "date": "2026-11-19", "amount": "150", "reason": "Hit the November target"})
rows = A.connect().execute("SELECT * FROM pay_adjustments ORDER BY id").fetchall()
check("manager's records wait for approval", [r["status"] for r in rows] == ["pending", "pending"])
page = m.get(P).data.decode()
check("list shows the reason and who recorded it", "Arrived 10:40" in page and mgr in page)
check("manager cannot approve", m.post(P, data={"_csrf": mc, "action": "approve", "id": rows[0]["id"]}).status_code == 403)
check("manager cannot use another shop's staff", m.post(f"/pay-adjustments?shop={other}", data={
    "_csrf": mc, "action": "add", "staff_id": st[0]["id"], "kind": "bonus", "date": "2026-11-19", "amount": "1", "reason": "x"}).status_code in (403, 302)
      and A.connect().execute("SELECT COUNT(*) FROM pay_adjustments").fetchone()[0] == 2)

f, fc = client("amanda")
check("Finance sees what is waiting", "Waiting for approval" in f.get("/pay-adjustments").data.decode())
f.post(P, data={"_csrf": fc, "action": "approve", "id": rows[0]["id"], "note": "Agreed"})
f.post(P, data={"_csrf": fc, "action": "reject", "id": rows[1]["id"], "note": "Target not confirmed yet"})
rows = A.connect().execute("SELECT * FROM pay_adjustments ORDER BY id").fetchall()
check("Finance approves one and rejects the other, with a note",
      rows[0]["status"] == "approved" and rows[1]["status"] == "rejected" and rows[1]["decision_note"] == "Target not confirmed yet")
gm, gc = client("joe")
gm.post(P, data={"_csrf": gc, "action": "add", "staff_id": st[1]["id"], "kind": "bonus", "reason_type": "Performance",
                 "date": "2026-11-20", "amount": "100", "reason": "Great customer feedback"})
check("GM's own record is approved straight away",
      A.connect().execute("SELECT status FROM pay_adjustments WHERE reason='Great customer feedback'").fetchone()[0] == "approved")
page = gm.get(P).data.decode()
check("summary shows pay after adjustments",
      f"{st[0]['monthly_pay'] - 20:,.2f}" in page and f"{st[1]['monthly_pay'] + 100:,.2f}" in page)

conn = A.connect()
staff_all = conn.execute("SELECT * FROM staff WHERE shop_id=? AND active=1", (shop["id"],)).fetchall()
base = sum(x["monthly_pay"] * (1 + x["cpf_rate"] / 100) for x in staff_all)
adj = -20 * (1 + st[0]["cpf_rate"] / 100) + 100 * (1 + st[1]["cpf_rate"] / 100)
conn.close()
gm.post("/month-end", data={"_csrf": gc, "month": "2026-11", "action": "payroll"})
pr = A.connect().execute("SELECT amount, purpose FROM expenses WHERE shop_id=? AND supplier='Payroll' AND date LIKE '2026-11%'",
                         (shop["id"],)).fetchone()
sales = A.reports.sales_totals(A.connect(), shop["id"], *A.reports.month_bounds("2026-11"))["net"]
comm = sum(sales / max(1, len(staff_all)) * x["commission_rate"] / 100 for x in staff_all)
check("payroll includes approved items only (rejected bonus left out)", pr and abs(pr["amount"] - round(base + adj + comm, 2)) < 0.02)
check("payroll note shows the bonuses and deductions", "bonuses +100.00, deductions -20.00" in pr["purpose"])
check("Marketing has no access", client("jade")[0].get("/pay-adjustments").status_code == 403)
check("Staff page links to bonus / deduction", b"bonus / deduction" in gm.get("/staff").data)
print(f"\nAll {ok} checks passed.")
