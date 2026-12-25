"""Staff role: sign-up with a shop, GM approval, and no access to sales, costs, pay or receipts.

    python tests/staff_role_test.py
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


def csrf(cl):
    with cl.session_transaction() as s:
        return s["csrf"]


def login(user, pw):
    cl = A.app.test_client()
    cl.get("/login")
    cl.post("/login", data={"_csrf": csrf(cl), "username": user, "password": pw})
    return cl


def user():
    return A.connect().execute("SELECT * FROM users WHERE username='new_staff'").fetchone()


pub = A.app.test_client()
page = pub.get("/register").data.decode()
check("Create account offers Staff but never GM", '<option value="staff"' in page and '<option value="gm"' not in page)
d = {"_csrf": csrf(pub), "name": "New Staff", "username": "new_staff", "role": "staff", "password": "test-pass-1", "confirm": "test-pass-1"}
r = pub.post("/register", data=d)
check("staff must choose their shop", user() is None and b"must choose their shop" in r.data)
pub.post("/register", data={**d, "shop_id": "1"})
check("account waits for the GM", user()["role"] == "staff" and user()["shop_id"] == 1 and user()["active"] == 0)
check("cannot sign in before approval", login("new_staff", "test-pass-1").get("/inbox").status_code == 302)
gm = login("joe", "aandj123")
gm.post("/admin/approve-user", data={"_csrf": csrf(gm), "id": user()["id"], "action": "approve"})
check("GM approves the account", user()["active"] == 1)

st = login("new_staff", "test-pass-1")
r = st.get("/", follow_redirects=True)
check("staff land on their Inbox", r.status_code == 200 and r.request.path == "/inbox")
menu = r.data.decode()
check("menu shows only Inbox and Security", 'href="/inbox"' in menu and 'href="/security"' in menu
      and not any(f'href="{u}"' in menu for u in ("/flash", "/staff", "/costs", "/pay-adjustments", "/ecards", "/guide")))
allowed = {"/", "/inbox", "/security", "/guide", "/login", "/register", "/ecard"}
urls = [x.rule for x in A.app.url_map.iter_rules() if "GET" in x.methods and not x.arguments and x.endpoint not in ("static", "logout")]
opened = {u for u in urls if u not in allowed and st.get(u).status_code != 403}
check(f"every other page is refused ({len(urls) - len(allowed)} checked)", not opened or print(opened))
check("uploaded receipts are refused", st.get("/uploads/anything.jpg").status_code == 403)
check("receipt scanning is refused", st.post("/api/scan", data={"_csrf": csrf(st)}).status_code == 403)
print(f"\nAll {ok} checks passed.")
