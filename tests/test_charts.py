"""Tests for charts.py — native reportlab vector panels and graceful skipping."""
import io

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from charts import build_all_charts, build_comparison_panel, draw_panel, _clean, _is_number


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


def test_draw_panel_cleans_model_labels():
    """Helvetica has no rupee sign or Unicode hyphens, so model labels are cleaned first."""
    drawn = []

    class _Recording(canvas.Canvas):
        def drawString(self, x, y, text, *a, **k):
            drawn.append(text)
            return super().drawString(x, y, text, *a, **k)

        def drawCentredString(self, x, y, text, *a, **k):
            drawn.append(text)
            return super().drawCentredString(x, y, text, *a, **k)

    panel = {"kind": "grouped",
             "labels": ["Net interest income (\N{INDIAN RUPEE SIGN} bn)", "Non\N{NON-BREAKING HYPHEN}interest income"],
             "a": [200.5, 64.9], "b": [215.3, 73.6],
             "a_label": "Q2\N{NON-BREAKING HYPHEN}FY25", "b_label": "Q2FY26",
             "title": "Q2FY26 vs Q2\N{NON-BREAKING HYPHEN}FY25"}
    draw_panel(_Recording(io.BytesIO(), pagesize=A4), panel, 60, 500, 240, 150)
    text = " ".join(drawn)
    assert "Rs." in text and "Q2-FY25" in text
    assert "\N{INDIAN RUPEE SIGN}" not in text and "\N{NON-BREAKING HYPHEN}" not in text


def test_draw_panel_none_is_noop():
    # drawing None or an empty panel must not raise
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    draw_panel(c, None, 0, 0, 100, 100)
    draw_panel(c, {}, 0, 0, 100, 100)
    c.save()


# ---------------------------------------------------- comparison fallback

QUARTERLY = {
    "title": "Quarterly Financials Consolidated",
    "columns": ["Q2FY25", "Q2FY26", "YoY Growth (%)"],
    "rows": [
        {"label": "Net Interest Income", "values": ["200.48", "215.29", "7.4"]},
        {"label": "Non-Interest Income", "values": ["64.96", "73.56", "13.2"]},
        {"label": "Core Operating Profit", "values": ["160.43", "170.78", "6.5"]},
        {"label": "Profit After Tax", "values": ["117.46", "123.59", "5.2"]},
    ],
}


def test_comparison_panel_from_quarterly_table():
    panel = build_comparison_panel(QUARTERLY)
    assert panel["kind"] == "grouped"
    assert panel["labels"][0] == "Net Interest Income"
    assert panel["a"] == [200.48, 64.96, 160.43, 117.46]
    assert panel["b"] == [215.29, 73.56, 170.78, 123.59]
    assert panel["a_label"] == "Q2FY25" and panel["b_label"] == "Q2FY26"
    assert "%" not in panel["a_label"]  # growth column skipped


def test_comparison_panel_needs_two_periods_and_two_rows():
    assert build_comparison_panel(None) is None
    assert build_comparison_panel({"columns": ["Q2FY26"], "rows": []}) is None
    one_row = {"columns": ["Q2FY25", "Q2FY26"],
               "rows": [{"label": "PAT", "values": ["1", "2"]}]}
    assert build_comparison_panel(one_row) is None
    non_numeric = {"columns": ["Q2FY25", "Q2FY26"],
                   "rows": [{"label": "PAT", "values": ["n/a", "—"]},
                            {"label": "NII", "values": [None, ""]}]}
    assert build_comparison_panel(non_numeric) is None


def test_build_all_charts_falls_back_to_comparison():
    # all-null model series (the typical bank extraction) → synthesised panel
    null_charts = {"quarter_labels": ["Q1", "Q2", "Q3", "Q4"],
                   "pat": [None, None, None, None]}
    out = build_all_charts(null_charts, QUARTERLY)
    assert set(out) == {"comparison"}
    assert _draw(out["comparison"])  # renders without error


def test_no_fallback_when_trend_charts_exist():
    charts = {"quarter_labels": ["Q1", "Q2"], "pat": [10, 12]}
    out = build_all_charts(charts, QUARTERLY)
    assert "pat" in out and "comparison" not in out


def test_balance_sheet_second_fallback_panel():
    balance = {"columns": ["Sep 30, 2024", "Sep 30, 2025"],
               "rows": [{"label": "Advances", "values": ["12,772.40", "14,084.56"]},
                        {"label": "Investments", "values": ["4,790.98", "4,995.92"]}]}
    out = build_all_charts({}, QUARTERLY, balance)
    assert set(out) == {"comparison", "balance"}
    assert out["balance"]["title"] == "Balance Sheet"
    assert out["balance"]["a"] == [12772.40, 4790.98]
    assert _draw(out["balance"])
