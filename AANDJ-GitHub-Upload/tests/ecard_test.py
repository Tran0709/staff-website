"""Neighbour staff e-card: public sign-up, live card, look-up list, access.

    python tests/ecard_test.py
"""
import os
import sys
import tempfile

os.environ.update(AANDJ_DB=os.path.join(tempfile.mkdtemp(), "t.db"), AANDJ_NO_SCHEDULER="1")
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


def login(user):
    cl = A.app.test_client()
    cl.get("/login")
    cl.post("/login", data={"_csrf": csrf(cl), "username": user, "password": "aandj123"})
    return cl


def register(cl, **kw):
    cl.get("/ecard")
    d = {"_csrf": csrf(cl), "name": "Tan Mei", "workplace": "Kopi Corner", "mobile": "+65 9123 4567", "consent": "1"}
    d.update(kw)
    return cl.post("/ecard", data=d)


def count():
    return A.connect().execute("SELECT COUNT(*) FROM ecards").fetchone()[0]


pub = A.app.test_client()
check("registration page opens without a login", pub.get("/ecard").status_code == 200)
check("consent is required", register(pub, consent="").status_code == 200 and count() == 0)
check("a bad mobile number is refused", register(pub, mobile="123").status_code == 200 and count() == 0)
check("robots filling the hidden field are refused", register(pub, website="x").status_code == 400 and count() == 0)
check("a post without the page's security code is refused", A.app.test_client().post("/ecard", data={"name": "x"}).status_code >= 400 and count() == 0)
r = register(pub)
card = A.connect().execute("SELECT * FROM ecards").fetchone()
check("card is issued at once", r.status_code == 302 and card["active"] == 1 and r.headers["Location"].endswith(card["token"]))
view = A.app.test_client().get("/ecard/" + card["token"])
html = view.data.decode()
check("card shows name, workplace, number and Active", all(x in html for x in ("Tan Mei", "Kopi Corner", card["card_no"], "Active / ")))
check("card does not show the mobile number and is not cached", "91234567" not in html and view.headers["Cache-Control"] == "no-store")
check("same phone can reopen its card from the registration page", card["token"] in pub.get("/ecard").data.decode())
other = A.app.test_client()
r = register(other, name="Someone Else", mobile="9123 4567")
check("same mobile twice is refused without revealing the card",
      count() == 1 and b"already registered" in r.data and card["token"] not in r.data.decode() and card["card_no"] not in r.data.decode())
check("a guessed card link finds nothing", other.get("/ecard/" + "x" * 32).status_code == 404)

check("the list needs a login", other.get("/ecards").status_code == 302)
mgr, jade = login("mgr_cyz"), login("jade")
check("Cai Yuan Zi manager finds a card by number", "Tan Mei" in mgr.get("/ecards?q=" + card["card_no"]).data.decode())
check("search with no match", "No cards found" in mgr.get("/ecards?q=zzz").data.decode())
sim = login("mgr_sim")
check("another shop's manager has no access or menu item", sim.get("/ecards").status_code == 403 and b'href="/ecards"' not in sim.get("/today", follow_redirects=True).data)
check("Finance has no access", login("amanda").get("/ecards").status_code == 403)
mgr.post("/ecards", data={"_csrf": csrf(mgr), "id": card["id"], "action": "cancel"})
check("cancelled card shows Cancelled straight away", "Cancelled / " in other.get("/ecard/" + card["token"]).data.decode())
mgr.post("/ecards", data={"_csrf": csrf(mgr), "id": card["id"], "action": "restore"})
check("card can be made active again", "Active / " in other.get("/ecard/" + card["token"]).data.decode())
check("manager cannot delete a registration", mgr.post("/ecards", data={"_csrf": csrf(mgr), "id": card["id"], "action": "delete"}).status_code == 403)
register(other, name="=1+1", workplace="<b>Shop</b>", mobile="81234567")
out = jade.get("/ecards?csv=1").data.decode()
check("CSV download keeps typed-in formulas as text", "'=1+1" in out)
check("typed-in HTML is shown as text", "<b>Shop</b>" not in jade.get("/ecards").data.decode())
jade.post("/ecards", data={"_csrf": csrf(jade), "id": card["id"], "action": "delete"})
check("Marketing can delete a registration", count() == 1 and other.get("/ecard/" + card["token"]).status_code == 404)
for i in range(A.ECARD_HOURLY_LIMIT + 3):
    r = register(other, mobile=f"8200{i:04d}")
check("mass sign-ups from one address are stopped", b"Too many sign-ups" in r.data and count() <= A.ECARD_HOURLY_LIMIT)
print(f"\nAll {ok} checks passed.")
