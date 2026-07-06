"""
pdf_template.py — Equity research report layout, rendered with ReportLab.

A modern take on the sell-side one-pager: a slim ink masthead + wordmark, a
rating/price header strip, a populated Company Data rail (live market data), an
editorial right column, then financials, charts, verification and rationale.

Typography is IBM Plex Sans (text) + IBM Plex Mono (all figures) embedded from
./fonts; it degrades to Helvetica if the TTFs are missing. Money figures render
"Rs." for the rupee sign. All content comes from the dict produced by
extractor.py / market_data.py (see report_schema.py); missing values collapse.
"""
import datetime
import io
import os
import re
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor, white
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from charts import build_all_charts, draw_panel

PAGE_W, PAGE_H = A4
M = 40  # page margin

# ------------------------------------------------------------------ fonts
_FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
_FONTS_OK = True
try:
    for _name, _file in (("Plex", "IBMPlexSans-Regular.ttf"),
                         ("Plex-Semi", "IBMPlexSans-SemiBold.ttf"),
                         ("Plex-Bold", "IBMPlexSans-Bold.ttf"),
                         ("Mono", "IBMPlexMono-Regular.ttf"),
                         ("Mono-Med", "IBMPlexMono-Medium.ttf")):
        pdfmetrics.registerFont(TTFont(_name, os.path.join(_FONT_DIR, _file)))
except Exception:
    _FONTS_OK = False

FONT      = "Plex" if _FONTS_OK else "Helvetica"
FONT_SEMI = "Plex-Semi" if _FONTS_OK else "Helvetica-Bold"
FONT_BOLD = "Plex-Bold" if _FONTS_OK else "Helvetica-Bold"
MONO      = "Mono" if _FONTS_OK else "Helvetica"
MONO_MED  = "Mono-Med" if _FONTS_OK else "Helvetica-Bold"

# ------------------------------------------------------------------ palette
INK    = HexColor("#0d1b2a")   # near-black navy — text, masthead, footer
SLATE  = HexColor("#33414f")   # body text
MUTED  = HexColor("#6b7885")   # labels, captions
ACCENT = HexColor("#0c6b73")   # petrol teal — section accents, rules
ACC_2  = HexColor("#0f9d8f")   # lighter teal — chart/detail
GOLD   = HexColor("#b5892f")   # rating / highlight accent
POS    = HexColor("#12855a")   # positive
NEG    = HexColor("#bf3b2b")   # negative
HAIR   = HexColor("#d9e1e7")   # hairline rules
ZEBRA  = HexColor("#f5f8f9")   # subtle row tint
PANEL  = HexColor("#eef3f5")   # light panel background
WHITE  = white

BRAND_1 = "INSIGHT"
BRAND_2 = "EQUITY RESEARCH"
BRAND = "INSIGHT EQUITY RESEARCH"

P_BODY      = ParagraphStyle("body", fontName=FONT, fontSize=7.7, leading=10.6, textColor=SLATE)
P_BODY_DARK = ParagraphStyle("bodyd", fontName=FONT, fontSize=7.9, leading=10.8, textColor=INK)
P_BULLET    = ParagraphStyle("bul", parent=P_BODY_DARK, leftIndent=9, bulletIndent=0, spaceAfter=3)

MISSING_STRINGS = {"", "null", "none", "na", "n/a", "nan", "-"}
_RUPEE_RE = re.compile("₹\\s*")
_NUMERIC_RE = re.compile(r"^\(?[-+]?(Rs\.?\s*)?[\d,]+(\.\d+)?\)?%?$|^—$|^[-+]?\d")


def _pdf_safe(s: str) -> str:
    # Built-in / subset fonts may lack ₹ (U+20B9); render it as "Rs.".
    return _RUPEE_RE.sub("Rs. ", s)


def v(x, dash="—"):
    if x is None or x == [] or (isinstance(x, str) and x.strip().lower() in MISSING_STRINGS):
        return dash
    return _pdf_safe(str(x))


