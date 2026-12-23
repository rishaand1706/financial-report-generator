"""Tests for the page-4 optional sections (positives/risks, valuation
multiples, peer comparison) and their graceful-degradation behaviour."""
import copy

import fitz  # PyMuPDF: test-only, pinned in requirements-dev.txt
import pytest

from validator import validate_and_derive
from pdf_template import build_pdf, generic_table_data, page4_has_content, peer_table_data


def _page_count(pdf_bytes):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return doc.page_count
    finally:
        doc.close()


def _without_page4(report):
    """The example report as it would be from a document that gives none of the optional sections."""
    return {**report, "investment_positives": [], "investment_risks": [], "valuation_multiples": None,
            "peer_comparison": None}


@pytest.fixture
def three_pages(icici_data):
    return _without_page4(icici_data)


def test_examples_have_page4(report_data):
    assert page4_has_content(report_data) is True
    assert _page_count(build_pdf(validate_and_derive(report_data))) == 4


def test_no_page4_without_its_sections(report_data):
    report = _without_page4(report_data)
    assert page4_has_content(report) is False
    assert _page_count(build_pdf(validate_and_derive(report))) == 3


def test_page4_added_when_sections_present(three_pages):
    d = validate_and_derive(three_pages)
    d["investment_positives"] = ["Strong franchise", "Improving asset quality"]
    d["investment_risks"] = ["NIM compression"]
    assert page4_has_content(d) is True
    assert _page_count(build_pdf(d)) == 4


def test_valuation_multiples_trigger_page4(three_pages):
    d = validate_and_derive(three_pages)
    d["valuation_multiples"] = {
        "columns": ["FY24A", "FY25E"],
        "rows": [{"label": "P/E (x)", "values": ["18.2", "16.1"]}],
    }
    assert page4_has_content(d) is True
    assert _page_count(build_pdf(d)) == 4


def test_empty_valuation_multiples_do_not_trigger_page4(three_pages):
    d = validate_and_derive(three_pages)
    d["valuation_multiples"] = {
        "columns": ["FY24A", "FY25E"],
        "rows": [{"label": "P/E (x)", "values": [None, None]}],  # all blank
    }
    assert page4_has_content(d) is False


def test_peer_comparison_triggers_page4(three_pages):
    d = validate_and_derive(three_pages)
    d["peer_comparison"] = {
        "columns": ["Company", "P/E (x)"],
        "rows": [{"values": ["ICICI Bank", "16.1"]}],
    }
    assert page4_has_content(d) is True
    assert _page_count(build_pdf(d)) == 4


def test_peer_table_nulls_render_as_dash():
    block = {"columns": ["Company", "P/E", "ROE"],
             "rows": [{"values": ["Peer A", None, "18"]}]}
    data = peer_table_data(block)
    assert data[0] == ["Company", "P/E", "ROE"]
    assert data[1] == ["Peer A", "—", "18"]


def test_peer_table_empty_returns_none():
    assert peer_table_data({"columns": ["Company"], "rows": []}) is None
    assert peer_table_data(None) is None


def test_peer_table_infers_columns_when_missing():
    block = {"rows": [{"values": ["ABC Corp", "100", "15.2"]}]}  # no "columns"
    data = peer_table_data(block)
    assert data is not None
    assert data[1] == ["ABC Corp", "100", "15.2"]  # cells not dropped


def test_peer_comparison_without_columns_renders(icici_data):
    d = validate_and_derive(icici_data)
    d["peer_comparison"] = {"rows": [{"values": ["ABC Corp", "100", "15.2"]}]}
    pdf = build_pdf(d)                    # must not crash
    assert pdf[:5] == b"%PDF-"
    assert _page_count(pdf) == 4


def test_special_chars_do_not_crash_pdf(icici_data):
    # '&' and '<' are XML metachars for ReportLab Paragraph — common in
    # financial text (R&D, AT&T, P/E < 15x). Must render, not crash.
    d = validate_and_derive(icici_data)
    d["company"]["headline"] = "R&D up; P/E < 15x & margins > 20%"
    d["company"]["description"] = "AT&T-style rollup <flagship>"
    d["summary_bullets"] = ["EBITDA & PAT up", "Debt < 1x", "R&D scaled"]
    d["key_highlights"] = ["Margins > 20% & rising"]
    d["outlook_valuation"] = "Trades < peers & below history"
    d["investment_positives"] = ["Cash flow & returns"]
    d["investment_risks"] = ["FX < forecast"]
    d["peer_comparison"] = {"columns": ["Company", "P/E"],
                            "rows": [{"values": ["A&B Ltd", "16"]}]}
    pdf = build_pdf(d)
    assert pdf[:5] == b"%PDF-"
    assert _page_count(pdf) == 4


def test_full_report_with_all_new_sections_renders(icici_data):
    d = validate_and_derive(copy.deepcopy(icici_data))
    d["investment_positives"] = ["A", "B"]
    d["investment_risks"] = ["C"]
    d["valuation_multiples"] = {"columns": ["FY24A"], "rows": [{"label": "P/E (x)", "values": ["18"]}]}
    d["peer_comparison"] = {"columns": ["Company", "P/E"],
                            "rows": [{"values": ["ICICI", "16"]}, {"values": ["HDFC", None]}]}
    pdf = build_pdf(d)
    assert pdf[:5] == b"%PDF-"
    assert _page_count(pdf) == 4


# ------------------------------------------------- empty row/column pruning

def test_generic_table_drops_all_dash_column():
    block = {"columns": ["FY25", "FY26"],
             "rows": [{"label": "NII", "values": ["811.65", None]},
                      {"label": "PAT", "values": ["472.27", None]}]}
    data = generic_table_data(block)
    assert data[0] == ["", "FY25"]          # FY26 column pruned
    assert data[1] == ["NII", "811.65"]


def test_generic_table_drops_all_dash_rows():
    block = {"columns": ["FY25", "FY26"],
             "rows": [{"label": "Price-to-Book Ratio", "values": [None, None]},
                      {"label": "Return on Equity", "values": ["17.9", "16.0"]}]}
    data = generic_table_data(block, first_col="Multiple")
    assert [r[0] for r in data] == ["Multiple", "Return on Equity"]


def test_generic_table_all_empty_returns_none():
    block = {"columns": ["FY25", "Q2FY26"],
             "rows": [{"label": "Operating Cashflow", "values": [None, None]},
                      {"label": "Investing Cashflow", "values": ["—", "n/a"]}]}
    assert generic_table_data(block) is None


def test_generic_table_full_table_unchanged():
    block = {"columns": ["Q2FY25", "Q2FY26"],
             "rows": [{"label": "NII", "values": ["200.48", "215.29"]},
                      {"label": "PAT", "values": ["117.46", "123.59"]}]}
    data = generic_table_data(block)
    assert len(data) == 3 and len(data[0]) == 3
