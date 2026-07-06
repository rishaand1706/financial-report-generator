"""
pdf_template.py — Geojit-style research report layout, rendered with ReportLab.

Structure mirrors the sample (Eternal-Geojit) in section order:
  Page 1: masthead + rating box | key-changes strip | left data column
          (Company Data, Shareholding, Price Performance, annual summary)
          | right column (headline, description, bullets, Outlook & Valuation,
          Quarterly Financials table)
  Page 2: Key highlights, charts grid, Change in Estimates
  Page 3: Financial statements (P&L / Balance Sheet / Cashflow / Ratios),
          rating criteria + disclaimer

All fields come from the dict produced by extractor.py (see report_schema.py).
Missing values render as "—".
"""
import datetime
import io
import re
from xml.sax.saxutils import escape as _xml_escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor, white
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from charts import build_all_charts, draw_panel

PAGE_W, PAGE_H = A4
M = 36  # page margin

TEAL = HexColor("#0e7c86")
NAVY = HexColor("#1b3a5c")
LIGHT = HexColor("#eef5f5")
MID = HexColor("#d7e5e6")
GREY = HexColor("#5a6068")
ORANGE = HexColor("#e07b39")
GREEN = HexColor("#1e7d32")
RED = HexColor("#b3261e")

BRAND = "INSIGHT EQUITY RESEARCH"

P_BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=7.6, leading=10, textColor=GREY)
P_BODY_DARK = ParagraphStyle("bodyd", fontName="Helvetica", fontSize=7.8, leading=10.4, textColor=HexColor("#222222"))
P_BULLET = ParagraphStyle("bul", parent=P_BODY_DARK, leftIndent=8, bulletIndent=0, spaceAfter=3)
P_HEAD = ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=10.5, leading=13, textColor=TEAL)


MISSING_STRINGS = {"", "null", "none", "na", "n/a", "nan", "-"}


# ReportLab's built-in Helvetica/Times fonts have no rupee glyph (U+20B9), so a
# raw "₹" renders as a tofu box (■). Render it as "Rs." — matches house style.
_RUPEE_RE = re.compile("₹\\s*")


def _pdf_safe(s: str) -> str:
    return _RUPEE_RE.sub("Rs. ", s)


def v(x, dash="—"):
    if x is None or x == [] or (isinstance(x, str) and x.strip().lower() in MISSING_STRINGS):
        return dash
    return _pdf_safe(str(x))


def esc(x) -> str:
    """XML-escape dynamic text before it is placed in a ReportLab Paragraph.

    ReportLab parses Paragraph strings as mini-XML, so raw '&', '<' or '>' in
    extracted values (e.g. 'R&D', 'AT&T', 'P/E < 15x') would raise a parser
    error and crash PDF generation. Intended markup (``<b>``, ``&nbsp;``) is
    added by the caller *around* the escaped value, so it is preserved.
    """
    return _xml_escape(_pdf_safe("" if x is None else str(x)))


def _has_values(rows, key="values"):
    """True if any cell in a list of {label, values} rows carries real data."""
    return any(v(cell) != "—" for r in (rows or []) for cell in (r.get(key) or []))


def _num(x):
    try:
        return f"{float(x):,.0f}" if float(x) == int(float(x)) else f"{float(x):,.2f}"
    except (TypeError, ValueError):
        return v(x)


def rating_color(rating):
    r = str(rating or "").upper()
    if r in ("BUY", "ACCUMULATE"):
        return GREEN
    if r == "HOLD":
        return ORANGE
    if r in ("REDUCE", "SELL"):
        return RED
    return GREY


# ---------------------------------------------------------------- primitives

def draw_para(c, text, x, y_top, width, style=P_BODY_DARK):
    """Draw a wrapped paragraph; returns height used."""
    p = Paragraph(text, style)
    w, h = p.wrap(width, 10_000)
    p.drawOn(c, x, y_top - h)
    return h


def section_title(c, text, x, y, width, color=TEAL):
    c.setFillColor(color)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(x, y - 9, text)
    c.setStrokeColor(color)
    c.setLineWidth(1.2)
    c.line(x, y - 13, x + width, y - 13)
    return 18