def esc(x) -> str:
    """XML-escape dynamic text for a ReportLab Paragraph (which parses mini-XML).
    Intended markup (<b>, &nbsp;) is added by callers around the escaped value."""
    return _xml_escape(_pdf_safe("" if x is None else str(x)))


def _is_numeric_cell(s: str) -> bool:
    return bool(_NUMERIC_RE.match(s.strip())) and s.strip() != ""


def _has_values(rows, key="values"):
    return any(v(cell) != "—" for r in (rows or []) for cell in (r.get(key) or []))


def _num(x):
    try:
        return f"{float(x):,.0f}" if float(x) == int(float(x)) else f"{float(x):,.2f}"
    except (TypeError, ValueError):
        return v(x)


def rating_color(rating):
    r = str(rating or "").upper()
    if r in ("BUY", "ACCUMULATE"):
        return POS
    if r == "HOLD":
        return GOLD
    if r in ("REDUCE", "SELL"):
        return NEG
    return MUTED


# ---------------------------------------------------------------- primitives

def _text(c, x, y, s, font=FONT, size=8, color=INK, tracking=0.0, right=False, center=False):
    c.setFillColor(color)
    c.setFont(font, size)
    # Letter-spacing via a text object (Canvas has no setCharSpace). Wrap in
    # save/restore so the Tc char-spacing does NOT leak into later text/tables.
    if tracking and not (right or center):
        c.saveState()
        to = c.beginText(x, y)
        to.setFont(font, size)
        to.setCharSpace(tracking)
        to.textOut(s)
        c.drawText(to)
        c.restoreState()
        return
    if right:
        c.drawRightString(x, y, s)
    elif center:
        c.drawCentredString(x, y, s)
    else:
        c.drawString(x, y, s)


def draw_para(c, text, x, y_top, width, style=P_BODY_DARK):
    p = Paragraph(text, style)
    w, h = p.wrap(width, 10_000)
    p.drawOn(c, x, y_top - h)
    return h


def section_title(c, text, x, y, width, color=ACCENT):
    """Accent tick + letterspaced label + hairline underline."""
    c.setFillColor(color)
    c.rect(x, y - 9.5, 2.6, 9.5, fill=1, stroke=0)
    _text(c, x + 8, y - 8, text.upper(), FONT_SEMI, 8.4, INK, tracking=0.6)
    c.setStrokeColor(HAIR)
    c.setLineWidth(0.8)
    c.line(x, y - 14, x + width, y - 14)
    return 19


def draw_table(c, x, y_top, data, col_widths, header_bg=INK, font_size=6.8,
               align_right_from=1, max_rows=None):
    """Clean data table: ink header, subtle zebra, monospace numeric cells."""
    if max_rows:
        data = data[:max_rows]
    rows = []
    for r, row in enumerate(data):
        cells = []
        for ci, cell in enumerate(row):
            s = esc(cell)
            numeric = ci >= align_right_from and _is_numeric_cell(str(cell))
            if r == 0:
                fn, col, align = FONT_SEMI, WHITE, (2 if ci >= align_right_from else 0)
            else:
                fn = MONO if numeric else FONT
                col = INK
                align = 2 if numeric else 0
            cells.append(Paragraph(s, ParagraphStyle(
                f"c{r}{ci}", fontName=fn, fontSize=font_size, leading=font_size + 2.4,
                textColor=col, alignment=align)))
        rows.append(cells)
    t = Table(rows, colWidths=col_widths)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, ZEBRA]),
        ("LINEBELOW", (0, 0), (-1, 0), 0, header_bg),
        ("LINEBELOW", (0, -1), (-1, -1), 0.6, HAIR),
        ("TOPPADDING", (0, 0), (-1, -1), 2.6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]))
    w, h = t.wrapOn(c, sum(col_widths), 10_000)
    t.drawOn(c, x, y_top - h)
    return h


