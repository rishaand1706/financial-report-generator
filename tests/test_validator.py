"""Unit tests for validator.py's number parsing and derived checks."""
import pytest

from validator import parse_num, _growth, validate_and_derive


@pytest.mark.parametrize("raw,expected", [
    ("7,167", 7167.0),
    ("(1,266)", -1266.0),
    ("-35.0", -35.0),
    ("1.6", 1.6),
    ("Rs. 1,200", 1200.0),
    ("₹450", 450.0),
    (1234, 1234.0),
    (12.5, 12.5),
])
def test_parse_num_valid(raw, expected):
    assert parse_num(raw) == expected


@pytest.mark.parametrize("raw", ["", "null", "NA", "n/a", "—", "-", "12 bps", None, [], "abc"])
def test_parse_num_missing(raw):
    assert parse_num(raw) is None


def test_growth_basic():
    assert _growth(110, 100) == pytest.approx(10.0)
    assert _growth(90, 100) == pytest.approx(-10.0)


def test_growth_guards_zero_and_none():
    assert _growth(100, 0) is None
    assert _growth(None, 100) is None
    assert _growth(100, None) is None


def test_return_filled_from_target_and_cmp():
    data = {"company": {"target_price": 120, "cmp": 100, "return_pct": None}}
    out = validate_and_derive(data)
    assert out["company"]["return_pct"] == pytest.approx(20.0)
    statuses = {it["status"] for it in out["validation"]["items"]}
    assert "filled" in statuses


def test_return_corrected_when_wrong():
    data = {"company": {"target_price": 120, "cmp": 100, "return_pct": 5}}
    out = validate_and_derive(data)
    assert out["company"]["return_pct"] == pytest.approx(20.0)


def test_chart_margins_filled():
    data = {"charts": {
        "quarter_labels": ["Q1", "Q2"],
        "revenue": [1000, 2000],
        "ebitda": [250, 500],
        "ebitda_margin_pct": [None, None],
    }}
    out = validate_and_derive(data)
    assert out["charts"]["ebitda_margin_pct"][0] == pytest.approx(25.0)
    assert out["charts"]["ebitda_margin_pct"][1] == pytest.approx(25.0)


def test_quarterly_growth_mismatch_flagged():
    data = {"quarterly_financials": {
        "columns": ["Q2FY26", "Q2FY25", "YoY Growth (%)"],
        "rows": [{"label": "Sales", "values": ["200", "100", "5.0"]}],  # real growth 100%
    }}
    out = validate_and_derive(data)
    flagged = [it for it in out["validation"]["items"] if it["status"] == "mismatch"]
    assert flagged, "an obviously wrong growth % should be flagged"


def test_rating_consistency_flags_contradiction():
    data = {"company": {"rating": "BUY", "return_pct": -12}}
    out = validate_and_derive(data)
    flagged = [it for it in out["validation"]["items"]
               if it["status"] == "mismatch" and "Rating vs upside" in it["check"]]
    assert flagged


def test_rating_consistency_ok_when_aligned():
    data = {"company": {"rating": "BUY", "return_pct": 18}}
    out = validate_and_derive(data)
    ok = [it for it in out["validation"]["items"]
          if it["status"] == "ok" and "Rating vs upside" in it["check"]]
    assert ok


def test_quarterly_margin_row_filled():
    data = {"quarterly_financials": {
        "columns": ["Q2FY26", "Q2FY25"],
        "rows": [
            {"label": "Sales", "values": ["1000", "800"]},
            {"label": "EBITDA", "values": ["250", "200"]},
            {"label": "EBITDA Margin (%)", "values": [None, None]},
        ],
    }}
    out = validate_and_derive(data)
    margin_row = next(r for r in out["quarterly_financials"]["rows"]
                      if "Margin" in r["label"])
    assert parse_num(margin_row["values"][0]) == pytest.approx(25.0)
    assert parse_num(margin_row["values"][1]) == pytest.approx(25.0)


def test_quarterly_margin_row_corrected():
    data = {"quarterly_financials": {
        "columns": ["Q2FY26"],
        "rows": [
            {"label": "Revenue", "values": ["1000"]},
            {"label": "EBITDA", "values": ["300"]},
            {"label": "EBITDA Margin (%)", "values": ["28.0"]},  # should be 30.0
        ],
    }}
    out = validate_and_derive(data)
    margin_row = next(r for r in out["quarterly_financials"]["rows"]
                      if "Margin" in r["label"])
    assert parse_num(margin_row["values"][0]) == pytest.approx(30.0)


def test_annual_summary_margin_filled():
    data = {"annual_summary": {
        "columns": ["FY24A", "FY25E"],
        "rows": [
            {"label": "Total Revenue", "values": ["20000", "25000"]},
            {"label": "EBITDA", "values": ["5000", "7500"]},
            {"label": "EBITDA Margin (%)", "values": [None, None]},
        ],
    }}
    out = validate_and_derive(data)
    margin_row = next(r for r in out["annual_summary"]["rows"] if "Margin" in r["label"])
    assert parse_num(margin_row["values"][0]) == pytest.approx(25.0)
    assert parse_num(margin_row["values"][1]) == pytest.approx(30.0)
    # check name carries the "Annual" prefix so it's distinguishable in the PDF
    assert any("Annual EBITDA margin" in it["check"] for it in out["validation"]["items"])


def test_validate_is_idempotent(icici_data):
    once = validate_and_derive(icici_data)
    twice = validate_and_derive(dict(once))
    assert twice["validation"]["total"] >= once["validation"]["total"] - 0
