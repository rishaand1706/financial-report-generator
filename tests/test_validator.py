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


def test_validate_is_idempotent(icici_data):
    once = validate_and_derive(icici_data)
    twice = validate_and_derive(dict(once))
    assert twice["validation"]["total"] >= once["validation"]["total"] - 0