def generic_table_data(block, max_rows=None, first_col="", currency=None):
    if not block or not block.get("rows"):
        return None
    cols = block.get("columns") or []
    header = [first_col or (f"({currency})" if currency else "")] + [v(cc) for cc in cols]
    out = [header]
    for r in (block["rows"][:max_rows] if max_rows else block["rows"]):
        vals = r.get("values") or []
        vals = (vals + [None] * len(cols))[: len(cols)]
        out.append([v(r.get("label"))] + [v(x) for x in vals])

    # prune columns, then rows, that carry no data at all — an all-dash table
    # (or a dash-only FY column) wastes space without saying anything
    keep_cols = [0] + [j for j in range(1, len(header))
                       if any(row[j] != "—" for row in out[1:])]
    if len(keep_cols) == 1:
        return None
    out = [[row[j] for j in keep_cols] for row in out]
    out = [out[0]] + [row for row in out[1:] if any(x != "—" for x in row[1:])]
    return out if len(out) > 1 else None


def _wordmark(c, x, y):
    _text(c, x, y, BRAND_1, FONT_BOLD, 8.6, WHITE, tracking=1.2)
    w = c.stringWidth(BRAND_1, FONT_BOLD, 8.6) + 1.2 * len(BRAND_1)
    _text(c, x + w + 7, y, BRAND_2, FONT, 8.6, HexColor("#9fb4c2"), tracking=1.2)


def masthead(c, d, right_text=None):
    co = d.get("company") or {}
    c.setFillColor(INK)
    c.rect(0, PAGE_H - 24, PAGE_W, 24, fill=1, stroke=0)
    c.setFillColor(ACCENT)
    c.rect(0, PAGE_H - 24, PAGE_W, 1.6, fill=1, stroke=0)
    _wordmark(c, M, PAGE_H - 16)
    _text(c, PAGE_W - M, PAGE_H - 16,
          v(right_text if right_text is not None else co.get("name")),
          MONO, 7.6, HexColor("#c4d2dc"), tracking=0.4, right=True)
    return PAGE_H - 42


def two_col_bullets(c, x, y_top, width, left_title, left_items, right_title, right_items):
    gap = 18
    col_w = (width - gap) / 2
    cols = [(x, left_title, left_items, POS), (x + col_w + gap, right_title, right_items, NEG)]
    used = 0
    for cx, title, items, color in cols:
        cy = y_top
        cy -= section_title(c, title, cx, cy, col_w, color)
        for it in (items or [])[:6]:
            cy -= draw_para(c, f"<font color='#{color.hexval()[2:]}'>•</font>&nbsp;&nbsp;{esc(it)}",
                            cx, cy, col_w, P_BULLET) + 2
        used = max(used, y_top - cy)
    return used


def peer_table_data(block, max_rows=8):
    if not block or not block.get("rows"):
        return None
    cols = block.get("columns") or []
    if not cols:
        width = max((len(r.get("values") or []) for r in block["rows"]), default=0)
        if width == 0:
            return None
        cols = [""] * width
    out = [[v(cc) for cc in cols]]
    for r in block["rows"][:max_rows]:
        vals = (r.get("values") or [])
        vals = (vals + [None] * len(cols))[: len(cols)]
        out.append([v(x) for x in vals])
    return out


def footer(c, page_num):
    c.setStrokeColor(HAIR)
    c.setLineWidth(0.8)
    c.line(M, 26, PAGE_W - M, 26)
    _text(c, M, 17, BRAND, FONT_SEMI, 6.6, MUTED, tracking=0.6)
    _text(c, PAGE_W / 2, 17, "Generated report · demonstration only · not investment advice",
          FONT, 6.6, MUTED, center=True)
    _text(c, PAGE_W - M, 17, f"{page_num:02d}", MONO, 6.6, MUTED, right=True)


# ------------------------------------------------------------------- page 1

