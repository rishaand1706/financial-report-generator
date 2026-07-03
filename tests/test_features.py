"""Tests for the page-4 optional sections (positives/risks, valuation
multiples, peer comparison) and their graceful-degradation behaviour."""
import copy

import fitz  # PyMuPDF, already a runtime dep

from validator import validate_and_derive
from pdf_template import build_pdf, page4_has_content, peer_table_data


def _page_count(pdf_bytes):
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return doc.page_count
    finally:
        doc.close()


def test_fixtures_have_no_page4(report_data):
    # The shipped fixtures predate these fields, so page 4 must be skipped.
    assert page4_has_content(report_data) is False
    assert _page_count(build_pdf(validate_and_derive(report_data))) == 3


def test_page4_added_when_sections_present(icici_data):
    d = validate_and_derive(icici_data)
    d["investment_positives"] = ["Strong franchise", "Improving asset quality"]
    d["investment_risks"] = ["NIM compression"]
    assert page4_has_content(d) is True
    assert _page_count(build_pdf(d)) == 4


def test_valuation_multiples_trigger_page4(icici_data):
    d = validate_and_derive(icici_data)
    d["valuation_multiples"] = {
        "columns": ["FY24A", "FY25E"],
        "rows": [{"label": "P/E (x)", "values": ["18.2", "16.1"]}],
    }
    assert page4_has_content(d) is True
    assert _page_count(build_pdf(d)) == 4


def test_empty_valuation_multiples_do_not_trigger_page4(icici_data):
    d = validate_and_derive(icici_data)
    d["valuation_multiples"] = {
        "columns": ["FY24A", "FY25E"],
        "rows": [{"label": "P/E (x)", "values": [None, None]}],  # all blank
    }
    assert page4_has_content(d) is False


def test_peer_comparison_triggers_page4(icici_data):
    d = validate_and_derive(icici_data)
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
