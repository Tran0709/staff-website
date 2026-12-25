"""Reads uploaded files and pulls out form values, so staff check figures instead of typing them.

Sources, all free and local:
- PDF invoices / POS reports: embedded text (PyMuPDF); scanned PDFs are rendered and OCR'd.
- Photos: Windows' built-in OCR engine (winrt). If it isn't available the upload still works, it just isn't read.
- CSV / Excel exports from the POS: "label, value" rows or a header row plus one data row.

`extract(path, kind)` returns {"fields": {...}, "text": "...", "source": "pdf|ocr|sheet|none", "note": "..."}.
kind is "sales" (POS end-of-day report) or "expense" (receipt / invoice).
"""
import csv
import io
import os
import re
from datetime import date, datetime

GST_RATE = 9.0

# label patterns for a POS end-of-day (Z) report; first match wins, so specific ones come first
SALES_LABELS = [
    ("net", r"net\s*sales|nett\s*sales|net\s*total|sales\s*\(?net\)?"),
    ("gross", r"gross\s*sales|gross\s*total|total\s*sales|gross"),
    ("discounts", r"discounts?|disc\.?|promotions?"),
    ("refunds", r"refunds?|returns?|voids?"),
    ("paynow", r"pay\s*now|paynow|qr\s*pay|nets\s*qr"),
    ("platforms", r"grab(?:food)?|food\s*panda|foodpanda|deliveroo|delivery\s*platforms?|platforms?"),
    ("card", r"credit\s*cards?|cards?|visa|master\s*card|mastercard|amex|nets(?!\s*qr)"),
    ("cash", r"cash(?!\s*(?:deposit|in\s*drawer|float))"),
    ("transactions", r"no\.?\s*of\s*(?:transactions|receipts|bills|txns?)|transactions?|receipts?\s*count|bills?|txn\s*count|txns?"),
    ("customers", r"customers?|covers?|pax|guests?|no\.?\s*of\s*customers"),
]
COUNT_FIELDS = {"transactions", "customers"}

PAYMENT_WORDS = [("PayNow", r"pay\s*now|paynow"), ("Card", r"visa|master\s*card|mastercard|amex|credit|debit|card|nets"),
                 ("GIRO", r"giro"), ("Bank transfer", r"bank\s*transfer|fast\s*transfer|telegraphic|t/t|ibg"),
                 ("Cash", r"\bcash\b")]

CATEGORY_WORDS = [
    ("Cost of goods sold", r"vegetable|meat|pork|chicken|beef|seafood|fish|rice|noodle|grocer|wholesale|produce|ingredient|"
                           r"consumable|serum|cream|wax|supplies|stock|beverage|drinks"),
    ("Utilities", r"sp\s*group|sp\s*services|electric|water|gas|singtel|starhub|m1\b|internet|fibre|broadband|telco"),
    ("Rent", r"rent|landlord|management\s*fee|service\s*charge|property"),
    ("Marketing", r"meta|facebook|instagram|google\s*ads|tiktok|kol|influencer|advertis|printing|flyer|promotion"),
    ("Systems", r"pos\b|software|subscription|saas|lightspeed|square|booking\s*system|microsoft|google\s*workspace"),
    ("Professional fees", r"accounting|audit|legal|lawyer|recruit|licen[cs]e|acra|consult"),
    ("Staff", r"payroll|salary|cpf|bonus|commission"),
    ("Operations", r"clean|repair|maintenance|servic|plumb|aircon|tools?|hardware|delivery|lalamove|commission"),
]


# ---------------------------------------------------------------- reading files
def _ocr_image_bytes(data):
    """Windows built-in OCR. Returns text, or None when the engine isn't available."""
    try:
        import asyncio
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except Exception:
        return None
    data = _normalise_image(data)

    async def run():
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(data)
        await writer.store_async()
        await writer.flush_async()
        stream.seek(0)
        bitmap = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
        engine = OcrEngine.try_create_from_user_profile_languages()
        result = await engine.recognize_async(bitmap)
        # OCR returns label and amount columns separately; rebuild printed rows from word positions
        words = []
        for line in result.lines:
            for w in line.words:
                r = w.bounding_rect
                words.append((r.y + r.height / 2, r.x, r.height, _fix_digits(w.text)))
        words.sort()
        rows = []
        for y, x, h, t in words:
            if rows and abs(rows[-1][0] - y) < max(h, rows[-1][2]) * 0.6:
                rows[-1][3].append((x, t))
            else:
                rows.append([y, x, h, [(x, t)]])
        return "\n".join(_join_numbers(" ".join(t for _, t in sorted(r[3]))) for r in rows)

    try:
        return asyncio.run(run())
    except Exception:
        return None


_LOOKALIKE = str.maketrans({"ø": "0", "Ø": "0", "o": "0", "O": "0", "e": "0", "l": "1", "I": "1", "S": "5"})