def draw_page1(c, d):
    co = d.get("company") or {}
    today = datetime.date.today().strftime("%d %b %Y")
    masthead(c, d, right_text=v(co.get("report_period"), "Result Update"))

    y = PAGE_H - 60
    _text(c, M, y, "RETAIL EQUITY RESEARCH", FONT_SEMI, 8, ACCENT, tracking=1.4)
    y -= 22
    _text(c, M, y, v(co.get("name"), "Company"), FONT_BOLD, 22, INK)

    # rating pill (top right)
    rating = v(co.get("rating"), "NOT RATED").upper()
    rc = rating_color(co.get("rating"))
    c.setFont(FONT_SEMI, 11)
    pill_w = c.stringWidth(rating, FONT_SEMI, 11) + 26
    c.setFillColor(rc)
    c.roundRect(PAGE_W - M - pill_w, y - 3, pill_w, 21, 3, fill=1, stroke=0)
    _text(c, PAGE_W - M - pill_w / 2, y + 3, rating, FONT_SEMI, 11, WHITE, center=True)

    y -= 15
    _text(c, M, y, f"Sector · {v(co.get('sector'))}", FONT, 8.4, MUTED)
    _text(c, PAGE_W - M, y, today, MONO, 7.8, MUTED, right=True)
    y -= 12

    # price / target header strip
    y = _price_strip(c, co, y)
    y -= 14

    # two columns
    left_w, gap = 176, 16
    right_x = M + left_w + gap
    right_w = PAGE_W - M - right_x
    ly = ry = y

    # LEFT rail
    ly = _company_data_rail(c, d, M, ly, left_w)
    ly = _optional_left_blocks(c, d, M, ly, left_w)

    # RIGHT editorial
    ry -= draw_para(c, esc(v(co.get("headline"), "Result Update")), right_x, ry, right_w,
                    ParagraphStyle("h", fontName=FONT_BOLD, fontSize=14, leading=16.5, textColor=INK)) + 6
    if co.get("description"):
        ry -= draw_para(c, esc(co["description"]), right_x, ry, right_w, P_BODY) + 8
    for b in (d.get("summary_bullets") or [])[:6]:
        ry -= draw_para(c, f"<font color='#{ACCENT.hexval()[2:]}'>•</font>&nbsp;&nbsp;{esc(b)}",
                        right_x, ry, right_w, P_BULLET) + 1
    ry -= 8

    if d.get("outlook_valuation"):
        ry -= section_title(c, "Outlook & Valuation", right_x, ry, right_w)
        ry -= draw_para(c, esc(d["outlook_valuation"]), right_x, ry, right_w) + 5
        if co.get("rating_rationale"):
            ry -= draw_para(c, f"<b>{esc(co['rating_rationale'])}</b>", right_x, ry, right_w, P_BODY_DARK) + 4
    ry -= 6

    q = d.get("quarterly_financials") or {}
    qdata = generic_table_data(q, max_rows=11, currency=co.get("currency_unit"))
    if qdata:
        ry -= section_title(c, v(q.get("title"), "Quarterly Financials"), right_x, ry, right_w)
        ncols = len(qdata[0]) - 1
        cw = [right_w * 0.28] + [right_w * 0.72 / max(1, ncols)] * ncols
        ry -= draw_table(c, right_x, ry, qdata, cw) + 6

    footer(c, 1)


