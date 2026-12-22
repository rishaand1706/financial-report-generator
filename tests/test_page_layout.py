"""Layout-aware reading: figures stay with their labels.

The pages are drawn with ReportLab the way the real decks draw them, then read
back through ``read_document``, so pypdf's layout mode is part of the test.
"""
import re

import pytest
from pypdf import PageObject, PdfReader
from reportlab.pdfgen import canvas

import extractor
from extractor import _mend_numbers, _page_text, read_document
from page_layout import COLUMN_GAP, compact_page


@pytest.fixture
def pdf(tmp_path):
    """``pdf(draw, ...)`` makes a slide-sized PDF, one page per drawing function."""
    def make(*pages):
        path = str(tmp_path / "deck.pdf")
        c = canvas.Canvas(path, pagesize=(960, 540))
        for draw in pages:
            c.setFont("Helvetica", 11)
            draw(c)
            c.showPage()
        c.save()
        return path
    return make


def _row(c, y, label, values, xs):
    c.drawString(40, y, label)
    for x, value in zip(xs, values):
        c.drawRightString(x, y, value)


def _lines(path):
    return read_document(path).split("\n")


# --------------------------------------------------------------------- tables

XS = [330, 410, 490, 570, 650, 740, 820, 900]


def _two_block_table(c):
    """Home First p41: a quarterly block and an annual block, drawn one after the
    other, so the content stream has all the annual numbers after the labels."""
    c.drawString(40, 500, "Quarterly and Annual Profit and Loss Statement")
    rows = [("Total income", ["5,670.4", "5,398.4", "4,790.5", "5.0%", "18.4%"], ["19,227.2", "15,392.0", "24.9%"]),
            ("Net interest income", ["2,460.8", "2,315.4", "1,865.7", "6.3%", "31.9%"], ["7,838.1", "5,667.9", "38.3%"]),
            ("Profit after tax", ["1,701.9", "1,598.5", "1,318.5", "6.5%", "29.1%"], ["5,403.8", "3,820.7", "41.4%"])]
    _row(c, 470, "Particulars (in Rs. Mn)", ["Q2FY27", "Q1FY27", "Q2FY26", "QoQ", "YoY"], XS)
    for i, (label, quarterly, _) in enumerate(rows):
        _row(c, 445 - 22 * i, label, quarterly, XS)
    for x, name in zip(XS[5:], ["FY26", "FY25", "YoY"]):
        c.drawRightString(x, 470, name)
    for i, (_, _, annual) in enumerate(rows):
        for x, value in zip(XS[5:], annual):
            c.drawRightString(x, 445 - 22 * i, value)


def test_two_block_table_keeps_annual_figures_on_their_row(pdf):
    path = pdf(_two_block_table)
    plain = PdfReader(path).pages[0].extract_text()
    assert not re.search(r"Profit after tax.*5,403\.8", plain)      # what plain extraction loses
    lines = _lines(path)
    assert "Particulars (in Rs. Mn)   Q2FY27   Q1FY27   Q2FY26   QoQ   YoY   FY26   FY25   YoY" in lines
    assert "Profit after tax   1,701.9   1,598.5   1,318.5   6.5%   29.1%   5,403.8   3,820.7   41.4%" in lines
    assert "Total income   5,670.4   5,398.4   4,790.5   5.0%   18.4%   19,227.2   15,392.0   24.9%" in lines


def test_kpi_tiles_keep_each_value_under_its_label(pdf):
    def tiles(c):
        """Home First p3: labels drawn first, values later and in another order."""
        labels = ["Assets Under Management (AUM)", "Disbursement", "Gross Stage 3 / POS (GNPA)"]
        for x, label in zip((60, 380, 660), labels):
            c.drawString(x, 420, label)
        c.setFont("Helvetica-Bold", 20)
        for x, value in ((660, "1.7%"), (60, "Rs. 1,80,098 Mn"), (380, "Rs. 17,048 Mn")):
            c.drawString(x, 385, value)

    lines = _lines(pdf(tiles))
    at = lines.index("Assets Under Management (AUM)   Disbursement   Gross Stage 3 / POS (GNPA)")
    assert lines[at + 1] == "Rs. 1,80,098 Mn   Rs. 17,048 Mn   1.7%"