def draw_table(c, x, y_top, data, col_widths, header_bg=NAVY, font_size=6.8,
               align_right_from=1, title_row=None, max_rows=None):
    """Compact striped data table. Returns height used."""
    if max_rows:
        data = data[:max_rows]
    rows = [[Paragraph(esc(cell), ParagraphStyle(
                "cell", fontName="Helvetica-Bold" if r == 0 else "Helvetica",
                fontSize=font_size, leading=font_size + 2,
                textColor=white if r == 0 else HexColor("#222222"),
                alignment=2 if (ci >= align_right_from and r > 0) or (r == 0 and ci >= align_right_from) else 0))
             for ci, cell in enumerate(row)] for r, row in enumerate(data)]
    t = Table(rows, colWidths=col_widths)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), header_bg),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [white, LIGHT]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, MID),
        ("TOPPADDING", (0, 0), (-1, -1), 1.6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
    ]
    t.setStyle(TableStyle(style))
    w, h = t.wrapOn(c, sum(col_widths), 10_000)
    t.drawOn(c, x, y_top - h)
    return h


def generic_table_data(block, max_rows=None, first_col="", currency=None):
    """Convert a {columns, rows:[{label, values}]} block into table rows."""
    if not block or not block.get("rows"):
        return None
    cols = block.get("columns") or []
    header = [first_col or (f"({currency})" if currency else "")] + [v(cc) for cc in cols]
    out = [header]
    for r in (block["rows"][:max_rows] if max_rows else block["rows"]):
        vals = r.get("values") or []
        vals = (vals + [None] * len(cols))[: len(cols)]
        out.append([v(r.get("label"))] + [v(x) for x in vals])
    return out


def masthead(c, d, right_text=None):
    """Draw the standard navy masthead band; returns the y just below it."""
    co = d.get("company") or {}
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(M, PAGE_H - 18, BRAND)
    c.drawRightString(PAGE_W - M, PAGE_H - 18, v(right_text if right_text is not None else co.get("name")))
    return PAGE_H - 44


def two_col_bullets(c, x, y_top, width, left_title, left_items, right_title, right_items):
    """Render two side-by-side bullet lists (e.g. positives vs risks). Returns
    the height used (the taller of the two columns)."""
    gap = 16
    col_w = (width - gap) / 2
    cols = [(x, left_title, left_items, GREEN), (x + col_w + gap, right_title, right_items, RED)]
    used = 0
    for cx, title, items, color in cols:
        cy = y_top
        cy -= section_title(c, title, cx, cy, col_w, color)
        for it in (items or [])[:6]:
            cy -= draw_para(c, f"•&nbsp;&nbsp;{esc(it)}", cx, cy, col_w, P_BULLET) + 2
        used = max(used, y_top - cy)
    return used