def _price_strip(c, co, y):
    """Target / CMP / Return tiles + ticker metadata, in a light panel."""
    h = 30
    c.setFillColor(PANEL)
    c.rect(M, y - h, PAGE_W - 2 * M, h, fill=1, stroke=0)
    # three value tiles on the right
    tiles = [("TARGET", f"Rs. {_num(co.get('target_price'))}" if co.get("target_price") else "—", INK),
             ("CMP", f"Rs. {_num(co.get('cmp'))}" if co.get("cmp") else "—", INK),
             ("RETURN", f"{v(co.get('return_pct'))}%" if co.get("return_pct") is not None else "—",
              POS if (isinstance(co.get("return_pct"), (int, float)) and co["return_pct"] >= 0) else
              (NEG if isinstance(co.get("return_pct"), (int, float)) else INK))]
    tw = 78
    tx0 = PAGE_W - M - tw * 3
    for i, (lbl, val, col) in enumerate(tiles):
        tx = tx0 + i * tw
        if i:
            c.setStrokeColor(HAIR); c.setLineWidth(0.8); c.line(tx, y - h + 6, tx, y - 6)
        _text(c, tx + 10, y - 12, lbl, FONT_SEMI, 6.4, MUTED, tracking=0.8)
        _text(c, tx + 10, y - 23, val, MONO_MED, 9.5, col)
    # left metadata
    meta = [("Type", v(co.get("stock_type"))), ("NSE", v(co.get("nse_code"))),
            ("BSE", v(co.get("bse_code"))), ("Bloomberg", v(co.get("bloomberg_code")))]
    mx = M + 12
    _text(c, mx, y - 12, "LISTING", FONT_SEMI, 6.4, MUTED, tracking=0.8)
    parts = "   ".join(f"{k} {val}" for k, val in meta if val != "—") or "—"
    _text(c, mx, y - 23, parts, MONO, 7.4, SLATE)
    return y - h


def _company_data_rail(c, d, x, y, w):
    y -= section_title(c, "Company Data", x, y, w, INK)
    cd = d.get("company_data") or {}
    fields = [("Market Cap", cd.get("market_cap")), ("52-Wk High–Low", cd.get("week52_high_low")),
              ("Enterprise Value", cd.get("enterprise_value")), ("Shares O/S", cd.get("outstanding_shares")),
              ("Free Float", cd.get("free_float_pct")), ("Dividend Yield", cd.get("dividend_yield_pct")),
              ("Avg Volume", cd.get("avg_volume")), ("Beta", cd.get("beta")),
              ("Face Value", cd.get("face_value"))]
    # only show rows that have data (no wall of "—")
    fields = [(k, v(val)) for k, val in fields if v(val) != "—"]
    if not fields:
        return y
    for i, (k, val) in enumerate(fields):
        ry = y - i * 13.5
        if i % 2:
            c.setFillColor(ZEBRA); c.rect(x, ry - 4, w, 13.5, fill=1, stroke=0)
        _text(c, x + 2, ry, k, FONT, 7.4, MUTED)
        _text(c, x + w - 2, ry, val, MONO, 7.6, INK, right=True)
    y -= len(fields) * 13.5 + 6
    if (d.get("company") or {}).get("market_data_source"):
        _text(c, x + 2, y, f"Live data · {d['company']['market_data_source']}", FONT, 5.8, MUTED)
        y -= 10
    return y - 6


def _optional_left_blocks(c, d, x, y, w):
    sh = d.get("shareholding") or {}
    if sh.get("rows") and _has_values(sh["rows"]):
        y -= section_title(c, "Shareholding (%)", x, y, w, INK)
        periods = (sh.get("period_labels") or [])[:3]
        data = [["", *[v(p) for p in periods]]]
        for r in sh["rows"][:6]:
            vals = (r.get("values") or [])[: len(periods)]
            vals += [None] * (len(periods) - len(vals))
            data.append([v(r.get("category")), *[v(x2) for x2 in vals]])
        cw = [70] + [(w - 70) / max(1, len(periods))] * len(periods)
        y -= draw_table(c, x, y, data, cw) + 12

    ann = generic_table_data(d.get("annual_summary"), max_rows=14, first_col="Y.E March")
    if ann:
        y -= section_title(c, "Financial Summary", x, y, w, INK)
        ncols = len(ann[0]) - 1
        cw = [58] + [(w - 58) / max(1, ncols)] * ncols
        y -= draw_table(c, x, y, ann, cw, font_size=6.2) + 8
    return y


# ------------------------------------------------------------------- page 2

