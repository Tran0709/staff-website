"""Staff shifts are hidden unless AANDJ_SHIFTS=1; staff can still be removed.   python tests/shifts_hidden_test.py"""
import os, sys, tempfile
os.environ.update(AANDJ_DB=os.path.join(tempfile.mkdtemp(), "t.db"), AANDJ_NO_SCHEDULER="1", AANDJ_NOW="2026-11-23 13:00:00")
os.environ.pop("AANDJ_SHIFTS", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402

c = A.app.test_client(); c.get("/login")
with c.session_transaction() as s:
    csrf = s["csrf"]
c.post("/login", data={"_csrf": csrf, "username": "joe", "password": "aandj123"})
with c.session_transaction() as s:
    csrf = s["csrf"]
page = c.get("/staff").data.decode()
assert 'href="/roster"' not in page and "Machine ID" not in page, "roster / machine ID visible"
assert c.get("/roster").status_code == 403 and c.post("/api/checkin", json={}).status_code == 404
st = A.connect().execute("SELECT * FROM staff WHERE active=1 LIMIT 1").fetchone()
A.connect().execute("UPDATE staff SET badge='55' WHERE id=?", (st["id"],)).connection.commit()
c.post("/staff", data={"_csrf": csrf, "id": st["id"], "shop_id": st["shop_id"], "name": st["name"], "employment": st["employment"], "active": "1"})
assert A.connect().execute("SELECT badge FROM staff WHERE id=?", (st["id"],)).fetchone()[0] == "55", "saved machine ID was wiped"
r = c.post("/staff", data={"_csrf": csrf, "action": "remove", "id": st["id"]}, follow_redirects=True)
assert b"removed" in r.data and A.connect().execute("SELECT active FROM staff WHERE id=?", (st["id"],)).fetchone()[0] == 0
print("All 4 checks passed.")
