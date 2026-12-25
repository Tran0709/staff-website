"""Browser test of upload-to-fill and the typing shortcuts. Runs its own server on a fresh demo DB.

    python tests/make_samples.py      # once, creates tests/samples/
    python tests/autofill_test.py
Screenshots go to tests/screenshots/autofill_*.png.
"""
import os
import shutil
import sys
import tempfile
import threading

WORK = os.path.join(tempfile.gettempdir(), "aandjauto")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK)
os.environ.update(AANDJ_DB=os.path.join(WORK, "t.db"), AANDJ_NO_SCHEDULER="1")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import app as aandj  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

S = os.path.join(HERE, "samples")
SHOTS = os.path.join(HERE, "screenshots")
os.makedirs(SHOTS, exist_ok=True)
BASE = "http://127.0.0.1:5088"
srv = make_server("127.0.0.1", 5088, aandj.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PHONE, DESK = {"width": 390, "height": 844}, {"width": 1280, "height": 860}
passed = []


def ok(name):
    passed.append(name)
    print("✓", name)


def login(p, user):
    p.goto(BASE + "/login")
    p.fill("#username", user)
    p.fill("#password", "aandj123")
    p.click("button.big-submit")


def shot(p, name):
    p.screenshot(path=os.path.join(SHOTS, f"autofill_{name}.png"), full_page=True)


with sync_playwright() as pw:
    b = pw.chromium.launch()

    # ---- manager on a phone: POS report photo fills the sales form ----
    ctx = b.new_context(viewport=PHONE, is_mobile=True, has_touch=True)
    p = ctx.new_page()
    login(p, "mgr_sim")
    expect(p.locator("#quick-scan")).to_be_visible()
    assert p.locator(".nav > a").count() <= 6, "phone menu should stay short"
    shot(p, "01_manager_today")
    ok("manager home shows the two scan shortcuts and a short menu")
    p.click("#quick-scan")
    # typing by hand: cash is worked out from what's left
    for k, v in [("gross", "3000"), ("paynow", "500"), ("card", "1500")]:
        p.fill("#" + k, v)
    expect(p.locator("#cash")).to_have_value("1000.00")
    ok("typing by hand: cash = net − PayNow − card − platforms, worked out automatically")
    p.fill("#cash", "900")
    p.fill("#paynow", "600")
    expect(p.locator("#cash")).to_have_value("900")
    ok("a cash figure typed by hand is kept (not overwritten by the automatic one)")
    p.reload()
    p.set_input_files("#scan-file", os.path.join(S, "pos_report_photo.jpg"))
    expect(p.locator(".scan-status")).to_contain_text("Filled", timeout=20000)
    expect(p.locator("#gross")).to_have_value("4860")
    expect(p.locator("#card")).to_have_value("2800")
    expect(p.locator("#paynow")).to_have_value("1180")
    expect(p.locator("#cash")).to_have_value("620")
    expect(p.locator("#customers")).to_have_value("19")
    expect(p.locator("#net")).to_contain_text("4,600.00")
    expect(p.locator("#paycheck")).to_contain_text("match")
    assert p.locator(".autofilled").count() >= 7
    shot(p, "02_sales_from_photo")
    ok("POS report photo → gross, discounts, refunds, payments, customers filled; payments match net")
    p.click("button.big-submit")
    expect(p.locator(".flash.ok")).to_contain_text("Sales saved")
    ok("sales submitted without choosing the photo a second time (scan counts as the attachment)")

    # ---- expense: receipt photo + GST + remembered supplier ----
    p.goto(BASE + "/input/expense")
    p.set_input_files("#scan-file", os.path.join(S, "receipt_photo.jpg"))
    expect(p.locator(".scan-status")).to_contain_text("Filled", timeout=20000)
    expect(p.locator("#amount")).to_have_value("218.45")
    expect(p.locator("#gst")).to_have_value("16.65")
    expect(p.locator("#payment_mode")).to_have_value("PayNow")
    expect(p.locator("#category")).to_have_value("Cost of goods sold")
    shot(p, "03_expense_from_receipt")
    p.click("button.big-submit")
    expect(p.locator(".flash.ok")).to_be_visible()
    ok("receipt photo → supplier, amount, GST, payment mode, category filled and saved")
    p.fill("#supplier", "Beauty Supply Co")
    p.locator("#supplier").dispatch_event("change")
    expect(p.locator("#category")).to_have_value("Cost of goods sold")
    p.fill("#amount", "109")
    expect(p.locator("#gst")).to_have_value("9.00")
    p.check("#no-gst")
    expect(p.locator("#gst")).to_have_value("0")
    ok("known supplier brings back its category; GST = 9/109 of the amount, or 0 when ticked off")
    ctx.close()

    # another user cannot reuse someone else's scanned file
    ctx2 = b.new_context(viewport=PHONE)
    q = ctx2.new_page()
    login(q, "mgr_cyz")
    q.goto(BASE + "/input/expense")
    token = os.listdir(os.path.join(os.path.dirname(HERE), "data", "uploads"))[-1]
    q.evaluate("""t => { const i = document.createElement('input'); i.type = 'hidden'; i.name = 'receipt_token'; i.value = t;
                         document.getElementById('exp-form').appendChild(i); document.getElementById('receipt').required = false; }""", token)
    q.fill("#supplier", "X")
    q.select_option("#category", "Operations")
    q.fill("#amount", "20")
    q.click("button.big-submit")
    expect(q.locator(".flash.error")).to_contain_text("receipt")
    ok("a scanned file can only be attached by the person who uploaded it")
    ctx2.close()

    # ---- many receipts at once (desktop, finance) ----
    ctx = b.new_context(viewport=DESK)
    p = ctx.new_page()
    login(p, "amanda")
    p.goto(BASE + "/expenses/bulk?shop=1")
    p.set_input_files("#files", [os.path.join(S, "receipt_photo.jpg"), os.path.join(S, "supplier_invoice.pdf")])
    p.click("button.big-submit")
    expect(p.locator(".bulk-row")).to_have_count(2, timeout=30000)
    expect(p.locator("input[name=amount_1]")).to_have_value("1250.23")
    expect(p.locator("select[name=paid_status_1]")).to_have_value("payable")
    expect(p.locator("select[name=payment_mode_1]")).to_have_value("Bank transfer")
    expect(p.locator("input[name=supplier_1]")).to_have_value("CoolAir Services")  # matched to the existing supplier name
    shot(p, "04_bulk_receipts")
    ok("bulk upload: 2 files read into 2 pre-filled rows (PDF invoice → payable, bank transfer, S$1,250.23)")
    p.click("#save-all")
    expect(p.locator(".flash.ok")).to_contain_text("2 expense(s) saved")
    ok("Save all stores every row in one click")

    # ---- POS export file (CSV) ----
    ctx3 = b.new_context(viewport=DESK)
    m = ctx3.new_page()
    login(m, "mgr_cyz")
    m.goto(BASE + "/input/sales")
    m.set_input_files("#scan-file", os.path.join(S, "pos_export.csv"))
    expect(m.locator(".scan-status")).to_contain_text("Filled", timeout=20000)
    expect(m.locator("#platforms")).to_have_value("1090")
    expect(m.locator("#transactions")).to_have_value("131")
    expect(m.locator("#paycheck")).to_contain_text("match")
    shot(m, "05_sales_from_csv")
    ok("POS CSV export fills the sales form, including delivery platforms")
    # a remembered supplier must not overwrite what the receipt itself says
    m.goto(BASE + "/input/expense")
    m.set_input_files("#scan-file", os.path.join(S, "receipt_photo.jpg"))
    expect(m.locator(".scan-status")).to_contain_text("Filled", timeout=20000)
    expect(m.locator("#payment_mode")).to_have_value("PayNow")
    expect(m.locator("#category")).to_have_value("Cost of goods sold")
    ok("known supplier: the receipt's own payment mode (PayNow) wins over the remembered one")
    # ops and KPI shortcuts
    m.goto(BASE + "/input/ops")
    assert m.locator("#staff_on_shift").input_value() != ""
    expect(m.locator("#ops-more")).not_to_have_attribute("open", "")
    ok("operations form starts with the last report's staff numbers; issue boxes folded away")
    m.goto(BASE + "/input/kpi")
    m.click("#same-as-last")
    assert m.locator("#kpi-form .autofilled").count() >= 5
    shot(m, "06_kpi_same_as_last")
    ok("KPI form: one click fills empty boxes with last time's figures")
    ctx3.close()

    # ---- simpler menu ----
    login(p, "joe")
    assert p.locator(".nav > a").count() <= 7
    p.click(".nav-more summary")
    expect(p.locator(".nav-menu")).to_be_visible()
    expect(p.locator(".nav-menu")).to_contain_text("Admin")
    shot(p, "07_gm_menu")
    ok("GM menu: 7 everyday links + one 'More' menu (was 20 links)")
    p.goto(BASE + "/lang/zh")
    p.goto(BASE + "/input/expense")
    expect(p.locator(".scan-drop")).to_contain_text("扫描收据或发票")
    p.goto(BASE + "/lang/en")
    ok("new screens translate to Chinese")
    ctx.close()
    b.close()
srv.shutdown()
print(f"\nAll {len(passed)} checks passed.")
