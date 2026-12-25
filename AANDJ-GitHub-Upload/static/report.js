/* Monthly report – Power BI-style cross-filtering.
   Click a shop / payment method (donut, legend, table row, bar segment), a day (daily chart) or a month (year chart):
   every card, the donut, both bar charts and the tables update to that selection. Click again or "Clear all" to reset.
   Reads window.REPORT = {model, filterShops, reportUrl}. The server-drawn charts stay in place for the PDF / no-JS case. */
(function () {
  const R = window.REPORT, M = R.model;
  if (!M) return;
  const series = M.group ? M.shops : (M.pay || []);
  const onlyShop = M.group ? null : M.shops[0];
  const sel = { s: null, d: null, mo: null };
  const ND = M.days.length;

  // ------------------------------------------------------------ number formatting
  const money = (v, dp = 0) => v == null || isNaN(v) ? '–' : (v < 0 ? '-' : '') + 'S$' + Math.abs(v).toLocaleString('en-SG', { minimumFractionDigits: dp, maximumFractionDigits: dp });
  const compact = v => !v ? '' : v >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : v >= 1e4 ? Math.round(v / 1e3) + 'k' : v >= 1e3 ? (v / 1e3).toFixed(1) + 'k' : Math.round(v).toString();
  const intf = v => v == null ? '–' : Math.round(v).toLocaleString('en-SG');
  const pctf = v => v == null || !isFinite(v) ? '–' : v.toFixed(1) + '%';
  function delta(cur, prev, goodUp = true) {
    if (cur == null || prev == null || !prev) return "<span class='muted'>–</span>";
    const v = (cur - prev) / prev * 100;
    if (Math.abs(v) < 0.5) return "<span class='flat'>= 0%</span>";
    const good = (v >= 0) === goodUp;
    return `<span class='${good ? 'pos' : 'neg'}'>${v >= 0 ? '▲' : '▼'} ${Math.abs(v).toFixed(0)}%</span>`;
  }
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  // ------------------------------------------------------------ aggregation for the current selection
  const shopKeys = () => M.group ? (sel.s ? [sel.s] : M.shops.map(s => s.key)) : [onlyShop.key];
  const dayRange = () => sel.d == null ? [...Array(ND).keys()] : [sel.d];
  function monthTotals() {
    const t = { n: 0, c: 0, x: 0, g: 0, s: 0, r: 0, m: 0 };
    if (!M.group && sel.s) {                      // a payment method: only sales can be split that way
      for (const i of dayRange()) t.n += M.payDay[sel.s][i];
      for (const k of ['c', 'x', 'g', 's', 'r', 'm']) t[k] = null;
      return t;
    }
    for (const k of shopKeys()) for (const i of dayRange()) for (const f in t) t[f] += M.shopDay[k][f][i];
    return t;
  }
  function seriesValues() {                       // net sales per series for the selected day(s): donut, mix table
    return series.map(sr => {
      let v = 0;
      for (const i of dayRange()) v += M.group ? M.shopDay[sr.key].n[i] : M.payDay[sr.key][i];
      return v;
    });
  }
  function ytdTotals() {
    if (!M.group && sel.s) return null;
    const t = { n: 0, x: 0, c: 0 };
    const months = sel.mo == null ? [...Array(M.monthIdx + 1).keys()] : [sel.mo];
    for (const k of shopKeys()) for (const i of months) for (const f in t) t[f] += M.shopMonth[k][f][i];
    return t;
  }
  function sumOf(obj, keys, f) {
    let any = false, v = 0;
    for (const k of keys) { const x = obj[k] && obj[k][f]; if (x != null) { any = true; v += x; } }
    return any ? v : null;
  }

  // ------------------------------------------------------------ cards
  function setCard(m, text) {
    document.querySelectorAll(`[data-m="${m}"]`).forEach(el => {
      if (el.dataset.orig === undefined) el.dataset.orig = el.textContent;
      el.textContent = text;
    });
  }
  function setFoot(m, which, html) {
    document.querySelectorAll(`[data-${which}="${m}"]`).forEach(el => {
      if (el.dataset.orig === undefined) el.dataset.orig = el.innerHTML;
      el.innerHTML = html;
    });
  }
  function renderCards() {
    const t = monthTotals();
    const profit = t.x == null ? null : t.n - t.x;
    setCard('net', money(t.n));
    setCard('cust', t.c == null ? '–' : intf(t.c));
    setCard('avg', t.c ? money(t.n / t.c, 2) : '–');
    setCard('profit', money(profit));
    setCard('cost', money(t.x));
    setCard('Cost of goods sold', money(t.g));
    setCard('Rent', money(t.r));
    setCard('Marketing', money(t.m));
    setCard('gm', t.g == null || !t.n ? '–' : pctf((t.n - t.g) / t.n * 100));
    if (sel.mo != null && (M.group || !sel.s)) {
      let st = 0, nn = 0;
      for (const k of shopKeys()) { st += M.shopMonth[k].st[sel.mo]; nn += M.shopMonth[k].n[sel.mo]; }
      setCard('staff', nn ? pctf(st / nn * 100) : '–');
    } else setCard('staff', t.s == null || !t.n ? '–' : pctf(t.s / t.n * 100));
    // payroll from the Staff list follows the selected shop
    const ro = M.group ? (sel.s ? [sel.s] : M.shops.map(x => x.key)) : [onlyShop.key];
    setCard('heads', intf(ro.reduce((a, k) => a + (M.roster[k] ? M.roster[k].heads : 0), 0)));
    setCard('payroll', money(ro.reduce((a, k) => a + (M.roster[k] ? M.roster[k].pay : 0), 0)));
    // comparisons: vs last month only for a whole month; vs budget only for a whole month
    const keys = shopKeys(), whole = sel.d == null && (M.group || !sel.s);
    const p = { n: sumOf(M.prev, keys, 'n'), c: sumOf(M.prev, keys, 'c'), x: sumOf(M.prev, keys, 'x') };
    const b = { sales: sumOf(M.budget, keys, 'sales'), cost: sumOf(M.budget, keys, 'cost'), g: sumOf(M.budget, keys, 'g'),
                r: sumOf(M.budget, keys, 'r'), m: sumOf(M.budget, keys, 'm') };
    const dash = "<span class='muted'>–</span>";
    setFoot('net', 'dp', whole ? delta(t.n, p.n) : dash);
    setFoot('cust', 'dp', whole ? delta(t.c, p.c) : dash);
    setFoot('avg', 'dp', whole && p.c ? delta(t.n / t.c, p.n / p.c) : dash);
    setFoot('profit', 'dp', whole && p.n - p.x > 0 ? delta(profit, p.n - p.x) : dash);
    setFoot('cost', 'dp', dash); ['Cost of goods sold', 'Rent', 'Marketing'].forEach(c => setFoot(c, 'dp', dash));
    setFoot('net', 'db', whole ? delta(t.n, b.sales) : dash);
    setFoot('profit', 'db', whole && b.sales && b.cost ? delta(profit, b.sales - b.cost) : dash);
    setFoot('cost', 'db', whole ? delta(t.x, b.cost, false) : dash);
    setFoot('Cost of goods sold', 'db', whole ? delta(t.g, b.g, false) : dash);
    setFoot('Rent', 'db', whole ? delta(t.r, b.r, false) : dash);
    setFoot('Marketing', 'db', whole ? delta(t.m, b.m, false) : dash);
    const y = ytdTotals();
    setCard('ytd_net', y ? money(y.n) : '–');
    setCard('ytd_cost', y ? money(y.x) : '–');
    setCard('ytd_profit', y ? money(y.n - y.x) : '–');
    setCard('ytd_cust', y ? intf(y.c) : '–');
    document.querySelectorAll('.v[data-m]').forEach(el => el.classList.toggle('swapped', active()));
    document.querySelectorAll('[data-dp],[data-db]').forEach(el => { if (!active() && el.dataset.orig !== undefined) el.innerHTML = el.dataset.orig; });
    document.querySelectorAll('[data-m]').forEach(el => { if (!active() && el.dataset.orig !== undefined) el.textContent = el.dataset.orig; });
  }
  const active = () => sel.s != null || sel.d != null || sel.mo != null;

  // ------------------------------------------------------------ donut + mix table
  function renderDonut() {
    const box = document.getElementById('donut-box');
    if (!box) return;
    const vals = seriesValues(), total = vals.reduce((a, b) => a + b, 0) || 1;
    const size = 200, cx = 100, cy = 100, r1 = 96, r0 = 96 * 0.6;
    let a = -Math.PI / 2, paths = '';
    series.forEach((sr, i) => {
      const v = vals[i];
      if (v <= 0) return;
      const sw = Math.min(v / total * 2 * Math.PI, 2 * Math.PI - 1e-4), a2 = a + sw, lg = sw > Math.PI ? 1 : 0;
      const P = (r, t) => [cx + r * Math.cos(t), cy + r * Math.sin(t)].map(n => n.toFixed(1));
      const [x1, y1] = P(r1, a), [x2, y2] = P(r1, a2), [x3, y3] = P(r0, a2), [x4, y4] = P(r0, a);
      const dim = sel.s && sel.s !== sr.key ? ' dim' : '';
      paths += `<path class="xf${dim}" data-s="${sr.key}" d="M${x1},${y1} A${r1},${r1} 0 ${lg} 1 ${x2},${y2} L${x3},${y3} A${r0},${r0} 0 ${lg} 0 ${x4},${y4} Z" fill="${sr.colour}" stroke="#fcfcfb" stroke-width="2"><title>${esc(sr.name)}: ${money(v)} (${(v / total * 100).toFixed(0)}%)</title></path>`;
      a = a2;
    });
    const cv = sel.s ? vals[series.findIndex(s => s.key === sel.s)] : total;
    box.innerHTML = `<svg viewBox="0 0 ${size} ${size}" width="${size}" height="${size}">${paths}<text x="${cx}" y="${cy - 4}" text-anchor="middle" class="dn-v">${compact(cv) ? 'S$' + compact(cv) : 'S$0'}</text><text x="${cx}" y="${cy + 16}" text-anchor="middle" class="dn-l">${sel.d != null ? esc(M.dayLabels[sel.d]) : 'net sales'}</text></svg>`;
    const body = document.getElementById('mix-body');
    if (body) {
      body.innerHTML = series.map((sr, i) => ({ sr, v: vals[i] })).sort((p, q) => q.v - p.v).filter(o => o.v > 0 || M.group).map(({ sr, v }) => {
        const prev = M.group && sel.d == null ? delta(v, M.prev[sr.key] && M.prev[sr.key].n) : '';
        const dim = sel.s && sel.s !== sr.key ? ' dim' : '';
        return `<tr class="xf${dim}" data-s="${sr.key}"><td><span class="sw" style="background:${sr.colour}"></span>${esc(sr.name)}</td><td class="n">${money(v)}</td><td class="n muted">${(v / total * 100).toFixed(0)}%</td>${M.group ? `<td class="n">${prev}</td>` : ''}</tr>`;
      }).join('');
    }
  }

  // ------------------------------------------------------------ stacked bar charts with value labels
  function stacked(boxId, labels, rows, opts) {
    // rows: [{key, name, colour, vals: [...]}]; opts: {sel: index|null, onCol, segLabels}
    const box = document.getElementById(boxId);
    if (!box) return;
    const n = labels.length, W = 760, H = 250, L = 46, B = 26, T = 18, ih = H - B - T;
    const shown = rows.map(r => ({ ...r, on: !sel.s || sel.s === r.key }));
    const totals = labels.map((_, i) => shown.reduce((a, r) => a + (r.on ? r.vals[i] : 0), 0));
    const all = labels.map((_, i) => rows.reduce((a, r) => a + r.vals[i], 0));
    const mx = Math.max(...all, 0);
    if (!mx) { box.innerHTML = "<div class='spark empty' style='height:120px'></div>"; return; }
    const step = Math.pow(10, Math.floor(Math.log10(mx))), top = (Math.floor(mx / step) + 1) * step;
    const slot = (W - L - 4) / n, bw = slot - 2;
    let s = `<svg viewBox="0 0 ${W} ${H}" class="chart">`;
    for (let k = 0; k <= 4; k++) {
      const v = top * k / 4, y = T + ih - v / top * ih;
      s += `<line x1="${L}" x2="${W}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}" class="grid"/><text x="${L - 6}" y="${(y + 4).toFixed(1)}" class="ax" text-anchor="end">${compact(v) || 0}</text>`;
    }
    for (let i = 0; i < n; i++) {
      const x = L + 2 + i * slot, colDim = opts.sel != null && opts.sel !== i;
      s += `<rect class="col xf" data-i="${i}" x="${(x - 1).toFixed(1)}" y="${T}" width="${slot.toFixed(1)}" height="${ih}" fill="transparent"><title>${esc(labels[i])}: ${money(totals[i])} – click to filter</title></rect>`;
      let y = T + ih;
      for (const r of shown) {
        const v = r.vals[i], h = v / top * ih;
        if (h <= 0) continue;
        y -= h;
        const dim = (!r.on || colDim) ? ' dim' : '';
        s += `<rect class="seg xf${dim}" data-s="${r.key}" data-i="${i}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0.5, h - 1.5).toFixed(1)}" rx="1.5" fill="${r.colour}"><title>${esc(labels[i])} · ${esc(r.name)}: ${money(v)}</title></rect>`;
        if (opts.segLabels && r.on && !colDim && h > 15 && bw > 30) s += `<text class="seglab" x="${(x + bw / 2).toFixed(1)}" y="${(y + h / 2 + 4).toFixed(1)}" text-anchor="middle">${compact(v)}</text>`;
      }
      if (totals[i]) {
        const ty = T + ih - all[i] / top * ih - 4;
        s += `<text class="barlab${colDim ? ' dimt' : ''}" x="${(x + bw / 2).toFixed(1)}" y="${ty.toFixed(1)}" text-anchor="middle">${compact(totals[i])}</text>`;
      }
      if (opts.tick(i)) s += `<text x="${(x + bw / 2).toFixed(1)}" y="${H - 8}" class="ax" text-anchor="middle">${esc(labels[i])}</text>`;
    }
    box.innerHTML = s + '</svg>';
  }
  function renderDaily() {
    const rows = M.group ? M.shops.map(sr => ({ ...sr, vals: M.shopDay[sr.key].n })) : series.map(sr => ({ ...sr, vals: M.payDay[sr.key] }));
    stacked('daily-box', M.dayLabels, rows, { sel: sel.d, tick: i => i === 0 || new Date(M.days[i]).getDay() === 1, segLabels: false });
  }
  function renderMonths() {
    const rows = M.shops.map(sr => ({ ...sr, vals: M.shopMonth[sr.key].n.map((v, i) => i <= M.monthIdx ? v : 0) }));
    stacked('month-box', M.months, rows, { sel: sel.mo, tick: () => true, segLabels: true });
  }

  // ------------------------------------------------------------ tables, legends, chip
  function renderMarks() {
    document.querySelectorAll('.pick').forEach(el => el.classList.toggle('dim', !!sel.s && el.dataset.key !== sel.s));
    const chip = document.getElementById('hl-chip');
    if (!chip) return;
    chip.hidden = !active();
    const parts = [];
    if (sel.s) parts.push(esc((series.find(x => x.key === sel.s) || {}).name || sel.s));
    if (sel.d != null) parts.push(esc(M.dayLabels[sel.d]));
    if (sel.mo != null) parts.push(esc(M.months[sel.mo]) + ' (year & staff cards)');
    document.getElementById('hl-name').innerHTML = parts.join(' · ');
    const open = document.getElementById('open-shop');
    if (open) {
      const can = M.group && sel.s && R.filterShops.includes(sel.s);
      open.hidden = !can;
      if (can) open.href = R.reportUrl + '&shop=' + encodeURIComponent(sel.s);
    }
  }
  function renderStaff() {
    const rows = M.shops.map(sr => ({ ...sr, vals: M.shopMonth[sr.key].st.map((v, i) => i <= M.monthIdx ? v : 0) }));
    stacked('staff-box', M.months, rows, { sel: sel.mo, tick: () => true, segLabels: true });
  }
  function render() { renderCards(); renderDonut(); renderDaily(); renderMonths(); renderStaff(); renderMarks(); document.body.classList.toggle('filtered', active()); }

  // ------------------------------------------------------------ clicks (one handler for every chart, table and legend)
  document.addEventListener('click', e => {
    const seg = e.target.closest('.seg'), col = e.target.closest('.col'), item = e.target.closest('[data-s], .pick');
    const inMonth = e.target.closest('#month-box, #staff-box');
    if (seg) {
      const s = seg.dataset.s, i = +seg.dataset.i;
      const idxKey = inMonth ? 'mo' : 'd';
      const same = sel.s === s && sel[idxKey] === i;
      sel.s = same ? null : s; sel[idxKey] = same ? null : i;
    } else if (col) {
      const i = +col.dataset.i, idxKey = inMonth ? 'mo' : 'd';
      sel[idxKey] = sel[idxKey] === i ? null : i;
    } else if (item) {
      const s = item.dataset.s || item.dataset.key;
      if (!series.some(x => x.key === s) && !(M.group && M.shops.some(x => x.key === s))) return;
      sel.s = sel.s === s ? null : s;
    } else if (e.target.closest('#clear-all')) {
      sel.s = sel.d = sel.mo = null;
    } else return;
    render();
  });
  window.clearHl = () => { sel.s = sel.d = sel.mo = null; render(); };
  render();
})();
