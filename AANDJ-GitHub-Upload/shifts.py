"""Staff shifts and check-ins from the attendance machine.

A check-in is (badge, time). The badge is the staff ID / card number set up on the machine; it is stored on the Staff list.
Each check-in is matched to that person's shift on the same day:
  first punch  -> checked in (on time, or Late if after start + late_grace_min)
  later punch  -> checked out
Shifts with no check-in by start + noshow_min become No-show and raise an alert (automation.check_shifts).
"""
import csv
import io
from datetime import datetime, timedelta

import openpyxl

STATUS = {"scheduled": "Scheduled", "on_time": "Checked in", "late": "Late", "no_show": "No-show", "done": "Done", "off": "Leave / off"}
STATUS_CLASS = {"scheduled": "grey", "on_time": "green", "late": "amber", "no_show": "red", "done": "green", "off": "grey"}


def _setting(conn, key, default):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return int(r["value"]) if r and str(r["value"]).isdigit() else default


def parse_time(v):
    """Accept '2026-11-22 09:03', '2026-11-22T09:03:10', '22/11/2026 09:03', Excel datetimes."""
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    v = str(v or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(v[:19] if "%S" in fmt else v[:16], fmt)
        except ValueError:
            continue
    raise ValueError(f"Unreadable time: {v!r}")


def record(conn, badge, ts, source="machine", device=None, now=None):
    """Store one punch and update the matching shift. Returns (status_word, staff_name or None)."""
    badge = str(badge).strip()
    ts = parse_time(ts)
    staff = conn.execute("SELECT * FROM staff WHERE badge=? AND active=1", (badge,)).fetchone()
    received = (now or datetime.now()).isoformat(timespec="seconds")
    cur = conn.execute("INSERT OR IGNORE INTO checkins(badge, staff_id, ts, source, device, received_at) VALUES (?,?,?,?,?,?)",
                       (badge, staff["id"] if staff else None, ts.isoformat(sep=" "), source, device, received))
    if not cur.rowcount:
        prev = conn.execute("SELECT id, shift_id FROM checkins WHERE badge=? AND ts=?", (badge, ts.isoformat(sep=" "))).fetchone()
        if not staff or prev["shift_id"]:
            return "duplicate", staff["name"] if staff else None
        conn.execute("UPDATE checkins SET staff_id=? WHERE id=?", (staff["id"], prev["id"]))
        return _apply(conn, staff, ts, prev["id"])
    if not staff:
        return "unknown badge", None
    return _apply(conn, staff, ts, cur.lastrowid)


def rematch(conn, shop_id):
    """Match saved check-ins that arrived before their shift existed (e.g. file imported before the roster was set up)."""
    rows = conn.execute("""SELECT ci.id, ci.ts, st.* FROM checkins ci JOIN staff st ON st.badge=ci.badge AND st.active=1
                           WHERE ci.shift_id IS NULL AND st.shop_id=? ORDER BY ci.ts""", (shop_id,)).fetchall()
    n = 0
    for r in rows:
        conn.execute("UPDATE checkins SET staff_id=? WHERE id=?", (r[2], r[0]))
        staff = conn.execute("SELECT * FROM staff WHERE id=?", (r[2],)).fetchone()
        if _apply(conn, staff, parse_time(r["ts"]), r[0])[0] != "no shift":
            n += 1
    return n


def _apply(conn, staff, ts, checkin_id):
    day = ts.date().isoformat()
    shift = conn.execute("SELECT * FROM shifts WHERE staff_id=? AND date=? AND status!='off' ORDER BY abs(strftime('%s', date || ' ' || start) - strftime('%s', ?)) LIMIT 1",
                         (staff["id"], day, ts.isoformat(sep=" "))).fetchone()
    if not shift:
        return "no shift", staff["name"]
    conn.execute("UPDATE checkins SET shift_id=? WHERE id=?", (shift["id"], checkin_id))
    start = datetime.fromisoformat(f"{day} {shift['start']}")
    if not shift["checkin_at"]:
        late = ts > start + timedelta(minutes=_setting(conn, "late_grace_min", 10))
        status = "late" if late else "on_time"
        conn.execute("UPDATE shifts SET checkin_at=?, status=? WHERE id=?", (ts.isoformat(sep=" "), status, shift["id"]))
        return STATUS[status], staff["name"]
    if ts > datetime.fromisoformat(shift["checkin_at"]) + timedelta(minutes=30):
        conn.execute("UPDATE shifts SET checkout_at=? WHERE id=?", (ts.isoformat(sep=" "), shift["id"]))
        return "checked out", staff["name"]
    return "duplicate", staff["name"]


def read_file(data, filename):
    """Rows of (badge, time) from a machine export: CSV or Excel with columns like ID / No / Badge and Time / Date+Time."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        ws = openpyxl.load_workbook(io.BytesIO(data), data_only=True).active
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
    else:
        text = data.decode("utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(text), delimiter="\t" if text.count("\t") > text.count(",") else ","))
    rows = [r for r in rows if any(c not in (None, "") for c in r)]
    if not rows:
        return []
    head = [str(c or "").strip().lower() for c in rows[0]]

    def col(*names):
        for i, h in enumerate(head):
            if any(n in h for n in names):
                return i
        return None
    b = col("badge", "ac-no", "ac no", "user id", "userid", "emp", "staff id", "id", "no.")
    t, d = col("datetime", "date/time", "time"), col("date")
    out = []
    for r in rows[1:]:
        try:
            badge = r[b] if b is not None else r[0]
            if t is not None and d is not None and d != t:
                dv, tv = r[d], r[t]
                dv = dv.strftime("%Y-%m-%d") if isinstance(dv, datetime) else str(dv).strip()
                tv = tv.strftime("%H:%M:%S") if hasattr(tv, "strftime") else str(tv).strip()
                when = parse_time(tv) if len(tv) > 10 else parse_time(f"{dv} {tv}")
            else:
                when = parse_time(r[t] if t is not None else r[1])
            if badge not in (None, ""):
                out.append((str(badge).split(".")[0] if isinstance(badge, float) else str(badge), when))
        except (ValueError, IndexError):
            continue
    return out


def mark_no_shows(conn, now):
    """Shifts that started more than noshow_min ago with no check-in -> no_show. Returns the newly marked rows."""
    limit = _setting(conn, "noshow_min", 60)
    rows = conn.execute("""SELECT sh.*, st.name staff_name FROM shifts sh JOIN staff st ON st.id=sh.staff_id
                           WHERE sh.status='scheduled' AND sh.checkin_at IS NULL AND sh.date >= ?""",
                        ((now - timedelta(days=7)).date().isoformat(),)).fetchall()
    marked = []
    for r in rows:
        if now >= datetime.fromisoformat(f"{r['date']} {r['start']}") + timedelta(minutes=limit):
            conn.execute("UPDATE shifts SET status='no_show' WHERE id=?", (r["id"],))
            marked.append(r)
    return marked


def remove_staff(conn, staff_id, today):
    """Staff left: mark inactive and clear their shifts from tomorrow on (history is kept)."""
    conn.execute("UPDATE staff SET active=0 WHERE id=?", (staff_id,))
    return conn.execute("DELETE FROM shifts WHERE staff_id=? AND date>? AND checkin_at IS NULL", (staff_id, today.isoformat())).rowcount
