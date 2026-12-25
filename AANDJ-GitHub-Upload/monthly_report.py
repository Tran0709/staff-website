"""Monthly shop report: the printable 2-page dashboard (sales overview, costs & profit, KPI scorecard, insights).

`build(conn, shops, month)` gathers the figures for one shop or the whole group; templates/report.html lays them out;
`to_pdf(html)` prints that page to PDF with headless Chromium (Playwright), when it is installed.
Chart colours are the validated categorical palette (fixed per shop, never by rank); deltas use ▲/▼ plus colour.
"""
import html as _html
import math
from datetime import date, timedelta

from markupsafe import Markup

import reports as R

SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]  # categorical slots 1–5 (validated), fixed per shop id order
PAY_COLORS = {"Card": "#2a78d6", "PayNow": "#eb6834", "Cash": "#1baf7a", "Platforms": "#eda100"}
GOOD, WARN, CRIT = "#0ca30c", "#fab219", "#d03b3b"
SHORT = {"CYZ": "Cai Yuan Zi", "SIM": "Simply", "BRW": "Brow Secrets", "VEN": "Venue", "AIW": "AI Wellness"}


def money(v, dp=0):
    if v is None:
        return "–"
    return ("-" if v < 0 else "") + f"S${abs(v):,.{dp}f}"


def pct(a, b):
    return (a - b) / b * 100 if b else None


def delta(v, good_up=True, unit="%"):
    if v is None:
        return Markup("<span class='muted'>–</span>")
    if abs(v) < 0.5:
        return Markup(f"<span class='flat'>= 0{unit}</span>")
    good = (v >= 0) == good_up
    return Markup(f"<span class='{'pos' if good else 'neg'}'>{'▲' if v >= 0 else '▼'} {abs(v):.0f}{unit}</span>")


def short(shop):
    return SHORT.get(shop["code"], shop["name"])


