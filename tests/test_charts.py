"""Tests for charts.py — native reportlab vector panels and graceful skipping."""
import io

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from charts import build_all_charts, draw_panel, _clean, _is_number


def _draw(panel):
    """Draw a panel onto a throwaway canvas and return the PDF bytes."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    draw_panel(c, panel, 60, 500, 240, 150)
    c.showPage()
    c.save()
    return buf.getvalue()


def test_is_number_excludes_bool():
    assert _is_number(3) and _is_number(2.5)
    assert not _is_number(True) and not _is_number(False)
    assert not _is_number("5") and not _is_number(None)


def test_clean_drops_sparse_series():
    assert _clean(["a"], [1]) is None            # only one point
    out = _clean(["a", "b", "c"], [1, None, 3])  # gaps in first series dropped
    assert out[0] == ["a", "c"]
    assert out[1] == [1, 3]


def test_clean_handles_series_longer_than_labels():
    out = _clean(["Q1", "Q2"], [10, 20, 30, 40])
    assert out is not None
    assert out[0] == ["Q1", "Q2"]
    assert out[1] == [10, 20]


def test_build_all_charts_from_full_data():
    charts = {
        "quarter_labels": ["Q1", "Q2", "Q3", "Q4"],
        "revenue": [100, 120, 130, 150],
        "revenue_growth_pct": [5, 10, 8, 15],
        "ebitda": [25, 30, 32, 40],
        "ebitda_margin_pct": [25, 25, 24.6, 26.7],
        "pat": [10, 12, 13, 18],
        "pat_margin_pct": [10, 10, 10, 12],
        "segment_labels": ["Retail", "Corporate"],
        "segment_values": [60, 40],
        "segment_title": "Mix",
    }
    out = build_all_charts(charts)
    assert set(out) == {"revenue", "ebitda", "pat", "segment"}
    assert out["revenue"]["kind"] == "barline"
    assert out["segment"]["kind"] == "donut"


def test_build_all_charts_empty():
    assert build_all_charts(None) == {}
    assert build_all_charts({}) == {}


def test_build_all_charts_skips_insufficient():
    # single data point → barline dropped; single segment → donut dropped
    out = build_all_charts({
        "quarter_labels": ["Q1"], "revenue": [100],
        "segment_labels": ["A"], "segment_values": [100],
    })
    assert out == {}


def test_draw_barline_panel_renders_pdf():
    panel = {"kind": "barline", "labels": ["Q1", "Q2", "Q3"],
             "bars": [100, 120, 150], "line": [10.0, 20.0, 25.0],
             "title": "Revenue", "bar_label": "Revenue", "line_label": "Growth (%)"}
    pdf = _draw(panel)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 800


def test_draw_barline_without_line():
    panel = {"kind": "barline", "labels": ["Q1", "Q2"], "bars": [100, 120],
             "line": [None, None], "title": "Revenue", "bar_label": "R", "line_label": "G"}
    assert _draw(panel)[:5] == b"%PDF-"


def test_draw_donut_panel_renders_pdf():
    panel = {"kind": "donut", "labels": ["A", "B", "C"], "values": [40, 35, 25], "title": "Mix"}
    pdf = _draw(panel)
    assert pdf[:5] == b"%PDF-" and len(pdf) > 800


def test_draw_panel_none_is_noop():
    # drawing None or an empty panel must not raise
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    draw_panel(c, None, 0, 0, 100, 100)
    draw_panel(c, {}, 0, 0, 100, 100)
    c.save()
