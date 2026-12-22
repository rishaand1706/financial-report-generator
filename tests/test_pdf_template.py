"""The finished PDF, read back: numbers stay whole and nothing overlaps."""
import io

import fitz  # PyMuPDF: test-only, pinned in requirements-dev.txt
import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from charts import ORANGE, build_all_charts, draw_panel
from pdf_template import _cell_font, _rail_width, _verification_summary, build_pdf, fit_name, fit_table
from validator import validate_and_derive


def render(data, page=0):
    with fitz.open(stream=build_pdf(validate_and_derive(data)), filetype="pdf") as doc:
        return doc[page].get_text("dict"), doc[page].get_text("words"), doc[page].get_drawings()


def words_of(words):
    return [w[4] for w in words]


# --------------------------------------------------------------------- tables

HOME_FIRST = {"company": {"name": "Home First Finance Company India Limited", "currency_unit": "Rs. mn"},
              "annual_summary": {"columns": ["FY23A", "FY24A", "FY25A", "FY26A"], "rows": [
                  {"label": "Total Income", "values": ["7,910.0", "11,374.0", "15,392.0", "19,227.2"]},
                  {"label": "Net Interest Income", "values": ["3,792.0", "4,710.0", "5,667.9", "7,838.1"]},
                  {"label": "AUM", "values": ["71,980", "96,978", "1,27,127", "1,58,777"]}]}}


def test_financial_summary_numbers_stay_on_one_line():
    """They used to print as "7,910" over ".0" and "1,27," over "127"."""
    words = words_of(render(HOME_FIRST)[1])
    for row in HOME_FIRST["annual_summary"]["rows"]:
        for value in row["values"]:
            assert value in words


@pytest.mark.parametrize("columns", range(1, 7))
@pytest.mark.parametrize("width", [176, 212, 248, 323, 515])    # rail (min, max), statement, page 1 column, full
@pytest.mark.parametrize("value", ["13.5", "1,27,127", "12,71,270.5", "(1,71,848.2)"])
def test_no_figure_is_wider_than_its_column(columns, width, value):
    table = [["Y.E March"] + [f"FY{20 + i}A" for i in range(columns)],
             ["Disbursements during the year"] + [value] * columns]
    preferred = [width * 0.35] + [width * 0.65 / columns] * columns
    widths, size, pad = fit_table(table, preferred, 6.2)
    assert sum(widths) == pytest.approx(width)
    for r, row in enumerate(table):
        for ci in range(1, columns + 1):
            assert stringWidth(row[ci], _cell_font(r, ci, row[ci], 1), size) + 2 * pad <= widths[ci]
    if columns <= 4 and width >= 212:
        assert round(size, 1) >= 5.2 and widths[0] >= 23      # still readable, with room for a label


def test_rail_widens_only_for_figures_that_need_it():
    assert _rail_width({}) == _rail_width(HOME_FIRST) == 176
    wide = {"columns": HOME_FIRST["annual_summary"]["columns"], "rows": [{"label": "AUM", "values": ["12,71,848.2"] * 4}]}
    assert _rail_width({"annual_summary": wide}) == 212


def test_table_that_already_fits_keeps_its_design():
    table = [["", "FY25", "FY26"], ["PAT", "3,820.7", "5,403.8"]]
    assert fit_table(table, [100, 74, 74], 6.0) == ([100, 74, 74], 6.0, 5)


def test_long_indian_numbers_in_every_statement():
    value = "1,71,848.2"
    block = {"columns": ["FY24", "FY25", "FY26", "Q1FY27", "Q2FY27"],
             "rows": [{"label": "Property, plant and equipment (net)", "values": [value] * 5}]}
    data = {"company": {"name": "X"}, "financial_statements": {
        key: block for key in ("profit_loss", "balance_sheet", "cashflow", "ratios")}}
    assert words_of(render(data, page=2)[1]).count(value) == 20


# ------------------------------------------------------------------- masthead

@pytest.mark.parametrize("name", [
    "ICICI Bank",
    "Home First Finance Company India Limited",
    "The Great Eastern Shipping and Offshore Drilling Company of India Limited, Consolidated Results Review",
    "Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft",
    "X " * 200,
])
@pytest.mark.parametrize("rating", [None, "ACCUMULATE"])
def test_company_name_never_reaches_the_rating_pill(name, rating):
    page, words, drawings = render({"company": {"name": name, "rating": rating, "sector": "Shipping"}})
    label = (rating or "NOT RATED").split()[0]
    pill = next(d["rect"] for d in drawings if d["fill"] and any(
        w[4] == label and d["rect"].contains(fitz.Rect(w[:4])) for w in words) and d["rect"].width < 200)
    title = [s["bbox"] for b in page["blocks"] for line in b.get("lines", []) for s in line["spans"]
             if s["font"].endswith("Sans-Bold") and 40 < s["bbox"][1] < 130]
    sector = next(w for w in words if w[4] == "Sector")
    assert title
    for box in title:
        assert box[2] <= pill.x0 - 8
        assert box[3] <= sector[3]                  # and the sector line moves down with it


def test_name_shrinks_before_it_wraps():
    assert fit_name("ICICI Bank", 415) == (22, ["ICICI Bank"])
    size, lines = fit_name("Home First Finance Company India Limited", 415)
    assert 15 < size < 22 and len(lines) == 1
    size, lines = fit_name("The Great Eastern Shipping and Offshore Drilling Company of India Limited", 415)
    assert size == 15 and len(lines) == 2


