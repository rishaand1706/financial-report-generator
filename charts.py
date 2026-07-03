"""
charts.py — Renders the report's chart images (PNG bytes) with matplotlib.
Each function returns None when the data isn't sufficient, so the PDF layer
can skip missing charts gracefully.
"""
import io
from typing import List, Optional, Sequence

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

Number = Optional[float]

TEAL = "#0e7c86"
NAVY = "#1b3a5c"
ORANGE = "#e07b39"
GREY = "#8a8f98"

plt.rcParams.update({
    "font.size": 7.5,
    # Prefer Helvetica/Arial when the host has them; fall back silently to the
    # bundled DejaVu Sans (avoids "Font family not found" warnings on servers).
    "font.family": "sans-serif",
    "font.sans-serif": ["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"],
    "axes.edgecolor": "#cccccc",
    "axes.linewidth": 0.6,
})


def _clean(labels: Sequence, *series: Sequence) -> Optional[List[list]]:
    """Keep only positions where at least the first series has a number.

    Returns ``[labels, *aligned_series]`` with non-numeric cells set to ``None``,
    or ``None`` if fewer than two usable data points remain.
    """
    keep = [i for i, v in enumerate(series[0] or [])
            if i < len(labels) and isinstance(v, (int, float))]
    if len(keep) < 2:
        return None
    out = [[labels[i] for i in keep]]
    for s in series:
        out.append([(s[i] if s and i < len(s) and isinstance(s[i], (int, float)) else None) for i in keep])
    return out


def _fig_to_png(fig) -> bytes:
    """Serialize a matplotlib figure to PNG bytes and close it."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def bar_line_chart(labels: Sequence, bars: Sequence[Number], line: Sequence[Number],
                   title: str, bar_label: str, line_label: str) -> Optional[bytes]:
    """Bars (values) + secondary-axis line (%) — the sample report's core chart
    style. Returns PNG bytes, or ``None`` when there are too few data points."""
    cleaned = _clean(labels, bars, line)
    if not cleaned:
        return None
    labels, bars, line = cleaned

    fig, ax = plt.subplots(figsize=(3.4, 2.0))
    ax.bar(range(len(bars)), [b or 0 for b in bars], width=0.55, color=TEAL, label=bar_label)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, rotation=0 if len(labels) <= 5 else 35, fontsize=6.5)
    ax.set_title(title, fontsize=9, fontweight="bold", color=NAVY, loc="left")
    ax.tick_params(length=0)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)

    if any(v is not None for v in line):
        ax2 = ax.twinx()
        xs = [i for i, v in enumerate(line) if v is not None]
        ys = [v for v in line if v is not None]
        ax2.plot(xs, ys, color=ORANGE, marker="o", markersize=2.5, linewidth=1.2, label=line_label)
        for x, y in zip(xs, ys):
            ax2.annotate(f"{y:.1f}%", (x, y), textcoords="offset points", xytext=(0, 5),
                         fontsize=6, color=ORANGE, ha="center")
        ax2.tick_params(length=0, labelsize=6.5)
        ax2.spines["top"].set_visible(False)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="lower left", bbox_to_anchor=(0.35, 1.0),
                  ncol=2, fontsize=6, frameon=False, borderaxespad=0)
    else:
        ax.legend(loc="lower left", bbox_to_anchor=(0.35, 1.0), ncol=2,
                  fontsize=6, frameon=False, borderaxespad=0)
    return _fig_to_png(fig)


def donut_chart(labels: Sequence, values: Sequence[Number], title: str) -> Optional[bytes]:
    """Donut/pie chart of a segment mix. Returns PNG bytes, or ``None`` when
    fewer than two positive values are available."""
    pairs = [(l, v) for l, v in zip(labels or [], values or []) if isinstance(v, (int, float)) and v > 0]
    if len(pairs) < 2:
        return None
    labels, values = zip(*pairs)
    palette = [TEAL, NAVY, ORANGE, "#5da9a5", "#9db4c8", GREY]
    fig, ax = plt.subplots(figsize=(3.4, 2.0))
    wedges, _, _ = ax.pie(values, colors=palette[: len(values)], startangle=90,
                          wedgeprops={"width": 0.42}, autopct="%1.0f%%",
                          pctdistance=0.78, textprops={"fontsize": 6, "color": "white"})
    ax.legend(wedges, labels, loc="center left", bbox_to_anchor=(0.98, 0.5), fontsize=6, frameon=False)
    ax.set_title(title, fontsize=9, fontweight="bold", color=NAVY, loc="left")
    return _fig_to_png(fig)


def build_all_charts(charts: Optional[dict]) -> dict:
    """Return ``{name: png_bytes}`` for every chart we can draw from the data.

    Charts with insufficient data are simply omitted, so the PDF layer can test
    membership (``if "revenue" in chart_pngs``) and skip missing panels.
    """
    charts = charts or {}
    labels = charts.get("quarter_labels") or []
    out = {}
    spec = [
        ("revenue", "Revenue", charts.get("revenue"), charts.get("revenue_growth_pct"), "Revenue", "Growth (%)"),
        ("ebitda", "EBITDA", charts.get("ebitda"), charts.get("ebitda_margin_pct"), "EBITDA", "Margin (%)"),
        ("pat", "PAT", charts.get("pat"), charts.get("pat_margin_pct"), "PAT", "Margin (%)"),
    ]
    for key, title, bars, line, bl, ll in spec:
        if labels and bars:
            png = bar_line_chart(labels, bars, line or [], title, bl, ll)
            if png:
                out[key] = png
    seg = donut_chart(charts.get("segment_labels"), charts.get("segment_values"),
                      charts.get("segment_title") or "Business Mix")
    if seg:
        out["segment"] = seg
    return out
