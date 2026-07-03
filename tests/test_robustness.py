"""Robustness / adversarial-input tests.

The extractor's output is an LLM's JSON — it can be malformed in ways the schema
doesn't strictly forbid (wrong types, mismatched list lengths, special chars,
nulls where numbers are expected). `validate_and_derive` + `build_pdf` must
degrade gracefully (render a PDF or skip a section) rather than raise, so a
single odd field never turns into an HTTP 500.
"""
import pytest

from validator import validate_and_derive
from pdf_template import build_pdf


def _render(data):
    pdf = build_pdf(validate_and_derive(data))
    assert pdf[:5] == b"%PDF-"
    return pdf


def test_all_nulls():
    _render({
        "company": {"name": None, "rating": None, "target_price": None, "cmp": None},
        "summary_bullets": None,
        "quarterly_financials": None,
        "charts": None,
    })


def test_wrong_types_where_dicts_expected():
    # company/charts as the wrong type shouldn't crash the renderer.
    _render({"company": "not a dict", "charts": [], "company_data": "x",
             "shareholding": 5, "price_performance": None})


def test_mismatched_chart_lengths():
    _render({"company": {"name": "X"}, "charts": {
        "quarter_labels": ["Q1", "Q2"],
        "revenue": [1, 2, 3, 4, 5, 6],
        "revenue_growth_pct": [1],
        "ebitda": [],
        "pat": [10, 20, 30],
        "segment_labels": ["A", "B", "C"],
        "segment_values": [50, 50],  # shorter than labels
    }})


def test_special_and_unicode_chars_everywhere():
    _render({
        "company": {"name": "R&D <Corp> & Co", "sector": "IT & ITES",
                    "headline": "P/E < 15x & EV/EBITDA > 8x",
                    "description": "A & B < C > D", "currency_unit": "Rs. <cr>"},
        "summary_bullets": ["a & b", "c < d", "e > f", "ünîcødé ₹100"],
        "key_highlights": ["margins & returns", "<risk>"],
        "outlook_valuation": "Trades < peers & below its 5-yr avg.",
        "quarterly_financials": {"columns": ["Q2FY26 & YoY"], "rows": [
            {"label": "Sales & other", "values": ["1,234 <e>"]}]},
    })


def test_numbers_as_strings_and_weird_values():
    _render({"company": {"name": "X", "target_price": "1,200", "cmp": "abc",
                         "return_pct": None},
             "quarterly_financials": {"columns": ["Q2FY26", "YoY (%)"], "rows": [
                 {"label": "Sales", "values": ["NA", "-"]},
                 {"label": "EBITDA Margin (%)", "values": [None]}]}})


def test_deeply_empty_sections():
    _render({"company": {"name": "X"},
             "financial_statements": {"profit_loss": {"columns": [], "rows": []},
                                      "balance_sheet": {}, "cashflow": None},
             "estimate_changes": {"available": True, "columns": [], "rows": []},
             "valuation_multiples": {"columns": [], "rows": []},
             "peer_comparison": {"rows": []}})


def test_huge_lists_are_truncated_not_crashed():
    _render({"company": {"name": "X"},
             "summary_bullets": [f"bullet {i}" for i in range(200)],
             "key_highlights": [f"hl {i}" for i in range(200)],
             "investment_positives": [f"p {i}" for i in range(50)],
             "investment_risks": [f"r {i}" for i in range(50)]})


@pytest.mark.parametrize("rating", ["BUY", "buy", "Hold", "SELL", "unknown", "", None, 123])
def test_various_ratings(rating):
    _render({"company": {"name": "X", "rating": rating, "target_price": 100, "cmp": 90}})