def draw_page2(c, d, chart_pngs):
    co = d.get("company") or {}
    masthead(c, d)
    y = PAGE_H - 60
    body_w = PAGE_W - 2 * M

    y -= section_title(c, "Key Highlights", M, y, body_w)
    for b in (d.get("key_highlights") or ["No highlights extracted."])[:7]:
        y -= draw_para(c, f"<font color='#{ACCENT.hexval()[2:]}'>•</font>&nbsp;&nbsp;{esc(b)}",
                       M, y, body_w, P_BULLET) + 2
    y -= 12

    if chart_pngs:
        y -= section_title(c, "Performance Charts", M, y, body_w)
        order = [k for k in ("revenue", "ebitda", "pat", "comparison", "balance", "segment") if k in chart_pngs]
        cw = (body_w - 18) / 2
        ch = cw * 0.62
        x_positions = [M, M + cw + 18]
        row_y = y
        for i, key in enumerate(order[:4]):
            col = i % 2
            if col == 0 and i > 0:
                row_y -= ch + 16
            # panel card
            c.setStrokeColor(HAIR); c.setLineWidth(0.8)
            c.rect(x_positions[col] - 4, row_y - ch - 4, cw + 8, ch + 8, fill=0, stroke=1)
            draw_panel(c, chart_pngs[key], x_positions[col], row_y - ch, cw, ch)
        y = row_y - ch - 22

    est = d.get("estimate_changes") or {}
    if est.get("available") and est.get("rows"):
        y -= section_title(c, "Change in Estimates", M, y, body_w)
        data = generic_table_data(est, max_rows=8, first_col="Metric")
        ncols = len(data[0]) - 1
        cwid = [120] + [(body_w - 120) / max(1, ncols)] * ncols
        y -= draw_table(c, M, y, data, cwid) + 6

    footer(c, 2)


# ------------------------------------------------------------------- page 3

def draw_page3(c, d):
    co = d.get("company") or {}
    masthead(c, d)
    y = PAGE_H - 60
    body_w = PAGE_W - 2 * M
    unit = co.get("currency_unit")
    y -= section_title(c, f"Financial Statements ({unit})" if unit else "Financial Statements", M, y, body_w)

    fs = d.get("financial_statements") or {}
    col_w = (body_w - 18) / 2
    xs = [M, M + col_w + 18]
    heights = [y, y]
    for i, key in enumerate(("profit_loss", "balance_sheet", "cashflow", "ratios")):
        block = fs.get(key) or {}
        data = generic_table_data(block, max_rows=14)
        col = i % 2
        cy = heights[col]
        _text(c, xs[col], cy - 8, v(block.get("title"), key.replace("_", " ").title()),
              FONT_SEMI, 8.4, ACCENT, tracking=0.4)
        cy -= 15
        if data:
            ncols = len(data[0]) - 1
            cwid = [col_w * 0.40] + [col_w * 0.60 / max(1, ncols)] * ncols
            cy -= draw_table(c, xs[col], cy, data, cwid, font_size=6.0)
        else:
            cy -= draw_para(c, "Not available in source document.", xs[col], cy, col_w, P_BODY)
        heights[col] = cy - 16
    y = min(heights) - 4

    val = d.get("validation") or {}
    if val.get("total"):
        y -= section_title(c, "Data Verification", M, y, body_w)
        cnt = val.get("counts") or {}
        summary = (f"{val['total']} arithmetic checks run against the extracted figures — "
                   f"{cnt.get('ok', 0)} consistent, {cnt.get('filled', 0)} filled from raw data, "
                   f"{cnt.get('corrected', 0)} corrected, {cnt.get('mismatch', 0)} flagged, "
                   f"{cnt.get('skipped', 0)} skipped. Growth rates, margins and implied returns are "
                   f"recomputed in code from the underlying values; the model's arithmetic is not trusted.")
        y -= draw_para(c, summary, M, y, body_w, P_BODY) + 6
        flagged = [it for it in (val.get("flagged") or []) if it["status"] != "filled"][:6]
        if flagged:
            rows = [["Check", "Reported", "Recomputed", "Status"]]
            for it in flagged:
                rows.append([it["check"], it["reported"], it["computed"], it["status"].upper()])
            y -= draw_table(c, M, y, rows, [body_w * 0.46, body_w * 0.18, body_w * 0.18, body_w * 0.18]) + 8
        else:
            y -= 4

    y -= section_title(c, "Investment Rating Criteria", M, y, body_w)
    data = [["Rating", "Large Caps", "Mid Caps", "Small Caps"],
            ["Buy", "Upside above 10%", "Upside above 15%", "Upside above 20%"],
            ["Accumulate", "—", "Upside 10%–15%", "Upside 10%–20%"],
            ["Hold", "Upside 0%–10%", "Upside 0%–10%", "Upside 0%–10%"],
            ["Reduce/Sell", "Downside > 0%", "Downside > 0%", "Downside > 0%"]]
    y -= draw_table(c, M, y, data, [72] + [(body_w - 72) / 3] * 3, font_size=6.4, align_right_from=99) + 12

    disclaimer = ("DISCLAIMER — This report was generated automatically from a user-supplied document using a "
                  "large language model. Figures are extracted, not audited, and may contain errors or omissions. "
                  "It is provided for demonstration purposes only and is not investment research, investment "
                  "advice, or a recommendation to buy or sell any security. Investments in securities markets are "
                  "subject to market risks. Please verify all figures against original company filings.")
    draw_para(c, disclaimer, M, y, body_w, ParagraphStyle("disc", parent=P_BODY, fontSize=6.3, leading=8.6, textColor=MUTED))
    footer(c, 3)


