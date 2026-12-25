"""Browser test of the monthly shop report: view + PDF download per role, access rules, buttons, monthly e-mail link.

    python tests/report_test.py
"""
import os
import shutil
import sys
import tempfile
import threading

WORK = os.path.join(tempfile.gettempdir(), "aandjrep")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK)
os.environ.update(AANDJ_DB=os.path.join(WORK, "t.db"), AANDJ_NO_SCHEDULER="1", AANDJ_NOW="2026-11-22 13:00:00")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import app as aandj  # noqa: E402
import automation  # noqa: E402
from playwright.sync_api import expect, sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

BASE = "http://127.0.0.1:5093"
SHOTS = os.path.join(HERE, "screenshots")
os.makedirs(SHOTS, exist_ok=True)
srv = make_server("127.0.0.1", 5093, aandj.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
MONTH = "2026-10"
passed = []


def ok(t):
    passed.append(t)
    print("✓", t)


def login(p, u):
    p.goto(BASE + "/login")
    p.fill("#username", u)
    p.fill("#password", "aandj123")
    p.click("button.big-submit")


def pdf_ok(page, url):
    with page.expect_download() as dl:
        page.evaluate(f"location.href = '{url}'")
    path = dl.value.path()
    data = open(path, "rb").read()
    assert data[:5] == b"%PDF-" and len(data) > 20000, (url, len(data))
    return dl.value.suggested_filename, len(data)


with sync_playwright() as pw:
    b = pw.chromium.launch()

    # ---- GM: group + one shop, view and PDF, buttons
    p = b.new_page(viewport={"width": 1280, "height": 900}, accept_downloads=True)
    login(p, "joe")
    p.goto(BASE + f"/pnl?month={MONTH}")
    p.click("#pnl-report")
    expect(p.locator("h1")).to_contain_text("AANDJ MONTHLY SHOP REPORT")
    expect(p.locator(".top .sub")).to_contain_text("All shops")
    expect(p.locator("#profit-table")).to_contain_text("Group")
    assert p.locator(".donutrow svg path").count() == 5
    assert p.locator("#insights li").count() >= 4
    p.screenshot(path=os.path.join(SHOTS, "report_group.png"), full_page=True)
    ok("GM: Monthly P&L › 'Monthly report' opens the group report (5 shops, insights)")
    # year to date
    expect(p.locator("#ytd h2")).to_contain_text("YEAR TO DATE · JAN – OCT 2026")
    expect(p.locator("#ytd-table")).to_contain_text("Group")
    ytd_total = p.locator("#ytd-table tr.tot td").nth(1).inner_text()
    month_total = p.locator("#profit-table tr.tot td").nth(1).inner_text()
    assert float(ytd_total.replace("S$", "").replace(",", "")) > float(month_total.replace("S$", "").replace(",", "")), (ytd_total, month_total)
    assert p.locator("#month-box rect.seg").count() >= 10
    ok(f"year-to-date section: Jan–Oct totals ({ytd_total} vs October {month_total}), monthly chart, table by shop")

    # ---- Power BI-style cross-filtering: every chart filters every card, on the same page
    card = lambda m: p.locator(f'.v[data-m="{m}"]').first.inner_text()  # noqa: E731
    num = lambda t: float(t.replace("S$", "").replace(",", ""))  # noqa: E731
    assert p.locator("#daily-box .barlab").count() >= 28, "daily bars need value labels"
    assert p.locator("#month-box .barlab").count() >= 3 and p.locator("#month-box .seglab").count() >= 5
    ok("bar charts show their values (daily totals; monthly totals + each shop's segment)")
    group_net, group_cust, group_ytd = card("net"), card("cust"), card("ytd_net")
    venue_row = p.locator("#mix-body tr", has_text="Venue")
    venue_net = venue_row.locator("td.n").first.inner_text()
    venue_row.click()
    expect(p.locator(".v[data-m=net]")).to_have_text(venue_net)
    assert "shop=all" in p.url and card("cust") != group_cust and card("ytd_net") != group_ytd
    expect(p.locator("#hl-chip")).to_contain_text("Venue")
    assert p.locator("#daily-box rect.seg.dim").count() > 50
    ok(f"clicking a shop (table row) filters every card on the same page: net sales {group_net} → {venue_net}")
    p.locator("#mix-body tr", has_text="Venue").click()
    expect(p.locator(".v[data-m=net]")).to_have_text(group_net)
    p.locator("#daily-box rect.col[data-i='4']").click(position={"x": 4, "y": 4})
    day_net = card("net")
    assert num(day_net) < num(group_net) / 10, day_net
    expect(p.locator("#hl-chip")).to_contain_text("05 Oct")
    expect(p.locator("#mix-body")).to_contain_text("%")
    ok(f"clicking a day's bar shows that day: net sales {day_net}, donut and table re-split for 05 Oct")
    seg = p.locator("#daily-box rect.seg[data-s='1'][data-i='9']")
    seg_val = seg.locator("title").text_content().split(": ")[-1]
    seg.click()
    expect(p.locator(".v[data-m=net]")).to_have_text(seg_val)
    expect(p.locator("#hl-chip")).to_contain_text("Cai Yuan Zi · 10 Oct")
    ok(f"clicking one piece of a stacked bar shows that shop on that day ({seg_val})")
    p.click("#clear-all")
    p.locator("#month-box rect.seg[data-s='2'][data-i='8']").click()
    expect(p.locator("#hl-chip")).to_contain_text("Simply · Sep")
    assert card("ytd_net") != group_ytd and card("net") != group_net
    ok(f"clicking a month segment filters the year cards to that shop and month ({card('ytd_net')})")
    p.click("#clear-all")
    # staff salaries chart, in the same row as the staff cost card
    chart_box = p.locator("#staff-row > .card").nth(0).bounding_box()
    card_box = p.locator("#staff-row > .card").nth(1).bounding_box()
    assert abs(chart_box["y"] - card_box["y"]) < 2 and card_box["x"] > chart_box["x"] + chart_box["width"] - 5, (chart_box, card_box)
    assert p.locator("#staff-box rect.seg").count() >= 10 and p.locator("#staff-box .barlab").count() >= 3
    expect(p.locator("#staff-row .k").nth(1)).to_contain_text("STAFF COST")
    ok("staff salaries chart sits in the same row as the staff cost card, with values on the bars")
    heads_all, staff_all = p.locator('[data-m="heads"]').inner_text(), card("staff")
    p.locator("#staff-box rect.seg[data-s='1'][data-i='8']").click()
    expect(p.locator("#hl-chip")).to_contain_text("Cai Yuan Zi · Sep")
    assert card("staff") != staff_all and card("staff") != "0.0%", card("staff")
    assert p.locator('[data-m="heads"]').inner_text() != heads_all
    ok(f"clicking a staff bar filters: staff cost {staff_all} → {card('staff')} (Cai Yuan Zi, Sep); headcount {heads_all} → "
       f"{p.locator('[data-m=heads]').inner_text()}")
    p.click("#clear-all")
    expect(p.locator('[data-m="heads"]')).to_have_text(heads_all)
    p.locator("#profit-table tr.pick", has_text="Brow Secrets").click()
    expect(p.locator("#hl-chip")).to_contain_text("Brow Secrets")
    p.click("#clear-all")
    expect(p.locator(".v[data-m=net]")).to_have_text(group_net)
    expect(p.locator("#hl-chip")).to_be_hidden()
    ok("table rows filter too; '✕ Clear all' restores every figure")
    p.locator("#mix-body tr", has_text="Simply").click()
    p.click("#open-shop")
    expect(p.locator(".top .sub")).to_contain_text("Simply Aesthetique")
    expect(p.locator("#filter-chip")).to_contain_text("show all shops")
    ok("'open full report →' opens that shop's own report (GM / Finance / accountant)")
    shop_net = card("net")
    paynow = p.locator("#mix-body tr", has_text="PayNow").locator("td.n").first.inner_text()
    p.locator(".legend .pick", has_text="PayNow").first.click()
    expect(p.locator("#hl-chip")).to_contain_text("PayNow")
    expect(p.locator(".v[data-m=net]")).to_have_text(paynow)
    p.locator(".legend .pick", has_text="PayNow").first.click()
    expect(p.locator(".v[data-m=net]")).to_have_text(shop_net)
    ok("in one shop's report, clicking PayNow switches net sales to PayNow's total (click again restores)")
    p.goto(BASE + f"/report?month={MONTH}&shop=all")
    name, size = pdf_ok(p, f"/report.pdf?month={MONTH}&shop=all")
    assert name == f"AANDJ-Report-All-shops-{MONTH}.pdf", name
    ok(f"GM: group PDF downloads ({name}, {size // 1024} KB)")
    p.goto(BASE + f"/report?month={MONTH}&shop=2")
    expect(p.locator(".top .sub")).to_contain_text("Simply Aesthetique")
    expect(p.locator(".donutrow")).to_contain_text("PayNow")
    p.screenshot(path=os.path.join(SHOTS, "report_shop.png"), full_page=True)
    name, size = pdf_ok(p, f"/report.pdf?month={MONTH}&shop=2")
    ok(f"GM: single-shop report shows sales by payment method; PDF downloads ({name})")
    p.goto(BASE + "/export")
    expect(p.locator("#report-form")).to_be_visible()
    p.select_option("#report-form select[name=shop]", "3")
    with p.expect_download() as dl:
        p.click("#report-pdf")
    assert dl.value.suggested_filename.startswith("AANDJ-Report-Brow-Secrets")
    ok("Export page: pick month + shop → Download PDF works")
    p.goto(BASE + "/audit")
    expect(p.locator("#audit")).to_contain_text("download report")
    ok("report downloads are recorded in the audit log")
    p.close()

    # ---- finance and accountant: any shop or group
    for user in ("amanda", "accountant"):
        p = b.new_page(accept_downloads=True)
        login(p, user)
        p.goto(BASE + f"/report?month={MONTH}&shop=all")
        expect(p.locator("h1")).to_contain_text("MONTHLY SHOP REPORT")
        assert p.locator(".bar select[name=shop] option").count() == 6
        pdf_ok(p, f"/report.pdf?month={MONTH}&shop=1")
        p.close()
        ok(f"{user}: can view the group and download any shop's PDF")

    # ---- owner: group only
    p = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, accept_downloads=True)
    login(p, "dong")
    assert any("Monthly report" in t for t in p.locator(".nav > a").all_inner_texts())
    p.click("#group-report")
    expect(p.locator(".top .sub")).to_contain_text("All shops")
    assert p.locator(".bar select[name=shop]").count() == 0
    assert p.goto(BASE + f"/report?month={MONTH}&shop=1").status == 403
    assert p.goto(BASE + f"/report.pdf?month={MONTH}&shop=1").status == 403
    p.goto(BASE + f"/report?month={MONTH}")
    group_net = p.locator(".v[data-m=net]").inner_text()
    simply_row = p.locator("#mix-body tr", has_text="Simply")
    simply_net = simply_row.locator("td.n").first.inner_text()
    simply_row.click()
    expect(p.locator("#hl-chip")).to_contain_text("Simply")
    expect(p.locator(".v[data-m=net]")).to_have_text(simply_net)
    assert p.locator(".v[data-m=profit]").inner_text() != "–" and p.locator(".v[data-m=ytd_net]").inner_text() != "–"
    assert "shop=" not in p.url and p.locator("#open-shop").is_hidden()
    ok(f"owner: clicking Simply changes the figures to Simply's (net sales {group_net} → {simply_net}); no single-shop report link")
    p.locator("#clear-all").click()
    expect(p.locator(".v[data-m=net]")).to_have_text(group_net)
    ok("owner: '✕ Clear all' puts the group totals back")
    p.screenshot(path=os.path.join(SHOTS, "report_phone.png"), full_page=True)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "sideways scroll on phone"
    ok("owner: group report only (single shops blocked); readable at phone width")
    p.close()

    # ---- manager: own shop only
    p = b.new_page(accept_downloads=True)
    login(p, "mgr_cyz")
    p.goto(BASE + "/costs")
    p.click("#costs-report")
    expect(p.locator(".top .sub")).to_contain_text("Cai Yuan Zi")
    assert p.goto(BASE + f"/report?month={MONTH}&shop=all").status == 403
    assert p.goto(BASE + f"/report?month={MONTH}&shop=2").status == 403
    pdf_ok(p, f"/report.pdf?month={MONTH}&shop=1")
    ok("manager: own shop's report from Costs; group and other shops blocked")
    p.close()

    # ---- COO and marketing: no access
    for user in ("nicholas", "jade"):
        p = b.new_page()
        login(p, user)
        assert p.goto(BASE + f"/report?month={MONTH}").status == 403
        p.close()
    ok("COO and Marketing: report blocked (no finance access)")

    # ---- monthly e-mail links the report
    c = aandj.connect()
    automation.run_all(c)
    body = c.execute("SELECT body FROM outbox WHERE kind='monthly_pnl' LIMIT 1").fetchone()
    assert body and "/report.pdf?month=" in body["body"], body
    ok("monthly e-mail to GM and Boss Dong links the report PDF")
    b.close()
srv.shutdown()
print(f"\nAll {len(passed)} checks passed.")