def peer_table_data(block, max_rows=8):
    """Build header+rows for the peer-comparison block ({columns, rows:[{values}]})."""
    if not block or not block.get("rows"):
        return None
    cols = block.get("columns") or []
    if not cols:  # infer width from the widest row so cells aren't dropped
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
    c.setFillColor(NAVY)
    c.rect(0, 0, PAGE_W, 22, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica", 7)
    c.drawString(M, 8, BRAND.title())
    c.drawRightString(PAGE_W - M, 8, f"Page {page_num}")
    c.drawCentredString(PAGE_W / 2, 8, "Generated report — for demonstration only, not investment advice")


# ------------------------------------------------------------------- page 1

def draw_page1(c, d):
    co = d.get("company") or {}
    today = datetime.date.today().strftime("%d %B, %Y")

    # masthead band
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(M, PAGE_H - 18, BRAND)
    c.drawRightString(PAGE_W - M, PAGE_H - 18, v(co.get("report_period"), "Result Update"))

    y = PAGE_H - 44
    c.setFillColor(TEAL)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(M, y, "Retail Equity Research")
    y -= 24
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(M, y, v(co.get("name"), "Company"))

    # rating box (top right)
    rb_w, rb_h = 120, 34
    c.setFillColor(HexColor("#f2f2f2"))
    c.setStrokeColor(MID)
    c.roundRect(PAGE_W - M - rb_w, y - 6, rb_w, rb_h, 3, fill=1, stroke=1)
    c.setFillColor(rating_color(co.get("rating")))
    c.setFont("Helvetica-Bold", 16)
    c.drawCentredString(PAGE_W - M - rb_w / 2, y + 6, v(co.get("rating"), "NOT RATED").upper())

    y -= 16
    c.setFillColor(GREY)
    c.setFont("Helvetica", 8.5)
    c.drawString(M, y, f"Sector:  {v(co.get('sector'))}")
    c.drawRightString(PAGE_W - M - rb_w - 10, y, today)
    y -= 8
    c.setStrokeColor(NAVY)
    c.setLineWidth(1)
    c.line(M, y, PAGE_W - M, y)

    # key-changes strip
    y -= 4
    strip = [
        ["Stock Type", "Bloomberg", "NSE Code", "BSE Code", "Time Frame",
         "Target", f"Rs. {_num(co.get('target_price'))}" if co.get("target_price") else "—"],
        [v(co.get("stock_type")), v(co.get("bloomberg_code")), v(co.get("nse_code")),
         v(co.get("bse_code")), v(co.get("time_frame")),
         "CMP", f"Rs. {_num(co.get('cmp'))}" if co.get("cmp") else "—"],
        ["", "", "", "", "",
         "Return", f"{v(co.get('return_pct'))}%" if co.get("return_pct") is not None else "—"],
    ]
    t = Table(strip, colWidths=[78, 78, 70, 70, 78, 60, 89])
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (4, 0), "Helvetica-Bold", 7),
        ("FONT", (0, 1), (4, 2), "Helvetica", 7.5),
        ("FONT", (5, 0), (5, -1), "Helvetica-Bold", 8),
        ("FONT", (6, 0), (6, -1), "Helvetica-Bold", 8),
        ("TEXTCOLOR", (0, 0), (4, 0), GREY),
        ("TEXTCOLOR", (5, 0), (6, -1), NAVY),
        ("BACKGROUND", (5, 0), (6, -1), LIGHT),
        ("ALIGN", (6, 0), (6, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("LINEBELOW", (0, -1), (-1, -1), 0.8, NAVY),
    ]))
    w, h = t.wrapOn(c, PAGE_W - 2 * M, 200)
    t.drawOn(c, M, y - h)
    y -= h + 10

    # ---------------- two columns
    left_w, gap = 168, 14
    right_x = M + left_w + gap
    right_w = PAGE_W - M - right_x
    ly = ry = y

    # LEFT: Company Data
    ly -= section_title(c, "Company Data", M, ly, left_w, NAVY)
    cd = d.get("company_data") or {}
    rows = [["Market Cap", v(cd.get("market_cap"))],
            ["52 Week High–Low", v(cd.get("week52_high_low"))],
            ["Enterprise Value", v(cd.get("enterprise_value"))],
            ["Outstanding Shares", v(cd.get("outstanding_shares"))],
            ["Free Float (%)", v(cd.get("free_float_pct"))],
            ["Dividend Yield (%)", v(cd.get("dividend_yield_pct"))],
            ["Avg. Volume", v(cd.get("avg_volume"))],
            ["Beta", v(cd.get("beta"))],
            ["Face Value (Rs.)", v(cd.get("face_value"))]]
    ly -= draw_table(c, M, ly, [["Item", "Value"]] + rows, [96, 72]) + 10

    # LEFT: Shareholding
    sh = d.get("shareholding") or {}
    if sh.get("rows") and _has_values(sh["rows"]):
        ly -= section_title(c, "Shareholding (%)", M, ly, left_w, NAVY)
        periods = (sh.get("period_labels") or [])[:3]
        data = [["", *[v(p) for p in periods]]]
        for r in sh["rows"][:6]:
            vals = (r.get("values") or [])[: len(periods)]
            vals += [None] * (len(periods) - len(vals))
            data.append([v(r.get("category")), *[v(x) for x in vals]])
        cw = [64] + [(left_w - 64) / max(1, len(periods))] * len(periods)
        ly -= draw_table(c, M, ly, data, cw) + 10

    # LEFT: Price performance
    pp = d.get("price_performance") or {}
    if any(v(x) != "—" for k in ("absolute", "benchmark", "relative") for x in (pp.get(k) or [])):
        ly -= section_title(c, "Price Performance", M, ly, left_w, NAVY)
        periods = (pp.get("periods") or ["3 Month", "6 Month", "1 Year"])[:3]
        def row(lbl, key):
            vals = (pp.get(key) or [])[:3]
            vals += [None] * (3 - len(vals))
            return [lbl, *[v(x) for x in vals]]
        data = [["", *periods], row("Absolute", "absolute"),
                row("Benchmark", "benchmark"), row("Relative", "relative")]
        ly -= draw_table(c, M, ly, data, [52, 39, 39, 38]) + 10

    # LEFT: annual summary (Y.E March)
    ann = generic_table_data(d.get("annual_summary"), max_rows=14, first_col="Y.E March")
    if ann:
        ly -= section_title(c, "Financial Summary", M, ly, left_w, NAVY)
        ncols = len(ann[0]) - 1
        cw = [58] + [(left_w - 58) / max(1, ncols)] * ncols
        ly -= draw_table(c, M, ly, ann, cw, font_size=6.2) + 8

    # RIGHT: headline + description + bullets
    ry -= draw_para(c, esc(v(co.get("headline"), "Result Update")),
                    right_x, ry, right_w,
                    ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=12.5, leading=15, textColor=TEAL)) + 4
    if co.get("description"):
        ry -= draw_para(c, f"<b>{esc(co['description'])}</b>", right_x, ry, right_w, P_BODY_DARK) + 5
    for b in (d.get("summary_bullets") or [])[:6]:
        ry -= draw_para(c, f"•&nbsp;&nbsp;{esc(b)}",right_x, ry, right_w, P_BULLET) + 1
    ry -= 6

    # RIGHT: outlook & valuation
    if d.get("outlook_valuation"):
        ry -= section_title(c, "Outlook & Valuation", right_x, ry, right_w)
        ry -= draw_para(c, esc(d["outlook_valuation"]), right_x, ry, right_w) + 4
        if co.get("rating_rationale"):
            ry -= draw_para(c, f"<b>{esc(co['rating_rationale'])}</b>", right_x, ry, right_w, P_BODY_DARK) + 4
    ry -= 4

    # RIGHT: quarterly financials
    q = d.get("quarterly_financials") or {}
    qdata = generic_table_data(q, max_rows=11, currency=co.get("currency_unit"))
    if qdata:
        ry -= section_title(c, v(q.get("title"), "Quarterly Financials"), right_x, ry, right_w)
        ncols = len(qdata[0]) - 1
        cw = [right_w * 0.24] + [right_w * 0.76 / max(1, ncols)] * ncols
        ry -= draw_table(c, right_x, ry, qdata, cw) + 6

    footer(c, 1)


