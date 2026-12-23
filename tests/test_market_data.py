"""Unit tests for market_data — formatting helpers and the offline gate.
Network calls are never made here (MARKET_DATA=0 is set in conftest)."""
import market_data as m


def test_indian_group():
    assert m._indian_group(0) == "0"
    assert m._indian_group(123) == "123"
    assert m._indian_group(1234) == "1,234"
    assert m._indian_group(1234567) == "12,34,567"       # Indian lakh grouping
    assert m._indian_group(10201384) == "1,02,01,384"


def test_inr_crore():
    # 1.02e13 rupees -> ~10.2 lakh crore
    assert m._inr_crore(1.02e13).startswith("₹")
    assert "cr" in m._inr_crore(1.02e13)


def test_raw_helper():
    assert m._raw({"raw": 42.5}) == 42.5
    assert m._raw(7) == 7
    assert m._raw({"fmt": "x"}) is None
    assert m._raw(None) is None


def test_enrich_is_gated_off(monkeypatch):
    # With MARKET_DATA=0 (conftest), enrich must be a no-op and never touch net.
    monkeypatch.setenv("MARKET_DATA", "0")
    called = {"net": False}
    monkeypatch.setattr(m, "fetch_market_data",
                        lambda *a, **k: called.__setitem__("net", True) or {})
    data = {"company": {"name": "ICICI Bank"}, "company_data": {}}
    out = m.enrich(data)
    assert out is data
    assert called["net"] is False


def test_enrich_fills_only_blanks(monkeypatch):
    monkeypatch.setenv("MARKET_DATA", "1")
    monkeypatch.setattr(m, "fetch_market_data", lambda *a, **k: {
        "ticker": "ICICIBANK.NS", "cmp": 1420.0,
        "market_cap": "₹10,20,000 cr", "beta": "0.23"})
    data = {"company": {"name": "ICICI Bank", "cmp": None},
            "company_data": {"market_cap": "—", "beta": "0.99"}}  # beta already set
    m.enrich(data)
    assert data["company_data"]["market_cap"] == "₹10,20,000 cr"   # blank filled
    assert data["company_data"]["beta"] == "0.99"                  # existing kept
    assert data["company"]["cmp"] == 1420.0
    assert data["company"]["market_data_source"] == "Yahoo Finance"


def test_search_spells_out_ltd(monkeypatch):
    asked = []
    monkeypatch.setattr(m, "_get_json", lambda url, opener=None: asked.append(url) or {
        "quotes": [{"symbol": "HOMEFIRST.BO"}, {"symbol": "HOMEFIRST.NS"}]})
    assert m.resolve_ticker("Home First Finance Company India Ltd.") == "HOMEFIRST.NS"
    assert "India%20Limited&" in asked[0]
