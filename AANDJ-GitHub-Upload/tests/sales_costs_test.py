"""Browser test: 'Add sales' for GM / accountant / managers, and the managers' Costs page. Own server, fresh demo DB.

    python tests/sales_costs_test.py      (needs tests/samples from tests/make_samples.py)
"""
import os
import shutil
import sys
import tempfile
import threading

WORK = os.path.join(tempfile.gettempdir(), "aandjsc")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK)
os.environ.update(AANDJ_DB=os.path.join(WORK, "t.db"), AANDJ_NO_SCHEDULER="1")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import app as aandj  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

BASE = "http://127.0.0.1:5091"
SHOTS = os.path.join(HERE, "screenshots")
os.makedirs(SHOTS, exist_ok=True)
srv = make_server("127.0.0.1", 5091, aandj.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
passed = []


def ok(t):
    passed.append(t)
    print("✓", t)


def login(p, u):
    p.goto(BASE + "/login")
    p.fill("#username", u)
    p.fill("#password", "aandj123")
    p.click("button.big-submit")


def menu(p):
    return p.locator(".nav > a").all_inner_texts()


with sync_playwright() as pw:
    b = pw.chromium.launch()
    DESK, PHONE = {"width": 1280, "height": 860}, {"width": 390, "height": 844}

    # ---- accountant enters sales ----
    p = b.new_page(viewport=DESK)
    login(p, "accountant")
    assert any("Add sales" in m for m in menu(p)), menu(p)
    ok("accountant: 'Add sales' in the menu bar")
    p.click(".nav > a:has-text('Add sales')")
    p.select_option("select[name=shop]", label="Cai Yuan Zi")
    p.set_input_files("#scan-file", os.path.join(HERE, "samples", "pos_export.csv"))
    expect(p.locator(".scan-status")).to_contain_text("Filled", timeout=20000)
    p.screenshot(path=os.path.join(SHOTS, "sc_accountant_sales.png"), full_page=True)
    p.click("button.big-submit")
    expect(p.locator(".flash.ok")).to_contain_text("Sales saved")
    ok("accountant: scans the POS export and submits Cai Yuan Zi's sales")
    expect(p.locator("#go-sales")).to_be_visible()
    assert p.locator("#go-exp, #go-ops, #go-kpi").count() == 0
    ok("accountant: Today shows only the sales step (no expense / ops / KPI links)")
    for path in ("/input/expense", "/input/ops", "/input/kpi", "/costs", "/approvals"):
        assert p.goto(BASE + path).status == 403, path
    ok("accountant: still blocked from expenses, ops, KPIs, costs and approvals")
    p.goto(BASE + "/audit?tbl=daily_sales")
    expect(p.locator("#audit")).to_contain_text("submit daily sales")
    ok("accountant's sales entry is in the audit log")
    p.close()

    # ---- GM enters sales ----
    p = b.new_page(viewport=DESK)
    login(p, "joe")
    assert any("Add sales" in m for m in menu(p)), menu(p)
    p.click(".nav > a:has-text('Add sales')")
    p.select_option("select[name=shop]", label="Brow Secrets")
    p.fill("#gross", "2400")
    p.fill("#card", "1900")
    expect(p.locator("#cash")).to_have_value("500.00")
    p.fill("#customers", "12")
    p.set_input_files("#pos_photo", os.path.join(HERE, "samples", "pos_report_photo.jpg"))
    p.click("button.big-submit")
    expect(p.locator(".flash.ok")).to_contain_text("Sales saved")
    ok("GM: 'Add sales' in the menu bar; enters Brow Secrets' sales")
    p.goto(BASE + "/flash")
    expect(p.locator("#flash-table tr", has_text="Brow Secrets")).to_contain_text("Submitted")
    expect(p.locator("#flash-table tr", has_text="Cai Yuan Zi")).to_contain_text("Submitted")
    ok("Daily flash shows the sales entered by the accountant and the GM")
    p.close()

    # ---- manager: Add sales + Costs ----
    p = b.new_page(viewport=PHONE, is_mobile=True)
    login(p, "mgr_cyz")
    m = menu(p)
    assert any("Add sales" in x for x in m) and any("Costs" in x for x in m), m
    ok("manager: 'Add sales' and 'Costs' in the menu bar")
    p.click(".nav > a:has-text('Costs')")
    expect(p.locator("h1")).to_contain_text("Costs · Cai Yuan Zi")
    expect(p.locator("#cost-lines")).to_contain_text("Cost of goods sold")
    expect(p.locator("#cost-lines")).to_contain_text("Rent")
    assert p.locator("#cost-lines .meter").count() >= 3
    p.screenshot(path=os.path.join(SHOTS, "sc_manager_costs.png"), full_page=True)
    ok("manager: Costs shows spending by category vs budget, with usage bars")
    expect(p.locator("#payables")).to_contain_text("CoolAir Services")
    n_groups = p.locator("#payables tr.pay-group").count()
    big = p.locator("#payables tr.pay-group").first
    supplier = big.locator("b").first.inner_text()
    n_bills = int(big.locator("td.n").first.inner_text())
    assert n_bills > 1, "demo data should have a supplier with several open bills"
    ok(f"manager: unpaid bills grouped by supplier ({n_groups} suppliers; {supplier} has {n_bills} bills)")
    big.locator("details.pay-items summary").click()
    big.locator(".pay-item button").first.click()
    expect(p.locator(".flash.ok")).to_contain_text("1 bill(s) marked as paid")
    expect(p.locator("#payables tr.pay-group").first.locator("td.n").first).to_have_text(str(n_bills - 1))
    ok("manager: one bill inside a group can be marked paid on its own")
    g = p.locator("#payables tr.pay-group").first
    g.locator("select[name=payment_mode]").select_option("PayNow")
    g.locator(".pay-all button").click()
    expect(p.locator(".flash.ok")).to_contain_text(f"{n_bills - 1} bill(s) marked as paid")
    assert p.locator("#payables tr.pay-group").count() == n_groups - 1
    p.screenshot(path=os.path.join(SHOTS, "sc_manager_costs_paid.png"), full_page=True)
    ok(f"manager: 'Pay all' clears every open {supplier} bill in one click")
    expect(p.locator("main")).to_contain_text("Waiting for approval")
    ok("manager: sees own expenses waiting for approval")
    assert p.goto(BASE + "/costs?shop=2").status == 403
    ok("manager: cannot open another shop's costs")
    p.goto(BASE + "/lang/zh")
    p.goto(BASE + "/costs")
    expect(p.locator("h1")).to_contain_text("成本")
    p.goto(BASE + "/lang/en")
    ok("Costs page translates to Chinese")
    p.close()

    # ---- audit ----
    p = b.new_page(viewport=DESK)
    login(p, "joe")
    p.goto(BASE + "/audit?tbl=expenses")
    expect(p.locator("#audit")).to_contain_text("mark expense paid")
    ok("'Mark paid' is recorded in the audit log")
    b.close()
srv.shutdown()
print(f"\nAll {len(passed)} checks passed.")
