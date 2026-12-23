"""
market_data.py — Best-effort live market data for the Company Data / valuation
boxes, using only the Python standard library (no pandas/yfinance), so the
serverless bundle stays small.

Data source: Yahoo Finance public JSON endpoints. Everything here is wrapped in
timeouts and try/except and returns partial results — a market-data failure
must NEVER break report generation. Fields that can't be fetched stay absent and
the PDF renderer collapses them.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from typing import Optional

_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
_TIMEOUT = 8


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))


def _get_json(url: str, opener=None) -> Optional[dict]:
    try:
        op = opener or _opener()
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with op.open(req, timeout=_TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


# ------------------------------------------------------------------ Indian fmt

def _inr_crore(rupees: float) -> str:
    """1.019e13 rupees -> '₹10,19,017 cr' (Indian grouping, crore unit)."""
    cr = rupees / 1e7
    if cr >= 100000:
        return f"₹{_indian_group(round(cr)):} cr"
    return f"₹{_indian_group(round(cr))} cr"


def _indian_group(n: float) -> str:
    """12345678 -> '1,23,45,678' (Indian lakh/crore digit grouping)."""
    s = f"{int(round(n))}"
    neg = s.startswith("-")
    s = s.lstrip("-")
    if len(s) <= 3:
        out = s
    else:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        out = ",".join(parts) + "," + tail
    return ("-" + out) if neg else out


def _raw(node) -> Optional[float]:
    if isinstance(node, dict):
        v = node.get("raw")
        return v if isinstance(v, (int, float)) else None
    return node if isinstance(node, (int, float)) else None


# ------------------------------------------------------------------- fetching

def resolve_ticker(name: str, nse_code: Optional[str] = None, opener=None) -> Optional[str]:
    """Return a Yahoo symbol (e.g. 'ICICIBANK.NS'). Prefer an explicit NSE code;
    otherwise search Yahoo by company name and pick the NSE (.NS) listing."""
    if nse_code and nse_code.strip() and nse_code.strip() not in ("—", "-"):
        return f"{nse_code.strip().upper()}.NS"
    # The search finds "Home First Finance Company India Limited" but nothing for "... Ltd."
    q = urllib.parse.quote(re.sub(r"\bLtd\b\.?", "Limited", name, flags=re.I))
    data = _get_json(f"https://query1.finance.yahoo.com/v1/finance/search?q={q}&quotesCount=6", opener)
    if not data:
        return None
    quotes = data.get("quotes") or []
    for suffix in (".NS", ".BO"):
        for it in quotes:
            sym = it.get("symbol", "")
            if sym.endswith(suffix):
                return sym
    return None


def _crumb(opener) -> Optional[str]:
    # Seed Yahoo's consent cookie (fc.yahoo.com 404s but still sets the cookie
    # the crumb endpoint requires).
    try:
        opener.open(urllib.request.Request("https://fc.yahoo.com", headers={"User-Agent": _UA}),
                    timeout=_TIMEOUT)
    except Exception:
        pass
    try:
        req = urllib.request.Request("https://query1.finance.yahoo.com/v1/test/getcrumb",
                                     headers={"User-Agent": _UA})
        with opener.open(req, timeout=_TIMEOUT) as r:
            crumb = r.read().decode("utf-8", "replace").strip()
        return crumb or None
    except Exception:
        return None


def fetch_market_data(name: str, nse_code: Optional[str] = None) -> dict:
    """Return {company_data fields, cmp, price_meta} — best effort, may be partial
    or empty. Never raises."""
    op = _opener()
    ticker = resolve_ticker(name, nse_code, op)
    if not ticker:
        return {}

    out: dict = {"ticker": ticker}
    # chart endpoint: price + 52-week, no auth
    chart = _get_json(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}"
        f"?range=1d&interval=1d", op)
    meta = (((chart or {}).get("chart") or {}).get("result") or [{}])[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    hi, lo = meta.get("fiftyTwoWeekHigh"), meta.get("fiftyTwoWeekLow")
    vol = meta.get("regularMarketVolume")
    if isinstance(price, (int, float)):
        out["cmp"] = round(float(price), 2)
    if isinstance(hi, (int, float)) and isinstance(lo, (int, float)):
        out["week52_high_low"] = f"₹{_indian_group(round(hi))} / ₹{_indian_group(round(lo))}"

    # quoteSummary: market cap, beta, dividend yield, shares (needs crumb)
    crumb = _crumb(op)
    if crumb:
        url = (f"https://query1.finance.yahoo.com/v10/finance/quoteSummary/"
               f"{urllib.parse.quote(ticker)}?modules=price,summaryDetail,defaultKeyStatistics"
               f"&crumb={urllib.parse.quote(crumb)}")
        qs = _get_json(url, op)
        res = (((qs or {}).get("quoteSummary") or {}).get("result") or [{}])[0]
        price_mod = res.get("price") or {}
        summ = res.get("summaryDetail") or {}
        keys = res.get("defaultKeyStatistics") or {}

        mcap = _raw(price_mod.get("marketCap"))
        if mcap:
            out["market_cap"] = _inr_crore(mcap)
        ev = _raw(keys.get("enterpriseValue"))
        if ev:
            out["enterprise_value"] = _inr_crore(ev)
        shares = _raw(keys.get("sharesOutstanding"))
        if shares:
            out["outstanding_shares"] = f"{shares / 1e7:,.1f} cr"
        flt = _raw(keys.get("floatShares"))
        if flt and shares:
            out["free_float_pct"] = f"{flt / shares * 100:.1f}%"
        dy = _raw(summ.get("dividendYield"))
        if dy is not None:
            out["dividend_yield_pct"] = f"{dy * 100:.2f}%"
        beta = _raw(summ.get("beta")) or _raw(keys.get("beta"))
        if beta is not None:
            out["beta"] = f"{beta:.2f}"
        avgvol = _raw(summ.get("averageVolume")) or vol
        if avgvol:
            out["avg_volume"] = _indian_group(round(avgvol))

    return out


_CD_KEYS = ("market_cap", "week52_high_low", "enterprise_value", "outstanding_shares",
            "free_float_pct", "dividend_yield_pct", "avg_volume", "beta")


def enrich(data: dict) -> dict:
    """Fill empty company_data / cmp fields on a report dict from live market
    data. Only fills blanks (never overwrites values the document provided).
    Adds data['company']['market_data_source'] = 'Yahoo Finance' when used.
    Set MARKET_DATA=0 to disable (e.g. offline, tests)."""
    if os.environ.get("MARKET_DATA", "1").strip().lower() in ("0", "false", "off", "no"):
        return data
    company = data.get("company") or {}
    name = (company.get("name") or "").strip()
    if not name:
        return data
    try:
        md = fetch_market_data(name, company.get("nse_code"))
    except Exception:
        md = {}
    if not md:
        return data

    cd = data.get("company_data") or {}
    _blank = lambda x: x is None or (isinstance(x, str) and x.strip() in ("", "—", "-"))
    for k in _CD_KEYS:
        if k in md and _blank(cd.get(k)):
            cd[k] = md[k]
    data["company_data"] = cd

    if md.get("cmp") is not None and _blank(company.get("cmp")):
        company["cmp"] = md["cmp"]
    if md.get("ticker") and _blank(company.get("nse_code")):
        company["nse_code"] = md["ticker"].split(".")[0]
    company["market_data_source"] = "Yahoo Finance"
    data["company"] = company
    return data
