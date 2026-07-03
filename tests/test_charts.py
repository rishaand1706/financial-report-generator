"""Tests for charts.py — PNG rendering and graceful skipping."""
from charts import bar_line_chart, donut_chart, build_all_charts, _clean


def _is_png(b):
    return isinstance(b, bytes) and b[:8] == b"\x89PNG\r\n\x1a\n"


def test_bar_line_chart_renders():
    png = bar_line_chart(
        ["Q1", "Q2", "Q3"], [100, 120, 150], [10.0, 20.0, 25.0],
        "Revenue", "Revenue", "Growth (%)",
    )
    assert _is_png(png)


def test_bar_line_chart_none_when_too_few_points():
    assert bar_line_chart(["Q1"], [100], [None], "Revenue", "R", "G") is None


def test_bar_line_chart_without_line():
    png = bar_line_chart(["Q1", "Q2"], [100, 120], [None, None], "Revenue", "R", "G")
    assert _is_png(png)


def test_donut_chart_renders():
    assert _is_png(donut_chart(["A", "B", "C"], [40, 35, 25], "Mix"))


def test_donut_chart_none_when_insufficient():
    assert donut_chart(["A"], [100], "Mix") is None
    assert donut_chart([], [], "Mix") is None


def test_clean_drops_sparse_series():
    assert _clean(["a"], [1]) is None            # only one point
    # positions where the first series lacks a number are dropped entirely
    out = _clean(["a", "b", "c"], [1, None, 3])
    assert out[0] == ["a", "c"]
    assert out[1] == [1, 3]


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
    assert all(_is_png(v) for v in out.values())


def test_clean_handles_series_longer_than_labels():
    # A numeric series longer than labels must not IndexError.
    out = _clean(["Q1", "Q2"], [10, 20, 30, 40])
    assert out is not None
    assert out[0] == ["Q1", "Q2"]
    assert out[1] == [10, 20]


def test_bar_line_chart_mismatched_lengths_no_crash():
    png = bar_line_chart(["Q1", "Q2", "Q3"], [10, 20, 30, 40, 50], [1, 2, 3, 4, 5],
                         "Revenue", "R", "G")
    assert _is_png(png)


def test_build_all_charts_empty():
    assert build_all_charts(None) == {}
    assert build_all_charts({}) == {}