# ------------------------------------------------------------------- page 2

def draw_page2(c, d, chart_pngs):
    co = d.get("company") or {}
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(M, PAGE_H - 18, BRAND)
    c.drawRightString(PAGE_W - M, PAGE_H - 18, v(co.get("name")))

    y = PAGE_H - 44
    body_w = PAGE_W - 2 * M
    y -= section_title(c, "Key Highlights", M, y, body_w)
    for b in (d.get("key_highlights") or ["No highlights extracted."])[:7]:
        y -= draw_para(c, f"•&nbsp;&nbsp;{esc(b)}",M, y, body_w, P_BULLET) + 2
    y -= 10

    # charts grid (2 columns)
    if chart_pngs:
        order = [k for k in ("revenue", "ebitda", "pat", "segment") if k in chart_pngs]
        cw = (body_w - 16) / 2
        ch = cw * 0.60
        x_positions = [M, M + cw + 16]
        row_y = y
        for i, key in enumerate(order[:4]):
            col = i % 2
            if col == 0 and i > 0:
                row_y -= ch + 12
            draw_panel(c, chart_pngs[key], x_positions[col], row_y - ch, cw, ch)
        y = row_y - ch - 18

    # change in estimates
    est = d.get("estimate_changes") or {}
    if est.get("available") and est.get("rows"):
        y -= section_title(c, "Change in Estimates", M, y, body_w)
        data = generic_table_data(est, max_rows=8, first_col="Metric")
        ncols = len(data[0]) - 1
        cwid = [110] + [(body_w - 110) / max(1, ncols)] * ncols
        y -= draw_table(c, M, y, data, cwid) + 6

    footer(c, 2)


# ------------------------------------------------------------------- page 3