def test_year_printed_under_its_quarter_is_joined(pdf):
    def statement(c):
        """ICICI p8: "Q2-" over "2025"."""
        _row(c, 480, "(Rs. billion)", ["FY2025", "Q2-", "H1-", "Q2-", "Q2-o-Q2"], XS)
        _row(c, 466, "", ["", "2025", "2025", "2026", "(%)"], XS)
        _row(c, 440, "Net interest income", ["811.65", "200.48", "396.01", "215.29", "7.4%"], XS)

    lines = _lines(pdf(statement))
    assert "(Rs. billion)   FY2025   Q2-2025   H1-2025   Q2-2026   Q2-o-Q2" in lines


def test_dates_over_years_are_joined():
    grid = ("Particulars          Sep 30,    Jun 30,    Sep 30,\n"
            "                       2024       2025       2025\n"
            "Advances           12,772.40  13,641.57  14,084.56")
    assert compact_page(grid).split("\n")[0] == "Particulars   Sep 30, 2024   Jun 30, 2025   Sep 30, 2025"


def test_quarters_over_one_shared_year_are_left_alone():
    grid = "      Q1-        Q2-        Q3-\n                 2025\n      1.1        2.2        3.3"
    assert "Q2-2025" not in compact_page(grid)


# ----------------------------------------------------------- footnote marks

def test_note_marks_that_ran_into_numbers_are_detached():
    """ICICI p10: "4.27²" is drawn as "4.27" and a small "2", and reads as 4.272."""
    grid = ("Net interest margin          4.32      4.272      4.31      4.342      4.302\n"
            "Cost of deposits             4.91      4.88       4.87      4.85       4.64\n"
            "2. Excludes interest on income tax refund")
    lines = compact_page(grid).split("\n")
    assert lines[0] == "Net interest margin   4.32   4.27²   4.31   4.34²   4.30²"
    assert lines[1] == "Cost of deposits   4.91   4.88   4.87   4.85   4.64"


def test_numbers_are_left_alone_without_a_matching_note():
    row = "Gross margin          12.5      12.25      13.7      14.1"
    assert compact_page(row + "\n1. Includes other income") == row.replace(" " * 10, COLUMN_GAP).replace(" " * 6, COLUMN_GAP) \
        + "\n1. Includes other income"
    assert "4.272" in compact_page("NIM       4.32      4.272      4.31\nNo notes here")


def test_loose_note_mark_joins_its_label():
    assert compact_page("Gross NPA      (3)      1.6%      1.7%") == "Gross NPA (3)   1.6%   1.7%"
    # In a row of whole numbers "(4)" is a value: minus four.
    assert compact_page("Deferred tax      (4)      (92)      61") == "Deferred tax   (4)   (92)   61"


# --------------------------------------------------------------------- charts

def _bars(c, labels, values, x0=80, base=100, top=300):
    """A bar chart: each value floats over its own bar."""
    peak = max(values)
    for i, (label, value) in enumerate(zip(labels, values)):
        x, height = x0 + 70 * i, (top - base) * value / peak
        c.rect(x - 15, base, 30, height)
        c.drawCentredString(x, base + height + 6, f"{value:,}")
        c.drawCentredString(x, base - 16, label)


def test_chart_values_are_attached_to_their_axis_labels(pdf):
    """Home First p27. Once the gaps are squeezed, nothing else ties 54,236 to FY26."""
    path = pdf(lambda c: _bars(c, ["FY22", "FY23", "FY24", "FY25", "FY26"], [20305, 30129, 39634, 48053, 54236]))
    assert "FY22: 20,305   FY23: 30,129   FY24: 39,634   FY25: 48,053   FY26: 54,236" in _lines(path)


def test_charts_side_by_side_stay_apart(pdf):
    def two(c):
        _bars(c, ["FY24", "FY25", "FY26"], [3057, 3821, 5404])
        _bars(c, ["Q2FY26", "Q1FY27", "Q2FY27"], [1318, 1599, 1702], x0=560)
    lines = _lines(pdf(two))
    assert "FY24: 3,057   FY25: 3,821   FY26: 5,404" in lines
    assert "Q2FY26: 1,318   Q1FY27: 1,599   Q2FY27: 1,702" in lines