# --------------------------------------------------------------- company data

def test_company_data_rows_clear_the_heading_rule():
    _, words, drawings = render({"company": {"name": "X"}, "company_data": {"market_cap": "Rs. 1,200 Cr"}})
    heading = next(w for w in words if w[4] == "COMPANY")
    rule = min(d["rect"].y0 for d in drawings if d["rect"].height < 1 and d["rect"].y0 > heading[3] - 2)
    assert next(w for w in words if w[4] == "Market")[1] >= rule


def test_company_data_heading_needs_company_data():
    assert "COMPANY" not in words_of(render({"company": {"name": "X"}, "company_data": {}})[1])


# ---------------------------------------------------------- data verification

def _flagged(n, status="not in source"):
    return [{"check": f"Quarterly: Revenue, Q{i}", "reported": "1", "computed": "—", "status": status} for i in range(n)]


def test_verification_text_covers_both_kinds_of_check():
    text = _verification_summary({"total": 27, "figures_checked": 142, "figures_removed": 6, "counts": {
        "not in source": 5, "wrong line item": 2, "ok": 15, "corrected": 3, "dropped": 2}})
    assert text.startswith("142 figures in this report were looked up in the source document. 6 were not there")
    assert "20 growth rates, margins and returns were recomputed" in text
    assert "15 consistent, 3 corrected, 2 dropped" in text
    assert "0 " not in text.replace("20 ", "")      # nothing to say about statuses that did not occur


def test_verification_text_without_a_source():
    text = _verification_summary({"total": 4, "counts": {"ok": 4}})
    assert text.startswith("4 growth rates") and "looked up" not in text


def test_removed_figures_are_listed_before_corrections():
    from pdf_template import draw_page3
    drawn = io.BytesIO()
    c = canvas.Canvas(drawn, pagesize=A4)
    draw_page3(c, {"validation": {"total": 3, "counts": {}, "flagged": _flagged(1, "corrected") + _flagged(1, "mismatch")
                                  + [{**_flagged(1)[0], "check": "Key highlight 2"}]}})
    c.showPage()
    c.save()
    with fitz.open(stream=drawn.getvalue(), filetype="pdf") as doc:
        text = doc[0].get_text()
    assert text.index("Key highlight 2") < text.index("MISMATCH") < text.index("CORRECTED")


def test_long_list_of_removed_figures_fits_the_page():
    from pdf_template import draw_page3
    drawn = io.BytesIO()
    c = canvas.Canvas(drawn, pagesize=A4)
    draw_page3(c, {"validation": {"total": 90, "counts": {"not in source": 90}, "flagged": _flagged(90)}})
    c.showPage()
    c.save()
    with fitz.open(stream=drawn.getvalue(), filetype="pdf") as doc:
        words = doc[0].get_text("words")
        text = doc[0].get_text()
    listed = text.count("NOT IN SOURCE")
    assert listed >= 20
    assert f"+ {90 - listed} more not listed here" in text
    disclaimer = next(w for w in words if w[4] == "filings.")
    assert disclaimer[3] < next(w for w in words if w[4] == "INSIGHT" and w[1] > 700)[1]


# --------------------------------------------------------------------- charts

class _Recorder(canvas.Canvas):
    """Remembers bars, line segments and percentage labels."""

    def __init__(self):
        super().__init__(io.BytesIO(), pagesize=A4)
        self.bars, self.segments, self.labels = [], [], []

    def rect(self, x, y, w, h, **kw):
        if h > 20:
            self.bars.append((x, x + w, y + h))
        super().rect(x, y, w, h, **kw)

    def line(self, x1, y1, x2, y2):
        if self._strokeColorObj == ORANGE and x2 - x1 > 10:
            self.segments.append((x1, x2))
        super().line(x1, y1, x2, y2)

    def drawCentredString(self, x, y, text, *a, **k):
        if text.endswith("%"):
            self.labels.append((x, y, text))
        super().drawCentredString(x, y, text, *a, **k)


def _pat_chart(margins):
    c = _Recorder()
    panel = build_all_charts({"quarter_labels": ["Q2FY26", "Q3FY26", "Q4FY26", "Q1FY27", "Q2FY27"],
                              "pat": [1318.5, 1402, 1494, 1598.5, 1701.9], "pat_margin_pct": margins})["pat"]
    draw_panel(c, panel, 60, 500, 240, 150)
    return c


def test_margin_labels_sit_clear_of_the_bars():
    c = _pat_chart([27.5, 28.0, 28.4, 29.6, 30.0])
    assert [text for _, _, text in c.labels] == ["27.5%", "28.0%", "28.4%", "29.6%", "30.0%"]
    for x, y, _ in c.labels:
        assert y > next(top for x0, x1, top in c.bars if x0 <= x <= x1)


def test_margin_line_breaks_where_points_were_dropped():
    assert len(_pat_chart([27.5, 28.0, 28.4, 29.6, 30.0]).segments) == 4
    assert len(_pat_chart([27.5, None, None, 29.6, 30.0]).segments) == 1


def test_bank_chart_uses_the_name_the_source_gives():
    out = build_all_charts({"quarter_labels": ["Q1", "Q2"], "revenue": [200.5, 215.3], "revenue_growth_pct": [None, 7.4],
                            "revenue_label": "Net interest income"})
    assert (out["revenue"]["title"], out["revenue"]["bar_label"]) == ("Net interest income", "Net interest income")
