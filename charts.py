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

Number = Optional[float]

TEAL = HexColor("#0e7c86")
NAVY = HexColor("#1b3a5c")
ORANGE = HexColor("#e07b39")
GREY = HexColor("#8a8f98")
LIGHT = HexColor("#e6ecec")
DONUT_PALETTE = [TEAL, NAVY, ORANGE, HexColor("#5da9a5"), HexColor("#9db4c8"), GREY]


def _is_number(v) -> bool:
    """True for real int/float values only. Excludes bool (a subclass of int),
    so a stray True/False from a bad extraction is dropped, not plotted as 1/0."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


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

def build_all_charts(charts: Optional[dict]) -> dict:
    """Return ``{name: panel}`` for every chart we have enough data to draw.

    Each panel is a small dict consumed by :func:`draw_panel`. Charts with
    insufficient data are omitted so the PDF layer can skip missing panels.
    """
    charts = charts or {}
    labels = charts.get("quarter_labels") or []
    out: dict = {}
    spec = [
        ("revenue", "Revenue", charts.get("revenue"), charts.get("revenue_growth_pct"), "Revenue", "Growth (%)"),
        ("ebitda", "EBITDA", charts.get("ebitda"), charts.get("ebitda_margin_pct"), "EBITDA", "Margin (%)"),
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
                 if _is_number(v) and v > 0]
    if len(seg_pairs) >= 2:
        labs, vals = zip(*seg_pairs)
        out["segment"] = {"kind": "donut", "labels": list(labs), "values": list(vals),
                          "title": charts.get("segment_title") or "Business Mix"}
    return out


# -------------------------------------------------------------------- drawing

def draw_panel(c, panel: dict, x: float, y: float, w: float, h: float) -> None:
    """Render one panel into the box with bottom-left corner (x, y) and size w×h."""
    if not panel:
        return
    if panel["kind"] == "barline":
        _draw_bar_line(c, panel, x, y, w, h)
    elif panel["kind"] == "donut":
        _draw_donut(c, panel, x, y, w, h)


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
    for i, b in enumerate(bars):
        cx = px0 + slot * (i + 0.5)
        if b is not None and b > 0:
            bh = b / max_bar * plot_h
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
        coords = [(px0 + slot * (i + 0.5), py0 + (v - ymin) / span * plot_h) for i, v in pts]
        c.setStrokeColor(ORANGE); c.setLineWidth(1.2)
        for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
            c.line(x1, y1, x2, y2)
        c.setFillColor(ORANGE); c.setFont("Helvetica", 5.4)
        for (cx, cy), (_, val) in zip(coords, pts):
            c.circle(cx, cy, 1.4, fill=1, stroke=0)
            c.drawCentredString(cx, min(cy + 3, py1), f"{val:.1f}%")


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
    ly = cy + min(len(labels), 6) * 5 - 3
    c.setFont("Helvetica", 5.8)
    for i, lab in enumerate(labels[:6]):
        c.setFillColor(DONUT_PALETTE[i % len(DONUT_PALETTE)])
        c.rect(lx, ly, 5, 5, fill=1, stroke=0)
        c.setFillColor(GREY)
        name = lab if len(lab) <= 18 else lab[:17] + "…"
        c.drawString(lx + 8, ly, name)
        ly -= 10