def draw_page3(c, d):
    co = d.get("company") or {}
    c.setFillColor(NAVY)
    c.rect(0, PAGE_H - 26, PAGE_W, 26, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(M, PAGE_H - 18, BRAND)
    c.drawRightString(PAGE_W - M, PAGE_H - 18, v(co.get("name")))

    y = PAGE_H - 44
    body_w = PAGE_W - 2 * M
    unit = co.get("currency_unit")
    fs_title = f"Financial Statements ({unit})" if unit else "Financial Statements"
    y -= section_title(c, fs_title, M, y, body_w)

    fs = d.get("financial_statements") or {}
    col_w = (body_w - 16) / 2
    xs = [M, M + col_w + 16]
    heights = [y, y]  # independent y-cursor per column

    for i, key in enumerate(("profit_loss", "balance_sheet", "cashflow", "ratios")):
        block = fs.get(key) or {}
        data = generic_table_data(block, max_rows=14)
        col = i % 2
        cy = heights[col]
        title = v(block.get("title"), key.replace("_", " ").title())
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(xs[col], cy - 8, title)
        cy -= 14
        if data:
            ncols = len(data[0]) - 1
            cwid = [col_w * 0.40] + [col_w * 0.60 / max(1, ncols)] * ncols
            cy -= draw_table(c, xs[col], cy, data, cwid, font_size=6.0)
        else:
            cy -= draw_para(c, "Not available in source document.", xs[col], cy, col_w, P_BODY)
        heights[col] = cy - 14

    y = min(heights) - 4

    # data verification (from validator.py)
    val = d.get("validation") or {}
    if val.get("total"):
        y -= section_title(c, "Data Verification", M, y, body_w, NAVY)
        cnt = val.get("counts") or {}
        summary = (f"{val['total']} arithmetic checks run against extracted figures — "
                   f"{cnt.get('ok', 0)} consistent, {cnt.get('filled', 0)} filled from raw data, "
                   f"{cnt.get('corrected', 0)} corrected, {cnt.get('mismatch', 0)} flagged, "
                   f"{cnt.get('skipped', 0)} skipped (different basis). Growth rates, margins and "
                   f"implied returns are recomputed in code from the underlying values; the model's "
                   f"arithmetic is not trusted.")
        y -= draw_para(c, summary, M, y, body_w, P_BODY_DARK) + 5
        flagged = [it for it in (val.get("flagged") or []) if it["status"] != "filled"][:6]
        if flagged:
            rows = [["Check", "Reported", "Recomputed", "Status"]]
            for it in flagged:
                rows.append([it["check"], it["reported"], it["computed"], it["status"].upper()])
            y -= draw_table(c, M, y, rows, [body_w * 0.46, body_w * 0.18, body_w * 0.18, body_w * 0.18]) + 8
        else:
            y -= 4

    # rating criteria + disclaimer
    y -= section_title(c, "Investment Rating Criteria", M, y, body_w, NAVY)
    data = [["Rating", "Large Caps", "Mid Caps", "Small Caps"],
            ["Buy", "Upside above 10%", "Upside above 15%", "Upside above 20%"],
            ["Accumulate", "—", "Upside 10%–15%", "Upside 10%–20%"],
            ["Hold", "Upside 0%–10%", "Upside 0%–10%", "Upside 0%–10%"],
            ["Reduce/Sell", "Downside more than 0%", "Downside more than 0%", "Downside more than 0%"]]
    y -= draw_table(c, M, y, data, [70, (body_w - 70) / 3] * 1 + [(body_w - 70) / 3, (body_w - 70) / 3],
                    font_size=6.4, align_right_from=99) + 10

    disclaimer = ("DISCLAIMER: This report was generated automatically from a user-supplied document using a "
                  "large language model. Figures are extracted, not audited, and may contain errors or omissions. "
                  "It is provided for demonstration purposes only and is not investment research, investment "
                  "advice, or a recommendation to buy or sell any security. Investments in securities markets are "
                  "subject to market risks. Please verify all figures against original company filings.")
    draw_para(c, disclaimer, M, y, body_w, ParagraphStyle("disc", parent=P_BODY, fontSize=6.4, leading=8.4))

    footer(c, 3)


# ------------------------------------------------------------------- page 4

def page4_has_content(d):
    """True if any of the page-4 optional sections carries real data."""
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
    co = d.get("company") or {}
    y = masthead(c, d)
    body_w = PAGE_W - 2 * M

    pos = d.get("investment_positives") or []
    risk = d.get("investment_risks") or []
    if pos or risk:
        y -= section_title(c, "Investment Rationale", M, y, body_w)
        y -= two_col_bullets(c, M, y, body_w, "Key Positives", pos, "Key Risks", risk) + 10

    # Valuation multiples
    vm = d.get("valuation_multiples") or {}
    vdata = generic_table_data(vm, max_rows=10, first_col="Multiple")
    if vdata and _has_values(vm.get("rows")):
        y -= section_title(c, "Valuation Multiples", M, y, body_w)
        ncols = len(vdata[0]) - 1
        cw = [120] + [(body_w - 120) / max(1, ncols)] * ncols
        y -= draw_table(c, M, y, vdata, cw) + 14

    # Peer comparison
    pc = d.get("peer_comparison") or {}
    pdata = peer_table_data(pc, max_rows=8)
    if pdata and any(v(x) != "—" for r in pc["rows"] for x in (r.get("values") or [])):
        y -= section_title(c, "Peer Comparison", M, y, body_w)
        ncols = len(pdata[0])
        cw = [body_w * 0.28] + [body_w * 0.72 / max(1, ncols - 1)] * (ncols - 1)
        y -= draw_table(c, M, y, pdata, cw) + 10

    footer(c, 4)


# -------------------------------------------------------------------- entry

def build_pdf(data: dict) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"{(data.get('company') or {}).get('name', 'Company')} — Research Report")

    chart_pngs = build_all_charts(data.get("charts"))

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
