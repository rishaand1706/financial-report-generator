"""
charts.py — Draws the report's charts as native reportlab vector graphics,
straight onto the PDF canvas. No matplotlib/numpy/Pillow dependency, which keeps
the serverless bundle small and cold starts fast.

``build_all_charts`` returns a dict of lightweight "panel" descriptors (only for
series with enough data); ``draw_panel`` renders one panel into a given box on
the canvas. Panels with insufficient data are simply omitted, so the PDF layer
can test membership and skip missing panels.
"""
import math
from typing import List, Optional, Sequence

from reportlab.lib.colors import HexColor, white

from grounding import comparable_periods
from pdf_text import pdf_safe

Number = Optional[float]

TEAL = HexColor("#0e7c86")
NAVY = HexColor("#1b3a5c")
ORANGE = HexColor("#e07b39")
GREY = HexColor("#8a8f98")
LIGHT = HexColor("#e6ecec")
INK = HexColor("#33414f")
DONUT_PALETTE = [TEAL, NAVY, ORANGE, HexColor("#5da9a5"), HexColor("#9db4c8"), GREY]
MAX_BARS = 12       # what fits a panel at a readable size


def _is_number(v) -> bool:
    """True for real int/float values only. Excludes bool (a subclass of int),
    so a stray True/False from a bad extraction is dropped, not plotted as 1/0,
    and NaN and infinity, which json.loads accepts and a PDF cannot draw."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < math.inf


def _parse_num(x) -> Optional[float]:
    """Coerce a table cell to float: accepts numbers or strings like '1,234.5'."""
    if _is_number(x):
        return float(x)
    if isinstance(x, str):
        try:
            return float(x.replace(",", "").strip())
        except ValueError:
            return None
    return None


def _clean(labels: Sequence, *series: Sequence) -> Optional[List[list]]:
    """Keep only positions where at least the first series has a number.

    Returns ``[labels, *aligned_series]`` with non-numeric cells set to ``None``,
    or ``None`` if fewer than two usable data points remain.
    """
    keep = [i for i, v in enumerate(series[0] or [])
            if i < len(labels) and _is_number(v)]
    if len(keep) < 2:
        return None
    out = [[str(labels[i]) for i in keep]]
    for s in series:
        out.append([(s[i] if s and i < len(s) and _is_number(s[i]) else None) for i in keep])
    return out


# ------------------------------------------------------------------ builders

def build_comparison_panel(block: Optional[dict], title: str = None) -> Optional[dict]:
    """Fallback panel: period-vs-period grouped bars synthesised from a
    two-period table block (quarterly financials, balance sheet, …).

    Banks and other non-industrial companies often disclose only a YoY pair
    (e.g. Q2FY25 vs Q2FY26), so the model's trend series come back null and no
    bar/line chart survives. These tables, however, are reliably extracted —
    build the chart from them in code instead of trusting the model.
    """
    block = block or {}
    cols = [str(cc) for cc in (block.get("columns") or [])]
    # compare the earliest vs the latest period column (widest YoY span), and only
    # periods of one length: a quarter against a half-year is not growth
    period_cols = [i for i, name in enumerate(cols)
                   if "%" not in name and "growth" not in name.lower()]
    alike = next((group for group in comparable_periods(cols) if len(group) > 1), period_cols)
    if len(alike) < 2:
        return None
    idx = [alike[0], alike[-1]]
    triples = []
    for r in block.get("rows") or []:
        vals = r.get("values") or []
        a = _parse_num(vals[idx[0]]) if idx[0] < len(vals) else None
        b = _parse_num(vals[idx[1]]) if idx[1] < len(vals) else None
        if a is not None and b is not None and (a > 0 or b > 0):
            triples.append((str(r.get("label") or ""), a, b))
    if len(triples) < 2:
        return None
    labels, a_vals, b_vals = (list(t) for t in zip(*triples[:5]))
    return {"kind": "grouped", "labels": labels, "a": a_vals, "b": b_vals,
            "a_label": cols[idx[0]], "b_label": cols[idx[1]],
            "title": title or f"{cols[idx[1]]} vs {cols[idx[0]]}"}


def _is_whole(values: Sequence[float], total: Number) -> bool:
    """Can these parts be drawn as a pie? Only if they add up to something: about
    100%, or ``total``, the sum the document itself prints (see grounding.py).
    Shares of an incomplete list would all be too large."""
    if any(v <= 0 for v in values) or len(values) > len(DONUT_PALETTE):
        return False
    return abs(sum(values) - 100) <= 2 or _is_number(total) and abs(sum(values) - total) <= 0.011 * total


def build_all_charts(charts: Optional[dict], quarterly: Optional[dict] = None,
                     balance_sheet: Optional[dict] = None) -> dict:
    """Return ``{name: panel}`` for every chart we have enough data to draw.

    Each panel is a small dict consumed by :func:`draw_panel`. Charts with
    insufficient data are omitted so the PDF layer can skip missing panels.
    When no trend chart survives, a period-comparison chart is synthesised
    from the quarterly financials table so page 2 is never chartless.
    """
    charts = charts or {}
    labels = charts.get("quarter_labels") or []
    out: dict = {}
    # A bank's "revenue" bars are net interest income; grounding.py names them.
    topline, operating = charts.get("revenue_label") or "Revenue", charts.get("ebitda_label") or "EBITDA"
    spec = [
        ("revenue", topline, charts.get("revenue"), charts.get("revenue_growth_pct"), topline, "Growth (%)"),
        ("ebitda", operating, charts.get("ebitda"), charts.get("ebitda_margin_pct"), operating, "Margin (%)"),
        ("pat", "PAT", charts.get("pat"), charts.get("pat_margin_pct"), "PAT", "Margin (%)"),
    ]
    for key, title, bars, line, bl, ll in spec:
        if not (labels and bars):
            continue
        cleaned = _clean(labels, bars, line or [])
        if not cleaned:
            continue
        lab, barvals, linevals = cleaned
        out[key] = {"kind": "barline", "labels": lab, "bars": barvals,
                    "line": linevals, "title": title, "bar_label": bl, "line_label": ll}

    seg_pairs = [(str(l), v) for l, v in
                 zip(charts.get("segment_labels") or [], charts.get("segment_values") or [])
                 if _is_number(v)]
    if len(seg_pairs) >= 2 and any(v > 0 for _, v in seg_pairs):
        labs, vals = zip(*seg_pairs)
        out["segment"] = {"kind": "donut" if _is_whole(vals, charts.get("segment_total")) else "hbar",
                          "labels": list(labs), "values": list(vals),
                          "title": charts.get("segment_title") or "Business Mix"}

    if not any(k in out for k in ("revenue", "ebitda", "pat")):
        panel = build_comparison_panel(quarterly)
        if panel:
            out["comparison"] = panel
        bs = build_comparison_panel(balance_sheet, title="Balance Sheet")
        if bs:
            out["balance"] = bs
    return out


# -------------------------------------------------------------------- drawing

_PANEL_TEXT_KEYS = ("title", "bar_label", "line_label", "a_label", "b_label")


def draw_panel(c, panel: dict, x: float, y: float, w: float, h: float) -> None:
    """Render one panel into the box with bottom-left corner (x, y) and size w×h."""
    if not panel:
        return
    # Labels come from the model and Helvetica lacks ₹ and the Unicode hyphens.
    panel = {**panel, "labels": [pdf_safe(str(lab)) for lab in panel.get("labels") or []],
             **{k: pdf_safe(str(panel[k])) for k in _PANEL_TEXT_KEYS if panel.get(k) is not None}}
    if panel["kind"] == "barline":
        _draw_bar_line(c, panel, x, y, w, h)
    elif panel["kind"] == "donut":
        _draw_donut(c, panel, x, y, w, h)
    elif panel["kind"] == "hbar":
        _draw_hbar(c, panel, x, y, w, h)
    elif panel["kind"] == "grouped":
        _draw_grouped(c, panel, x, y, w, h)


def _title(c, text: str, x: float, top_y: float) -> None:
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(x, top_y - 8, text)


def _draw_bar_line(c, p: dict, x: float, y: float, w: float, h: float) -> None:
    labels, bars, line = p["labels"], p["bars"], p["line"]
    n = len(bars)
    top_y = y + h
    _title(c, p["title"], x, top_y)

    # legend row under the title
    lg_y = top_y - 18
    c.setFont("Helvetica", 5.6)
    c.setFillColor(TEAL); c.rect(x, lg_y, 5, 5, fill=1, stroke=0)
    c.setFillColor(GREY); c.drawString(x + 8, lg_y, p["bar_label"])
    has_line = any(v is not None for v in line)
    if has_line:
        lx = x + 8 + c.stringWidth(p["bar_label"], "Helvetica", 5.6) + 12
        c.setStrokeColor(ORANGE); c.setLineWidth(1.2)
        c.line(lx, lg_y + 2.5, lx + 9, lg_y + 2.5)
        c.setFillColor(GREY); c.drawString(lx + 12, lg_y, p["line_label"])

    # plot box
    px0, px1 = x + 2, x + w - 2
    py0, py1 = y + 12, lg_y - 6
    plot_h = max(py1 - py0, 6)

    # baseline
    c.setStrokeColor(LIGHT); c.setLineWidth(0.6)
    c.line(px0, py0, px1, py0)

    slot = (px1 - px0) / max(n, 1)
    bw = slot * 0.55
    max_bar = max([b for b in bars if b is not None] + [0]) or 1

    # bars + x labels
    bar_h = plot_h * (0.8 if has_line else 1)       # room for the line's labels above
    for i, b in enumerate(bars):
        cx = px0 + slot * (i + 0.5)
        if b is not None and b > 0:
            bh = b / max_bar * bar_h
            c.setFillColor(TEAL)
            c.rect(cx - bw / 2, py0, bw, bh, fill=1, stroke=0)
        c.setFillColor(GREY); c.setFont("Helvetica", 5.6)
        c.drawCentredString(cx, py0 - 8, labels[i] if i < len(labels) else "")

    # secondary-axis line (%)
    if has_line:
        pts = [(i, v) for i, v in enumerate(line) if v is not None]
        ys = [v for _, v in pts]
        ymin, ymax = min(ys + [0]), max(ys)
        span = (ymax - ymin) or 1
        coords = [(px0 + slot * (i + 0.5), py0 + (v - ymin) / span * (plot_h - 7)) for i, v in pts]
        c.setStrokeColor(ORANGE); c.setLineWidth(1.2)
        for (i, _), (j, _), (x1, y1), (x2, y2) in zip(pts, pts[1:], coords, coords[1:]):
            if j == i + 1:                          # a gap in the data is a gap in the line
                c.line(x1, y1, x2, y2)
        c.setFont("Helvetica", 5.4)
        for (cx, cy), (_, val) in zip(coords, pts):
            label = f"{val:.1f}%"
            half = c.stringWidth(label, "Helvetica", 5.4) / 2 + 1
            c.setFillColor(white)                   # orange on a teal bar is hard to read
            c.rect(cx - half, cy + 2, 2 * half, 5.6, fill=1, stroke=0)
            c.setFillColor(ORANGE)
            c.circle(cx, cy, 1.4, fill=1, stroke=0)
            c.drawCentredString(cx, cy + 3, label)


def _wrap_two_lines(c, text: str, font: str, size: float, max_w: float) -> List[str]:
    """Split a metric name onto at most two lines that fit ``max_w``."""
    if c.stringWidth(text, font, size) <= max_w:
        return [text]
    words = text.split()
    line1, rest = words[0], words[1:]
    for wd in list(rest):
        cand = f"{line1} {wd}"
        if c.stringWidth(cand, font, size) <= max_w:
            line1 = cand
            rest = rest[1:]
        else:
            break
    line2 = " ".join(rest)
    if not line2:
        return [line1]
    if c.stringWidth(line2, font, size) > max_w:
        while len(line2) > 1 and c.stringWidth(line2 + "…", font, size) > max_w:
            line2 = line2[:-1]
        line2 += "…"
    return [line1, line2]


def _draw_grouped(c, p: dict, x: float, y: float, w: float, h: float) -> None:
    labels, a, b = p["labels"], p["a"], p["b"]
    n = len(labels)
    top_y = y + h
    _title(c, p["title"], x, top_y)

    # legend row under the title: prior period (navy) vs latest (teal)
    lg_y = top_y - 18
    c.setFont("Helvetica", 5.6)
    c.setFillColor(NAVY); c.rect(x, lg_y, 5, 5, fill=1, stroke=0)
    c.setFillColor(GREY); c.drawString(x + 8, lg_y, p["a_label"])
    lx = x + 8 + c.stringWidth(p["a_label"], "Helvetica", 5.6) + 12
    c.setFillColor(TEAL); c.rect(lx, lg_y, 5, 5, fill=1, stroke=0)
    c.setFillColor(GREY); c.drawString(lx + 8, lg_y, p["b_label"])

    px0, px1 = x + 2, x + w - 2
    py0, py1 = y + 18, lg_y - 6
    plot_h = max(py1 - py0, 6)

    c.setStrokeColor(LIGHT); c.setLineWidth(0.6)
    c.line(px0, py0, px1, py0)

    slot = (px1 - px0) / max(n, 1)
    bw = slot * 0.26
    max_val = max([val for val in a + b if val > 0] + [0]) or 1

    for i in range(n):
        cx = px0 + slot * (i + 0.5)
        for val, colour, off in ((a[i], NAVY, -bw - 0.6), (b[i], TEAL, 0.6)):
            if val > 0:
                c.setFillColor(colour)
                c.rect(cx + off, py0, bw, val / max_val * plot_h, fill=1, stroke=0)
        c.setFillColor(GREY); c.setFont("Helvetica", 5.2)
        ly = py0 - 8
        for line in _wrap_two_lines(c, labels[i], "Helvetica", 5.2, slot - 4)[:2]:
            c.drawCentredString(cx, ly, line)
            ly -= 6


def _draw_donut(c, p: dict, x: float, y: float, w: float, h: float) -> None:
    labels, values = p["labels"], p["values"]
    top_y = y + h
    _title(c, p["title"], x, top_y)

    total = float(sum(values)) or 1.0
    # donut occupies the left portion; legend sits to the right
    area_h = (top_y - 14) - y
    r = max(min(area_h, w * 0.5) / 2, 8)
    cx = x + r + 4
    cy = y + area_h / 2

    start = 90.0
    for i, val in enumerate(values):
        extent = -(val / total) * 360.0
        c.setFillColor(DONUT_PALETTE[i % len(DONUT_PALETTE)])
        c.wedge(cx - r, cy - r, cx + r, cy + r, start, extent, fill=1, stroke=0)
        # percentage label at the wedge mid-angle
        mid = (start + extent / 2)
        rad = math.radians(mid)
        lx, ly = cx + math.cos(rad) * r * 0.78, cy + math.sin(rad) * r * 0.78
        pct = val / total * 100
        if pct >= 6:
            c.setFillColor(white); c.setFont("Helvetica-Bold", 5.4)
            c.drawCentredString(lx, ly - 2, f"{pct:.0f}%")
        start += extent
    # punch the centre hole
    c.setFillColor(white)
    c.circle(cx, cy, r * 0.58, fill=1, stroke=0)

    # legend
    lx = cx + r + 12
    names = [_wrap_two_lines(c, lab, "Helvetica", 5.8, x + w - lx - 8) for lab in labels]
    ly = cy + sum(4 + 6 * len(name) for name in names) / 2 - 8
    for i, name in enumerate(names):
        c.setFillColor(DONUT_PALETTE[i % len(DONUT_PALETTE)])
        c.rect(lx, ly, 5, 5, fill=1, stroke=0)
        c.setFillColor(GREY); c.setFont("Helvetica", 5.8)
        for line in name:
            c.drawString(lx + 8, ly, line)
            ly -= 6
        ly -= 4


def _amounts(values: Sequence[float]) -> List[str]:
    """The values as text, all with the decimals the most precise one needs (two at most)."""
    decimals = next((d for d in (0, 1) if all(round(v, d) == round(v, 2) for v in values)), 2)
    return [f"{v:,.{decimals}f}" for v in values]


def _draw_hbar(c, p: dict, x: float, y: float, w: float, h: float) -> None:
    """Parts that make no whole: one bar each, largest first, with its own amount."""
    top_y = y + h
    _title(c, p["title"], x, top_y)
    parts = sorted(zip(p["labels"], p["values"]), key=lambda part: -part[1])
    left_out = len(parts) - MAX_BARS
    parts = parts[:MAX_BARS]
    amounts = _amounts([v for _, v in parts])
    top, bottom = top_y - 16, y + (8 if left_out > 0 else 1)

    font, size = "Helvetica", 5.8
    row_h = min((top - bottom) / len(parts), 17)
    name_w = min(max(c.stringWidth(name, font, size) for name, _ in parts), w * 0.42)
    amount_w = max(c.stringWidth(amount, font, size) for amount in amounts)
    bar_x, bar_w = x + name_w + 6, w - name_w - amount_w - 12
    largest = max(v for _, v in parts)
    for i, (name, value) in enumerate(parts):
        mid = top - row_h * (i + 0.5)
        lines = _wrap_two_lines(c, name, font, size, name_w)
        c.setFillColor(INK); c.setFont(font, size)
        for n, line in enumerate(lines):
            c.drawRightString(bar_x - 4, mid - 2 + (len(lines) - 1) * 2.7 - n * 5.4, line)
        length = max(value, 0) / largest * bar_w
        if length:
            c.setFillColor(TEAL)
            c.rect(bar_x, mid - row_h * 0.3, length, row_h * 0.6, fill=1, stroke=0)
        c.setFillColor(INK)
        c.drawString(bar_x + length + 3, mid - 2, amounts[i])
    c.setStrokeColor(LIGHT); c.setLineWidth(0.6)
    c.line(bar_x, top, bar_x, top - row_h * len(parts))
    if left_out > 0:
        c.setFillColor(GREY); c.setFont(font, 5.4)
        c.drawString(x, y + 1, f"+ {left_out} smaller, not shown")