def _fix_digits(token):
    """Common OCR slips inside numbers: ø/o/O/e → 0, l/I → 1, S → 5. Only for tokens that look like an amount:
    mostly digits, or made only of digit look-alikes plus a decimal point / comma (e.g. 'leo.øø' → '100.00')."""
    mostly_digits = sum(c.isdigit() for c in token) >= max(1, len(token) // 2)
    lookalike_amount = re.fullmatch(r"-?[\dlIoOøØeS.,]+", token) and re.search(r"[\d.,]", token) and len(token) >= 2
    if mostly_digits or lookalike_amount:
        token = token.translate(_LOOKALIKE)
        token = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", token)
    return token


def _join_numbers(line):
    """OCR often splits one amount into two words: '2, 900.00' → '2,900.00', '420. eo' → '420.00'."""
    line = re.sub(r"(\d),\s+(\d{3}(?:\.\d{1,2})?)(?![\d,])", r"\1,\2", line)
    return re.sub(r"(\d)\.\s+([\dølIoOe]{2})\b", lambda m: m.group(1) + "." + m.group(2).translate(_LOOKALIKE), line)


def _normalise_image(data):
    """Phone photos: fix rotation, convert to PNG and keep within the OCR engine's size limit."""
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        limit = 2600
        if max(im.size) > limit:
            im.thumbnail((limit, limit))
        if max(im.size) < 1000:  # small images read better enlarged
            im = im.resize((im.width * 2, im.height * 2))
        out = io.BytesIO()
        im.save(out, "PNG")
        return out.getvalue()
    except Exception:
        return data


def _pdf_text(path):
    import pymupdf
    doc = pymupdf.open(path)
    text = "\n".join(p.get_text() for p in doc)
    if len(text.strip()) > 20:
        return text, "pdf"
    pages = []
    for p in doc[:3]:  # scanned PDF: OCR the first pages
        t = _ocr_image_bytes(p.get_pixmap(dpi=200).tobytes("png"))
        if t:
            pages.append(t)
    return ("\n".join(pages), "ocr") if pages else ("", "none")


def _sheet_rows(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        return [[("" if c is None else str(c)) for c in row] for row in wb.active.iter_rows(values_only=True)]
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        return [row for row in csv.reader(f)]


def read_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _pdf_text(path)
    if ext in (".csv", ".xlsx", ".xlsm", ".txt"):
        rows = _sheet_rows(path)
        # header row + one data row → turn into "label value" lines
        if len(rows) >= 2 and sum(1 for c in rows[0] if c and not _num(c)) >= 2 and any(_num(c) is not None for c in rows[1]):
            pairs = [f"{h} {v}" for h, v in zip(rows[0], rows[1]) if h]
            return "\n".join(pairs), "sheet"
        return "\n".join(" ".join(c for c in r if c) for r in rows), "sheet"
    with open(path, "rb") as f:
        text = _ocr_image_bytes(f.read())
    return (text, "ocr") if text else ("", "none")


# ---------------------------------------------------------------- parsing
def _num(s):
    if s is None:
        return None
    s = str(s).strip()
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = re.sub(r"[^\d.]", "", s.replace(",", ""))
    if not s or s.count(".") > 1:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def _amounts_in(line):
    out = []
    for m in re.finditer(r"(?<![\w.])\(?-?(?:S\$|\$)?\s?\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\)?|(?<![\w.])\(?-?(?:S\$|\$)?\s?\d+(?:\.\d{1,2})?\)?", line):
        v = _num(m.group(0))
        if v is not None:
            out.append(v)
    return out


def _find_date(text):
    pats = [(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", "ymd"), (r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b", "dmy"),
            (r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{2})\b", "dmy2"),
            (r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(\d{4})\b", "dMy")]
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    for pat, kind in pats:
        for m in re.finditer(pat, text, re.I):
            a, b, c = m.groups()
            try:
                if kind == "ymd":
                    d = date(int(a), int(b), int(c))
                elif kind == "dmy":  # Singapore receipts are day-first
                    d = date(int(c), int(b), int(a))
                elif kind == "dmy2":
                    d = date(2000 + int(c), int(b), int(a))
                else:
                    d = date(int(c), months.index(b.lower()[:3]) + 1, int(a))
            except ValueError:
                continue
            if 2015 <= d.year <= date.today().year + 1:
                return d.isoformat()
    return None


def _label_value(lines, pattern, count=False):
    """Value on the same line as the label, or on the next line (PDF tables often split them)."""
    rx = re.compile(r"(?<![a-z])(?:" + pattern + r")(?![a-z])", re.I)
    for i, line in enumerate(lines):
        m = rx.search(line)
        if not m:
            continue
        rest = line[m.end():]
        vals = _amounts_in(rest) or (_amounts_in(lines[i + 1]) if i + 1 < len(lines) and not re.search(r"[a-z]{3}", lines[i + 1], re.I) else [])
        if vals:
            v = vals[-1]
            return int(round(abs(v))) if count else round(abs(v), 2)
    return None


def parse_sales(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    f = {}
    for key, pat in SALES_LABELS:
        v = _label_value(lines, pat, key in COUNT_FIELDS)
        if v is not None:
            f[key] = v
    # fill gaps from what we have
    if "gross" not in f and "net" in f:
        f["gross"] = round(f["net"] + f.get("discounts", 0) + f.get("refunds", 0), 2)
    if "net" in f and "gross" in f and f["gross"] < f["net"]:  # a "total" line that was really net
        f["gross"] = round(f["net"] + f.get("discounts", 0) + f.get("refunds", 0), 2)
    if "net" in f and "cash" not in f and any(k in f for k in ("card", "paynow", "platforms")):
        rest = round(f["net"] - sum(f.get(k, 0) for k in ("card", "paynow", "platforms")), 2)
        if rest >= 0:
            f["cash"] = rest
    if "transactions" in f and "customers" not in f:
        f["customers"] = f["transactions"]
    if "cash" in f:
        f["cash_deposit"] = f["cash"]
    d = _find_date(text)
    if d:
        f["date"] = d
    f.pop("net", None)  # the form recalculates net from gross − discounts − refunds
    return f


_NAME_WORDS = {"co", "co.", "pte", "ltd", "inc", "llp", "the", "and", "of", "for"}


def parse_expense(text, known_suppliers=()):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    low = text.lower()
    f = {}
    # supplier: a known one mentioned anywhere, else the first line that looks like a name
    for s in sorted(known_suppliers, key=len, reverse=True):
        if s and s.lower() in low:
            f["supplier"] = s
            break
    if "supplier" not in f:
        for l in lines[:6]:
            if (len(l) >= 3 and re.search(r"[A-Za-z]{3}", l) and not _amounts_in(l)
                    and not re.search(r"invoice|receipt|tax|date|tel|gst\s*reg|uen|www|http|@|page|bill\s*to", l, re.I)):
                # "SHENG SIONG" → "Sheng Siong", but keep short acronyms: "SP GROUP" → "SP Group"
                f["supplier"] = " ".join(w if len(w) <= 3 and w.lower() not in _NAME_WORDS else w.title() for w in l.split()) if l.isupper() else l
                break
    total = None
    for pat in (r"grand\s*total", r"total\s*(?:amount\s*)?(?:due|payable|paid)", r"amount\s*(?:due|payable|paid)", r"total\s*\(?incl",
                r"nett?\s*total", r"(?<!sub\s)(?<!sub)total"):
        total = _label_value(lines, pat)
        if total:
            break
    if not total:
        nums = [v for l in lines for v in _amounts_in(l) if "." in l]
        total = max(nums) if nums else None
    if total:
        f["amount"] = total
    # not the "GST Reg No" / "Tax invoice" lines – those hold registration numbers, not the tax amount
    tax_lines = [l for l in lines if not re.search(r"reg(?:istration)?\.?\s*no|tax\s*invoice|uen", l, re.I)]
    gst = _label_value(tax_lines, r"gst(?:\s*@?\s*\d+\s*%)?|tax\s*amount|tax")
    if gst is not None and total and 0 < gst < total * 0.2:
        f["gst"] = gst
    elif total and re.search(r"gst|tax\s*invoice", low):
        f["gst"] = round(total * GST_RATE / (100 + GST_RATE), 2)
    for mode, pat in PAYMENT_WORDS:
        if re.search(pat, low):
            f["payment_mode"] = mode
            break
    if re.search(r"amount\s*due|payment\s*due|due\s*date|terms|unpaid|balance\s*due|invoice", low) and not re.search(r"paid|change\s*due|thank\s*you", low):
        f["paid_status"] = "payable"
    else:
        f["paid_status"] = "paid"
    d = _find_date(text)
    if d:
        f["date"] = d
    cat = guess_category(f.get("supplier", "") + "\n" + text)
    if cat:
        f["category"] = cat
    return f


def guess_category(text):
    for cat, pat in CATEGORY_WORDS:
        if re.search(pat, text, re.I):
            return cat
    return None


def extract(path, kind, known_suppliers=()):
    try:
        text, source = read_text(path)
    except Exception as e:  # unreadable file: the upload still counts, nothing is filled
        return {"fields": {}, "text": "", "source": "none", "note": f"Could not read the file ({e.__class__.__name__})."}
    if not text.strip():
        return {"fields": {}, "text": "", "source": source,
                "note": "No text found in this file – please type the figures." if source != "none"
                else "This photo could not be read automatically – please type the figures."}
    fields = parse_sales(text) if kind == "sales" else parse_expense(text, known_suppliers)
    note = f"Filled {len(fields)} field(s) from the {'photo' if source == 'ocr' else 'file'} – please check them." if fields \
        else "The file was read, but no figures were recognised – please type them."
    return {"fields": fields, "text": text[:4000], "source": source, "note": note}