# ---------------------------------------------------------------- inline SVG charts (no external scripts, prints cleanly)
def sparkline(vals, color="#2a78d6", w=250, h=54):
    if not vals or not any(vals):
        return Markup("<div class='spark empty'></div>")
    mx, mn = max(vals), min(vals)
    rng = (mx - mn) or 1
    pts = [(i * (w - 4) / max(1, len(vals) - 1) + 2, h - 4 - (v - mn) / rng * (h - 12)) for i, v in enumerate(vals)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    return Markup(f"<svg viewBox='0 0 {w} {h}' class='spark' preserveAspectRatio='none'><polygon points='2,{h - 2} {line} {w - 2},{h - 2}' "
                  f"fill='{color}' opacity='.14'/><polyline points='{line}' fill='none' stroke='{color}' stroke-width='2' "
                  f"stroke-linejoin='round' vector-effect='non-scaling-stroke'/><circle cx='{pts[-1][0]:.1f}' cy='{pts[-1][1]:.1f}' r='3.5' fill='{color}'/></svg>")


def minibars(vals, color="#2a78d6", w=250, h=54, labels=None):
    if not vals or not any(vals):
        return Markup("<div class='spark empty'></div>")
    mx = max(vals) or 1
    n = len(vals)
    bw = (w - 2 * (n - 1)) / n
    out = [f"<svg viewBox='0 0 {w} {h}' class='spark' preserveAspectRatio='none'>"]
    for i, v in enumerate(vals):
        bh = max(1, v / mx * (h - 6))
        tip = f"<title>{_html.escape(labels[i])}: {money(v)}</title>" if labels else ""
        out.append(f"<rect x='{i * (bw + 2):.1f}' y='{h - bh:.1f}' width='{bw:.1f}' height='{bh:.1f}' rx='2' fill='{color}'>{tip}</rect>")
    return Markup("".join(out) + "</svg>")


def donut(parts, centre, size=200, hole=0.6):
    total = sum(p[1] for p in parts) or 1
    cx = cy = size / 2
    r1, r0 = size / 2 - 4, (size / 2 - 4) * hole
    a = -math.pi / 2
    segs = []
    for part in parts:
        label, v, col = part[:3]
        key = part[3] if len(part) > 3 else label
        if v <= 0:
            continue
        sweep = min(v / total * 2 * math.pi, 2 * math.pi - 1e-4)
        a2 = a + sweep
        large = 1 if sweep > math.pi else 0
        pt = lambda r, ang: (cx + r * math.cos(ang), cy + r * math.sin(ang))  # noqa: E731
        x1, y1 = pt(r1, a)
        x2, y2 = pt(r1, a2)
        x3, y3 = pt(r0, a2)
        x4, y4 = pt(r0, a)
        segs.append(f"<path d='M{x1:.1f},{y1:.1f} A{r1},{r1} 0 {large} 1 {x2:.1f},{y2:.1f} L{x3:.1f},{y3:.1f} A{r0},{r0} 0 {large} 0 "
                    f"{x4:.1f},{y4:.1f} Z' fill='{col}' stroke='#fcfcfb' stroke-width='2' class='pick' data-key='{_html.escape(str(key))}'><title>{_html.escape(label)}: "
                    f"{v / total * 100:.0f}%</title></path>")
        a = a2
    return Markup(f"<svg viewBox='0 0 {size} {size}' width='{size}' height='{size}'>{''.join(segs)}"
                  f"<text x='{cx}' y='{cy - 4}' text-anchor='middle' class='dn-v'>{centre}</text>"
                  f"<text x='{cx}' y='{cy + 16}' text-anchor='middle' class='dn-l'>net sales</text></svg>")


def stacked_days(days, series, w=760, h=240):
    """series = [(label, colour, [value per day], key)]; one bar per day, stacked."""
    return stacked_bars([f"{d:%d %b}" for d in days], [d.weekday() == 0 or i == 0 for i, d in enumerate(days)], series, w, h)


def stacked_bars(xlabels, ticks, series, w=760, h=240):
    """One stacked bar per x label; ticks[i] says whether to print that label under the axis."""
    pad_l, pad_b, pad_t = 46, 26, 10
    n = len(xlabels)
    totals = [sum(s[2][i] for s in series) for i in range(n)]
    mx = max(totals) if totals else 0
    if not mx:
        return Markup("<div class='spark empty' style='height:120px'></div>")
    step = 10 ** max(0, int(math.log10(mx)))
    top = (int(mx / step) + 1) * step
    bw = (w - pad_l - 4) / n - 2
    ih = h - pad_b - pad_t
    out = [f"<svg viewBox='0 0 {w} {h}' class='chart'>"]
    for k in range(5):
        v = top * k / 4
        y = pad_t + ih - v / top * ih
        lab = f"{v / 1000:.0f}k" if top >= 4000 else f"{v:,.0f}"
        out.append(f"<line x1='{pad_l}' x2='{w}' y1='{y:.1f}' y2='{y:.1f}' class='grid'/>"
                   f"<text x='{pad_l - 6}' y='{y + 4:.1f}' class='ax' text-anchor='end'>{lab}</text>")
    for i in range(n):
        x = pad_l + 2 + i * (bw + 2)
        y = pad_t + ih
        for item in series:
            label, col, vals = item[:3]
            key = item[3] if len(item) > 3 else label
            v = vals[i]
            sh = v / top * ih
            if sh <= 0:
                continue
            y -= sh
            out.append(f"<rect x='{x:.1f}' y='{y:.1f}' width='{bw:.1f}' height='{max(0.5, sh - 1.5):.1f}' rx='1.5' fill='{col}' class='pick' data-key='{_html.escape(str(key))}'>"
                       f"<title>{xlabels[i]} · {_html.escape(label)}: {money(v)}</title></rect>")
        if ticks[i]:
            out.append(f"<text x='{x + bw / 2:.1f}' y='{h - 8}' class='ax' text-anchor='middle'>{xlabels[i]}</text>")
    return Markup("".join(out) + "</svg>")


# ---------------------------------------------------------------- data
def _period(conn, shops, a, b):
    tot = {"net": 0.0, "cust": 0, "cost": 0.0, "exp": {}}
    per = {}
    for s in shops:
        m, e = R.metrics(conn, s["id"], a, b)
        per[s["id"]] = (m, e)
        tot["net"] += m["net_sales"]
        tot["cust"] += m["customers"]
        tot["cost"] += m["total_expenses"]
        for k, v in e.items():
            tot["exp"][k] = tot["exp"].get(k, 0) + v
    tot["profit"] = tot["net"] - tot["cost"]
    tot["avg"] = tot["net"] / tot["cust"] if tot["cust"] else 0
    return tot, per


def _running(vals):
    out, t = [], 0.0
    for v in vals:
        t += v
        out.append(t)
    return out


def roster(conn, shops):
    """Each shop's current payroll from the Staff list: headcount and monthly pay incl. employer CPF."""
    out = {}
    for s in shops:
        r = conn.execute("SELECT COUNT(*) n, COALESCE(SUM(monthly_pay * (1 + cpf_rate / 100.0)), 0) pay FROM staff WHERE shop_id=? AND active=1",
                         (s["id"],)).fetchone()
        out[str(s["id"])] = {"heads": r["n"], "pay": round(r["pay"], 2)}
    return out


def _model(conn, shops, group, colour, days, idx, by, d1, d2, year, month, cur, prv, cur_per, prv_per, budget, pay_daily):
    """Raw numbers for the in-page cross-filtering (static/report.js): per series per day, per series per month,
    previous month and budget. Series = shops in the group report, payment methods in a one-shop report."""
    ids = [s["id"] for s in shops]
    ph = ",".join("?" * len(ids))
    n = len(days)
    blank = lambda: {k: [0.0] * n for k in ("n", "c", "x", "g", "s", "r", "m")}  # noqa: E731
    shop_day = {s["id"]: blank() for s in shops}
    for (sid, dt), row in by.items():
        i = idx[dt]
        shop_day[sid]["n"][i] += row["net"]
        shop_day[sid]["c"][i] += row["customers"]
    cat_key = {"Cost of goods sold": "g", "Staff": "s", "Rent": "r", "Marketing": "m"}
    for row in conn.execute(f"""SELECT shop_id, date, category, SUM(amount) a FROM expenses WHERE shop_id IN ({ph}) AND date>=? AND date<?
                                AND {R.COUNTED} GROUP BY shop_id, date, category""", (*ids, d1.isoformat(), d2.isoformat())):
        i = idx.get(row["date"])
        if i is None:
            continue
        shop_day[row["shop_id"]]["x"][i] += row["a"]
        if row["category"] in cat_key:
            shop_day[row["shop_id"]][cat_key[row["category"]]][i] += row["a"]
    r2 = lambda arr: [round(v, 2) for v in arr]  # noqa: E731
    months = [f"{year}-{m:02d}" for m in range(1, 13)]
    month_data = {}
    for s in shops:
        mn, mx, mc, mst = [], [], [], []
        for mo in months:
            if mo > month:
                mn.append(0); mx.append(0); mc.append(0); mst.append(0)  # noqa: E702
                continue
            a, b = R.month_bounds(mo)
            st = R.sales_totals(conn, s["id"], a, b)
            mn.append(round(st["net"], 2))
            mc.append(st["customers"])
            ex = R.expenses_by_cat(conn, s["id"], a, b)
            mx.append(round(sum(ex.values()), 2))
            mst.append(round(ex.get("Staff", 0), 2))  # salaries, CPF, commission, bonuses actually booked
        month_data[str(s["id"])] = {"n": mn, "x": mx, "c": mc, "st": mst}
    bud = {}
    for s in shops:
        b = {row["line"]: row["amount"] for row in conn.execute(
            "SELECT line, amount FROM budgets WHERE shop_id=? AND month=? AND kind='budget'", (s["id"], month))}
        bud[str(s["id"])] = {"sales": b.get("Sales"), "cost": sum(v for k, v in b.items() if k != "Sales") or None,
                             "g": b.get("Cost of goods sold"), "r": b.get("Rent"), "m": b.get("Marketing")}
    model = {
        "group": group, "days": [d.isoformat() for d in days], "dayLabels": [f"{d:%d %b}" for d in days],
        "months": [date(year, m, 1).strftime("%b") for m in range(1, 13)], "monthIdx": int(month[5:]) - 1,
        "shops": [{"key": str(s["id"]), "name": short(s), "colour": colour[s["id"]]} for s in shops],
        "shopDay": {str(sid): {k: r2(v) for k, v in d.items()} for sid, d in shop_day.items()},
        "shopMonth": month_data,
        "prev": {str(s["id"]): {"n": prv_per[s["id"]][0]["net_sales"], "c": prv_per[s["id"]][0]["customers"],
                                "x": prv_per[s["id"]][0]["total_expenses"]} for s in shops},
        "budget": bud,
        "roster": roster(conn, shops),
    }
    if not group:  # one shop: the clickable series are payment methods (sales only)
        model["pay"] = [{"key": k, "name": k, "colour": PAY_COLORS[k]} for k in PAY_COLORS if any(pay_daily[k])]
        model["payDay"] = {k: r2(pay_daily[k]) for k in PAY_COLORS if any(pay_daily[k])}
    return model


def build(conn, shops, month, all_shops=None):
    """Everything the report template needs, for `shops` (one shop or the group) and `month` ('YYYY-MM')."""
    all_shops = all_shops or shops
    colour = {s["id"]: SERIES[i % len(SERIES)] for i, s in enumerate(all_shops)}  # colour follows the shop, never its rank
    prev = R.prev_month(month)
    d1, d2 = R.month_bounds(month)
    p1, p2 = R.month_bounds(prev)
    ids = [s["id"] for s in shops]
    ph = ",".join("?" * len(ids))
    cur, cur_per = _period(conn, shops, d1, d2)
    prv, prv_per = _period(conn, shops, p1, p2)
    cats = [r["name"] for r in conn.execute("SELECT name FROM categories ORDER BY sort")]
    budget = {}
    for r in conn.execute(f"SELECT line, SUM(amount) a FROM budgets WHERE month=? AND kind='budget' AND shop_id IN ({ph}) GROUP BY line",
                          (month, *ids)):
        budget[r["line"]] = r["a"]
    bud_sales = budget.get("Sales")
    bud_cost = sum(v for k, v in budget.items() if k != "Sales") or None

    days = [d1 + timedelta(i) for i in range((d2 - d1).days)]
    rows = conn.execute(f"""SELECT shop_id, date, net, customers, cash, paynow, card, platforms FROM daily_sales
                            WHERE shop_id IN ({ph}) AND date>=? AND date<?""", (*ids, d1.isoformat(), d2.isoformat())).fetchall()
    by = {(r["shop_id"], r["date"]): r for r in rows}
    idx = {day.isoformat(): i for i, day in enumerate(days)}
    daily_tot, daily_cust = [0.0] * len(days), [0] * len(days)
    per_shop_daily = {s["id"]: [0.0] * len(days) for s in shops}
    pay_daily = {k: [0.0] * len(days) for k in PAY_COLORS}
    pay_tot = {k: 0.0 for k in PAY_COLORS}
    for (sid, dt), r in by.items():
        i = idx[dt]
        daily_tot[i] += r["net"]
        daily_cust[i] += r["customers"]
        per_shop_daily[sid][i] += r["net"]
        for k, col in (("Card", "card"), ("PayNow", "paynow"), ("Cash", "cash"), ("Platforms", "platforms")):
            pay_daily[k][i] += r[col]
            pay_tot[k] += r[col]
    cost_daily, cogs_daily = [0.0] * len(days), [0.0] * len(days)
    cat_daily = {}
    for r in conn.execute(f"""SELECT date, category, SUM(amount) a FROM expenses WHERE shop_id IN ({ph}) AND date>=? AND date<? AND {R.COUNTED}
                              GROUP BY date, category""", (*ids, d1.isoformat(), d2.isoformat())):
        i = idx.get(r["date"])
        if i is None:
            continue
        cost_daily[i] += r["a"]
        cat_daily.setdefault(r["category"], [0.0] * len(days))[i] += r["a"]
        if r["category"] == "Cost of goods sold":
            cogs_daily[i] += r["a"]

    group = len(shops) > 1
    if group:
        mix = sorted([(s, cur_per[s["id"]][0]["net_sales"], prv_per[s["id"]][0]["net_sales"]) for s in shops], key=lambda x: -x[1])
        mix_rows = [{"key": str(s["id"]), "label": short(s), "colour": colour[s["id"]], "value": v, "share": v / cur["net"] * 100 if cur["net"] else 0,
                     "delta": delta(pct(v, pv))} for s, v, pv in mix]
        mix_title = "SALES BY SHOP"
        daily_series = [(short(s), colour[s["id"]], per_shop_daily[s["id"]], str(s["id"])) for s in shops]
    else:
        mix_rows = [{"key": k, "label": k, "colour": PAY_COLORS[k], "value": v, "share": v / cur["net"] * 100 if cur["net"] else 0, "delta": ""}
                    for k, v in sorted(pay_tot.items(), key=lambda x: -x[1]) if v]
        mix_title = "SALES BY PAYMENT METHOD"
        daily_series = [(k, PAY_COLORS[k], pay_daily[k], k) for k in PAY_COLORS if pay_tot[k]]
    centre = f"S${cur['net'] / 1000:,.0f}k" if cur["net"] >= 10000 else money(cur["net"])

    profit_rows = []
    for s in shops:
        m, _ = cur_per[s["id"]]
        pm, _ = prv_per[s["id"]]
        bs = conn.execute("SELECT amount FROM budgets WHERE shop_id=? AND month=? AND kind='budget' AND line='Sales'", (s["id"], month)).fetchone()
        profit_rows.append({"key": str(s["id"]), "label": short(s), "colour": colour[s["id"]], "net": m["net_sales"], "cost": m["total_expenses"],
                            "profit": m["net_profit"], "margin": m["net_profit"] / m["net_sales"] * 100 if m["net_sales"] else None,
                            "vs_bud": delta(pct(m["net_sales"], bs["amount"]) if bs else None),
                            "vs_prev": delta(pct(m["net_profit"], pm["net_profit"]) if pm["net_profit"] > 0 else None)})
    cost_rows = sorted([{"cat": k, "actual": cur["exp"].get(k, 0), "budget": budget.get(k)} for k in cats
                        if cur["exp"].get(k, 0) or budget.get(k)], key=lambda r: -r["actual"])
    cmax = max([max(r["actual"], r["budget"] or 0) for r in cost_rows] or [1]) or 1
    for r in cost_rows:
        r["var"] = r["actual"] - r["budget"] if r["budget"] is not None else None
        r["of_sales"] = r["actual"] / cur["net"] * 100 if cur["net"] else None
        r["bar"] = r["actual"] / cmax * 100
        r["tick"] = (r["budget"] or 0) / cmax * 100
        r["over"] = r["budget"] is not None and r["actual"] > r["budget"]

    sc = R.scorecard(conn, shops, month)

    def fmtv(v, unit):
        if not isinstance(v, (int, float)):
            return "–"
        return money(v) if unit == "S$" else (f"{v:.1f}%" if unit == "%" else f"{v:,.0f}")

    score_rows = []
    for s in sc:
        g, a, r = s["counts"]["green"], s["counts"]["amber"], s["counts"]["red"]
        n = max(1, g + a + r)
        weak = next((i for i in s["rows"] if i["status"] == "red"), None) or next((i for i in s["rows"] if i["status"] == "amber"), None)
        score_rows.append({"key": str(s["shop"]["id"]), "label": short(s["shop"]), "colour": colour[s["shop"]["id"]], "g": g, "a": a, "r": r,
                           "gw": g / n * 100, "aw": a / n * 100, "rw": r / n * 100,
                           "weak": Markup(f"<b>{_html.escape(weak['label'])}</b> {fmtv(weak['value'], weak['unit'])} "
                                          f"<span class='muted'>· target {fmtv(weak['t']['target'], weak['unit'])}</span>") if weak else "–"})

    gross_margin = (cur["net"] - cur["exp"].get("Cost of goods sold", 0)) / cur["net"] * 100 if cur["net"] else None
    food = food_target = food_shop = None
    for s in shops:
        t = conn.execute("SELECT target FROM kpi_targets WHERE shop_id=? AND metric='food_cost_pct'", (s["id"],)).fetchone()
        if t and t["target"] is not None:
            food, food_target, food_shop = cur_per[s["id"]][0]["food_cost_pct"], t["target"], s["code"]
            break
    staff_pct = cur["exp"].get("Staff", 0) / cur["net"] * 100 if cur["net"] else None
    prev_staff = prv["exp"].get("Staff", 0) / prv["net"] * 100 if prv["net"] else None

    # automatic summary
    ins = []
    if cur["net"]:
        ins.append(Markup(f"<b>Net sales {money(cur['net'])}</b>, {delta(pct(cur['net'], prv['net']))} on {p1:%B}"
                          + (f" and {delta(pct(cur['net'], bud_sales))} against budget ({money(bud_sales)})." if bud_sales else ".")))
        if group:
            best = max(shops, key=lambda s: cur_per[s["id"]][0]["net_sales"])
            grow = max(shops, key=lambda s: pct(cur_per[s["id"]][0]["net_sales"], prv_per[s["id"]][0]["net_sales"]) or -1e9)
            gv = pct(cur_per[grow["id"]][0]["net_sales"], prv_per[grow["id"]][0]["net_sales"])
            ins.append(Markup(f"<b>{short(best)}</b> is the biggest shop at {cur_per[best['id']][0]['net_sales'] / cur['net'] * 100:.0f}% of "
                              f"sales; <b>{short(grow)}</b> grew fastest ({delta(gv)} month on month)."))
            lowm = min(shops, key=lambda s: (cur_per[s["id"]][0]["net_profit"] / cur_per[s["id"]][0]["net_sales"])
                       if cur_per[s["id"]][0]["net_sales"] else 0)
            ins.append(Markup(f"Net profit <b>{money(cur['profit'])}</b> ({cur['profit'] / cur['net'] * 100:.0f}% margin). "
                              f"Lowest margin: <b>{short(lowm)}</b>."))
        else:
            ins.append(Markup(f"Net profit <b>{money(cur['profit'])}</b> ({cur['profit'] / cur['net'] * 100:.0f}% margin), "
                              f"{delta(pct(cur['profit'], prv['profit']) if prv['profit'] > 0 else None)} on {p1:%B}."))
        over = sorted([r for r in cost_rows if r["over"]], key=lambda r: -r["var"])
        ins.append(Markup(("Over budget: " + ", ".join(f"<b>{_html.escape(r['cat'])}</b> by {money(r['var'])}" for r in over[:3]) + ".")
                          if over else "All cost lines are within budget."))
        ins.append(Markup(f"Customers {cur['cust']:,} ({delta(pct(cur['cust'], prv['cust']))}), average spend {money(cur['avg'], 2)} "
                          f"({delta(pct(cur['avg'], prv['avg']))})."))
    else:
        ins.append("No sales were recorded for this month.")
    alerts = conn.execute(f"SELECT COUNT(*) n FROM alerts WHERE resolved=0 AND (shop_id IS NULL OR shop_id IN ({ph}))", ids).fetchone()["n"]

    kpis = [
        {"m": "net", "t": "NET SALES", "v": money(cur["net"]), "chart": sparkline(daily_tot), "prev": delta(pct(cur["net"], prv["net"])),
         "bud": delta(pct(cur["net"], bud_sales)) if bud_sales else None},
        {"m": "cust", "t": "CUSTOMERS", "v": f"{cur['cust']:,}", "chart": minibars(daily_cust), "prev": delta(pct(cur["cust"], prv["cust"])), "bud": None},
        {"m": "avg", "t": "AVERAGE SPEND", "v": money(cur["avg"], 2), "chart": sparkline([t / c if c else 0 for t, c in zip(daily_tot, daily_cust)]),
         "prev": delta(pct(cur["avg"], prv["avg"])), "bud": None},
        {"m": "profit", "t": "NET PROFIT", "v": money(cur["profit"]), "chart": sparkline(_running([t - k for t, k in zip(daily_tot, cost_daily)])),
         "prev": delta(pct(cur["profit"], prv["profit"]) if prv["profit"] > 0 else None),
         "bud": delta(pct(cur["profit"], bud_sales - bud_cost)) if bud_sales and bud_cost and bud_sales > bud_cost else None},
    ]
    cost_kpis = []
    for title, cat in [("COST OF GOODS", "Cost of goods sold"), ("RENT", "Rent"), ("MARKETING", "Marketing")]:
        a = cur["exp"].get(cat, 0)
        if cat == "Cost of goods sold" or not group:  # one shop: running total through the month
            chart = sparkline(_running(cat_daily.get(cat, [0.0] * len(days))), "#eb6834")
        else:  # group: one bar per shop
            chart = minibars([cur_per[s["id"]][1].get(cat, 0) for s in shops], "#eb6834", labels=[short(s) for s in shops])
        cost_kpis.append({"m": cat, "t": title, "v": money(a), "chart": chart, "prev": delta(pct(a, prv["exp"].get(cat, 0)), False),
                          "bud": delta(pct(a, budget.get(cat)), False) if budget.get(cat) else None})
    cost_kpis.insert(0, {"m": "cost", "t": "TOTAL COSTS", "v": money(cur["cost"]), "chart": sparkline(_running(cost_daily), "#eb6834"),
                         "prev": delta(pct(cur["cost"], prv["cost"]), False), "bud": delta(pct(cur["cost"], bud_cost), False) if bud_cost else None})

    # ---- year to date: 1 January up to the end of the chosen month, against the same span last year and the year's budget
    year = int(month[:4])
    y1 = date(year, 1, 1)
    ytd, ytd_per = _period(conn, shops, y1, d2)
    ly, _ = _period(conn, shops, date(year - 1, 1, 1), date(d2.year - 1, d2.month, 1))  # same span, one year earlier
    ybud = {}
    for r in conn.execute(f"""SELECT line, SUM(amount) a FROM budgets WHERE kind='budget' AND month>=? AND month<=? AND shop_id IN ({ph})
                              GROUP BY line""", (f"{year}-01", month, *ids)):
        ybud[r["line"]] = r["a"]
    ybud_sales = ybud.get("Sales")
    ybud_cost = sum(v for k, v in ybud.items() if k != "Sales") or None
    months = [f"{year}-{m:02d}" for m in range(1, 13)]
    month_series = []
    for s in shops:
        vals = []
        for mo in months:
            a, b = R.month_bounds(mo)
            vals.append(R.sales_totals(conn, s["id"], a, b)["net"] if mo <= month else 0)
        month_series.append((short(s), colour[s["id"]], vals, str(s["id"])))
    # budget comparisons only cover months that have a budget, so a month without one isn't counted as "over budget"
    bud_months = [r["month"] for r in conn.execute(
        f"SELECT DISTINCT month FROM budgets WHERE kind='budget' AND month>=? AND month<=? AND shop_id IN ({ph}) ORDER BY month",
        (f"{year}-01", month, *ids))]
    bud_cmp = {"net": 0.0, "cost": 0.0}
    bud_cmp_shop = {s["id"]: 0.0 for s in shops}
    for mo in bud_months:
        t, per = _period(conn, shops, *R.month_bounds(mo))
        bud_cmp["net"] += t["net"]
        bud_cmp["cost"] += t["cost"]
        for sid, (m_, _) in per.items():
            bud_cmp_shop[sid] += m_["net_sales"]
    bud_cmp["profit"] = bud_cmp["net"] - bud_cmp["cost"]
    if not bud_months:
        bud_span = ""
    elif len(bud_months) == 1:
        bud_span = date(int(bud_months[0][:4]), int(bud_months[0][5:]), 1).strftime("%b")
    else:
        fm = lambda mo: date(int(mo[:4]), int(mo[5:]), 1).strftime("%b")  # noqa: E731
        bud_span = f"{fm(bud_months[0])}–{fm(bud_months[-1])}"
    ytd_rows = []
    for s in shops:
        m, _ = ytd_per[s["id"]]
        bs = conn.execute("SELECT COALESCE(SUM(amount),0) a FROM budgets WHERE shop_id=? AND kind='budget' AND line='Sales' AND month>=? AND month<=?",
                          (s["id"], f"{year}-01", month)).fetchone()["a"]
        m = dict(m)
        m["vs_bud"] = pct(bud_cmp_shop[s["id"]], bs) if bs else None
        ytd_rows.append({"key": str(s["id"]), "label": short(s), "colour": colour[s["id"]], "net": m["net_sales"], "cost": m["total_expenses"],
                         "profit": m["net_profit"], "margin": m["net_profit"] / m["net_sales"] * 100 if m["net_sales"] else None,
                         "budget": bs or None, "vs_bud": delta(m["vs_bud"]),
                         "share": m["net_sales"] / ytd["net"] * 100 if ytd["net"] else 0})
    ytd_months_with_data = sum(1 for i, mo in enumerate(months) if mo <= month and any(sr[2][i] for sr in month_series))
    ytd_kpis = [
        {"m": "ytd_net", "t": "NET SALES · YEAR TO DATE", "v": money(ytd["net"]), "prev": delta(pct(ytd["net"], ly["net"]) if ly["net"] else None),
         "bud": delta(pct(bud_cmp["net"], ybud_sales)) if ybud_sales else None},
        {"m": "ytd_cost", "t": "COSTS · YEAR TO DATE", "v": money(ytd["cost"]), "prev": delta(pct(ytd["cost"], ly["cost"]) if ly["cost"] else None, False),
         "bud": delta(pct(bud_cmp["cost"], ybud_cost), False) if ybud_cost else None},
        {"m": "ytd_profit", "t": "NET PROFIT · YEAR TO DATE", "v": money(ytd["profit"]),
         "prev": delta(pct(ytd["profit"], ly["profit"]) if ly["profit"] > 0 else None),
         "bud": delta(pct(bud_cmp["profit"], ybud_sales - ybud_cost)) if ybud_sales and ybud_cost and ybud_sales > ybud_cost else None},
        {"m": "ytd_cust", "t": "CUSTOMERS · YEAR TO DATE", "v": f"{ytd['cust']:,}", "prev": delta(pct(ytd["cust"], ly["cust"]) if ly["cust"] else None), "bud": None},
    ]

    model = _model(conn, shops, group, colour, days, idx, by, d1, d2, year, month, cur, prv, cur_per, prv_per, budget, pay_daily)

    return {
        "model": model,
        "year": year, "ytd": ytd, "ytd_kpis": ytd_kpis, "ytd_rows": ytd_rows, "ytd_months": ytd_months_with_data,
        "ytd_margin": ytd["profit"] / ytd["net"] * 100 if ytd["net"] else None,
        "ytd_vs_bud": delta(pct(bud_cmp["net"], ybud_sales)) if ybud_sales else "–", "ytd_budget": ybud_sales, "bud_span": bud_span,
        "month_chart": stacked_bars([date(year, m, 1).strftime("%b") for m in range(1, 13)], [True] * 12, month_series),
        "staff_chart": stacked_bars([date(year, m, 1).strftime("%b") for m in range(1, 13)], [True] * 12,
                                    [(short(sh), colour[sh["id"]], model["shopMonth"][str(sh["id"])]["st"], str(sh["id"])) for sh in shops]),
        "staff_heads": sum(v["heads"] for v in model["roster"].values()),
        "staff_payroll": sum(v["pay"] for v in model["roster"].values()),
        "month_legend": [(lab, col, key) for lab, col, _, key in month_series],
        "month": month, "d1": d1, "d2": d2 - timedelta(days=1), "prev_label": f"{p1:%b}", "group": group,
        "scope": "All shops" if group else shops[0]["name"], "company": None if group else shops[0]["company"],
        "kpis": kpis, "cost_kpis": cost_kpis, "mix_title": mix_title, "mix_rows": mix_rows,
        "donut": donut([(r["label"], r["value"], r["colour"], r["key"]) for r in mix_rows], centre),
        "daily_title": "DAILY SALES BY SHOP" if group else "DAILY SALES BY PAYMENT METHOD",
        "daily_legend": [(lab, col, key) for lab, col, _, key in daily_series], "daily_chart": stacked_days(days, daily_series),
        "gross_margin": gross_margin, "gm_chart": sparkline([(t - k) / t * 100 if t else 0 for t, k in zip(daily_tot, cogs_daily)], "#1baf7a"),
        "food": food, "food_target": food_target, "food_shop": SHORT.get(food_shop, "") if food_shop else "",
        "staff_pct": staff_pct, "staff_delta": delta(staff_pct - prev_staff if staff_pct is not None and prev_staff else None, False, " pts"),
        "prev_staff": prev_staff, "marketing": cur["exp"].get("Marketing", 0),
        "profit_rows": profit_rows, "total": cur, "total_margin": cur["profit"] / cur["net"] * 100 if cur["net"] else None,
        "total_vs_bud": delta(pct(cur["net"], bud_sales)) if bud_sales else "–",
        "total_vs_prev": delta(pct(cur["profit"], prv["profit"]) if prv["profit"] > 0 else None),
        "cost_rows": cost_rows, "score_rows": score_rows, "insights": ins, "alerts": alerts, "money": money,
    }


def to_pdf(html):
    """Print the report page to an A4-width PDF with headless Chromium. Returns bytes, or None if Playwright isn't installed."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            return page.pdf(width="1060px", print_background=True, margin={"top": "10px", "bottom": "10px"})
        finally:
            browser.close()