def test_several_series_are_listed_from_the_top_down():
    grid = ("        3.7%      2.7%      2.8%\n"
            "        2.3%      1.6%      1.7%\n"
            "       Mar'22    Mar'23    Mar'24")
    assert compact_page(grid) == "Mar'22: 3.7%, 2.3%   Mar'23: 2.7%, 1.6%   Mar'24: 2.8%, 1.7%"


def test_table_header_is_not_taken_for_a_chart_axis():
    """LTTS p12: a second table right under the first. Its header must not collect
    the last row of the table above."""
    grid = ("                      Q2 FY25     Q1 FY26     Q2 FY26\n"
            "USD revenue            306.8       335.3       337.1\n"
            "                      Q2 FY25     Q1 FY26     Q2 FY26\n"
            "Mobility                34.6%       29.9%       29.0%")
    lines = compact_page(grid).split("\n")
    assert lines[1] == "USD revenue   306.8   335.3   337.1"
    assert lines[3] == "Mobility   34.6%   29.9%   29.0%"


# ------------------------------------------------------------------ fallbacks

def test_rotated_text_falls_back_to_plain_extraction(pdf):
    def rotated(c):
        c.drawString(60, 450, "Collection efficiency 98.7%")
        c.saveState()
        c.rotate(90)
        c.drawString(100, -300, "Q1FY20")
        c.restoreState()
    path = pdf(rotated)
    text = read_document(path)
    assert "Collection efficiency 98.7%" in text and "Q1FY20" in text     # layout mode drops the second


def test_empty_or_failing_layout_falls_back_to_plain_extraction(pdf, monkeypatch):
    page = PdfReader(pdf(lambda c: c.drawString(60, 450, "Revenue 5,361"))).pages[0]
    original = PageObject.extract_text

    def broken(outcome):
        def extract(self, *args, **kwargs):
            if kwargs.get("extraction_mode") == "layout":
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome
            return original(self, *args, **kwargs)
        return extract

    for outcome in ("  \n ", KeyError("font")):
        monkeypatch.setattr(PageObject, "extract_text", broken(outcome))
        assert "Revenue 5,361" in _page_text(page)


def test_letter_spaced_numbers_are_closed_up():
    """LTTS p6: layout mode spreads "$337.1 million" out; plain text has it whole."""
    grid = "Revenue   of   $   3   3   7. 1   million, 1,601 patents"
    mended = _mend_numbers(grid, "Revenue of $337.1 million, 1,601 patents")
    assert "337.1   million, 1,601 patents" in mended
    assert len(mended) == len(grid)                 # later columns must not move
    assert _mend_numbers("Q3   3 7.   1", "nothing to go by") == "Q3   3 7.   1"


def test_pypdf_warnings_do_not_reach_the_log(pdf, caplog):
    def rotated(c):
        c.rotate(90)
        c.drawString(100, -300, "Sideways")
    read_document(pdf(rotated))
    assert not [r for r in caplog.records if r.name.startswith("extractor")]


# ----------------------------------------------------- text read by the browser

def test_browser_text_gets_the_same_clean_up(pdf, tmp_path):
    """static/index.html sends large PDFs as a .txt of page grids."""
    path = pdf(_two_block_table, lambda c: _bars(c, ["FY24", "FY25", "FY26"], [39634, 48053, 54236]))
    grids = [_page_text(page) for page in PdfReader(path).pages]
    sent = tmp_path / "deck.txt"
    sent.write_text("".join(f"--- page {i + 1} ---\n{grid}\n" for i, grid in enumerate(grids)), encoding="utf-8")
    assert read_document(str(sent)) == read_document(path)


def test_scanned_pdf_says_why_it_cannot_be_read(pdf):
    with pytest.raises(ValueError, match="scan"):
        read_document(pdf(lambda c: c.rect(100, 100, 200, 200)))


def test_page_markers_keep_their_numbers(pdf):
    text = read_document(pdf(lambda c: c.drawString(60, 450, "One 1"), lambda c: c.drawString(60, 450, "Two 2")))
    assert extractor._split_pages("\n" + text) == [(1, "One 1"), (2, "Two 2")]