# ------------------------------------------------------------------- page 4

def page4_has_content(d):
    if (d.get("investment_positives") or []) or (d.get("investment_risks") or []):
        return True
    vm = d.get("valuation_multiples") or {}
    if vm.get("rows") and _has_values(vm["rows"]):
        return True
    pc = d.get("peer_comparison") or {}
    if pc.get("rows") and any(v(x) != "—" for r in pc["rows"] for x in (r.get("values") or [])):
        return True
    return False


def draw_page4(c, d):
    masthead(c, d)
    y = PAGE_H - 60
    body_w = PAGE_W - 2 * M

    pos = d.get("investment_positives") or []
    risk = d.get("investment_risks") or []
    if pos or risk:
        y -= section_title(c, "Investment Rationale", M, y, body_w)
        y -= two_col_bullets(c, M, y, body_w, "Key Positives", pos, "Key Risks", risk) + 12

    vm = d.get("valuation_multiples") or {}
    vdata = generic_table_data(vm, max_rows=10, first_col="Multiple")
    if vdata and _has_values(vm.get("rows")):
        y -= section_title(c, "Valuation Multiples", M, y, body_w)
        ncols = len(vdata[0]) - 1
        cw = [130] + [(body_w - 130) / max(1, ncols)] * ncols
        y -= draw_table(c, M, y, vdata, cw) + 16

    pc = d.get("peer_comparison") or {}
    pdata = peer_table_data(pc, max_rows=8)
    if pdata and any(v(x) != "—" for r in pc["rows"] for x in (r.get("values") or [])):
        y -= section_title(c, "Peer Comparison", M, y, body_w)
        ncols = len(pdata[0])
        cw = [body_w * 0.28] + [body_w * 0.72 / max(1, ncols - 1)] * (ncols - 1)
        y -= draw_table(c, M, y, pdata, cw, align_right_from=1) + 10

    footer(c, 4)


# -------------------------------------------------------------------- entry

def build_pdf(data: dict) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"{(data.get('company') or {}).get('name', 'Company')} — Research Report")
    chart_pngs = build_all_charts(data.get("charts"), data.get("quarterly_financials"),
                                  (data.get("financial_statements") or {}).get("balance_sheet"))
    draw_page1(c, data)
    c.showPage()
    draw_page2(c, data, chart_pngs)
    c.showPage()
    draw_page3(c, data)
    c.showPage()
    if page4_has_content(data):
        draw_page4(c, data)
        c.showPage()
    c.save()
    return buf.getvalue()
