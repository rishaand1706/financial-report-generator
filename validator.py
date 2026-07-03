"""
validator.py — Numeric verification layer.

The LLM extracts figures; this module doesn't trust its arithmetic. It:
  1. re-computes growth percentages in the quarterly table from the underlying
     value columns and flags rows that don't reconcile,
  2. computes derived metrics in code (implied return from target vs CMP,
     chart margin series from the raw revenue/EBITDA/PAT arrays), filling
     gaps and correcting small inconsistencies,
  3. records every check in data["validation"], which the PDF renders as a
     "Data Verification" section.

Statuses:
  ok         reported value reconciles with recomputation (within tolerance)
  filled     value was missing; computed in code from raw figures
  corrected  reported value replaced by the recomputed one
  mismatch   irreconcilable — left as reported, flagged in the PDF
  skipped    different basis suspected (e.g. bank NIM vs op-margin) — noted only
"""
import re

GROWTH_TOL_PP = 0.8      # tolerance for growth % checks (percentage points)
MARGIN_TOL_PP = 0.5      # tolerance for margin checks
BASIS_GUARD_PP = 15.0    # beyond this, assume a different metric basis; don't "correct"

_NUM_RE = re.compile(r"^-?\(?\s*-?[\d,]+(?:\.\d+)?\s*\)?%?$")


def parse_num(s):
    """'7,167' -> 7167.0, '(1,266)' -> -1266.0, '-35.0' -> -35.0; None if not a plain number."""
    if isinstance(s, (int, float)):
        return float(s)
    if not isinstance(s, str):
        return None
    t = s.strip().replace("₹", "").replace("Rs.", "").replace("Rs", "").strip()
    if not t or "bps" in t.lower() or t.lower() in ("null", "none", "na", "n/a", "—", "-"):
        return None
    if not _NUM_RE.match(t):
        return None
    neg = "(" in t
    t = t.strip("()%").replace(",", "").strip()
    try:
        val = float(t)
    except ValueError:
        return None
    return -abs(val) if neg else val


_DICT_FIELDS = ("company", "company_data", "shareholding", "price_performance",
                "quarterly_financials", "annual_summary", "estimate_changes",
                "charts", "financial_statements", "valuation_multiples",
                "peer_comparison")
_LIST_FIELDS = ("summary_bullets", "key_highlights", "investment_positives",
                "investment_risks")


def _normalize_shape(data: dict) -> dict:
    """Coerce top-level container fields to their expected type so a
    wrong-typed value from the LLM (e.g. a string where a dict is expected)
    can't crash the checks or the renderer. Mutates and returns ``data``."""
    if not isinstance(data, dict):
        return {}
    for k in _DICT_FIELDS:
        if k in data and not isinstance(data[k], dict):
            data[k] = {}
    for k in _LIST_FIELDS:
        if k in data and not isinstance(data[k], list):
            data[k] = []
    fs = data.get("financial_statements")
    if isinstance(fs, dict):
        for sk in ("profit_loss", "balance_sheet", "cashflow", "ratios"):
            if sk in fs and not isinstance(fs[sk], dict):
                fs[sk] = {}
    return data


def _growth(cur, prev):
    if cur is None or prev in (None, 0):
        return None
    return (cur / prev - 1.0) * 100.0


class Checks:
    def __init__(self):
        self.items = []

    def add(self, name, reported, computed, status):
        fmt = lambda x: "—" if x is None else (f"{x:,.1f}" if isinstance(x, float) else str(x))
        self.items.append({"check": name, "reported": fmt(reported),
                           "computed": fmt(computed), "status": status})

    def summary(self):
        counts = {}
        for it in self.items:
            counts[it["status"]] = counts.get(it["status"], 0) + 1
        return counts


# ------------------------------------------------- quarterly growth checks

def _check_quarterly(data, checks):
    q = data.get("quarterly_financials") or {}
    cols = [str(c) for c in (q.get("columns") or [])]
    rows = q.get("rows") or []
    growth_idx = [i for i, c in enumerate(cols) if re.search(r"yoy|qoq|growth|chg", c, re.I)]
    value_idx = [i for i in range(len(cols)) if i not in growth_idx]
    if not growth_idx or len(value_idx) < 2:
        return

    for row in rows:
        label = str(row.get("label") or "")
        if re.search(r"margin|\(%\)|ratio", label, re.I):
            continue  # margins move in bps; growth math doesn't apply
        vals = row.get("values") or []
        nums = {i: parse_num(vals[i]) if i < len(vals) else None for i in range(len(cols))}
        for gi in growth_idx:
            reported = nums.get(gi)
            if reported is None:
                continue
            # candidate (current, prior) pairs from the value columns, both orders
            cands = []
            for a in value_idx:
                for b in value_idx:
                    if a != b:
                        cands.append(_growth(nums.get(a), nums.get(b)))
            cands = [g for g in cands if g is not None]
            if not cands:
                continue
            best = min(cands, key=lambda g: abs(g - reported))
            name = f"{label} — {cols[gi]}"
            if abs(best - reported) <= max(GROWTH_TOL_PP, abs(reported) * 0.03):
                checks.add(name, reported, best, "ok")
            else:
                checks.add(name, reported, best, "mismatch")


# ------------------------------------------------- derived: implied return

def _check_return(data, checks):
    co = data.get("company") or {}
    tp, cmp_, rep = parse_num(co.get("target_price")), parse_num(co.get("cmp")), parse_num(co.get("return_pct"))
    if tp is None or cmp_ in (None, 0):
        return
    implied = _growth(tp, cmp_)
    if rep is None:
        co["return_pct"] = round(implied, 1)
        checks.add("Implied return (target vs CMP)", None, implied, "filled")
    elif abs(implied - rep) <= 1.0:
        checks.add("Implied return (target vs CMP)", rep, implied, "ok")
    else:
        co["return_pct"] = round(implied, 1)
        checks.add("Implied return (target vs CMP)", rep, implied, "corrected")


# ------------------------------------------------- quarterly margin rows

def _find_row(rows, *patterns):
    """Return the first row whose label matches any regex pattern."""
    for row in rows:
        label = str(row.get("label") or "")
        if any(re.search(p, label, re.I) for p in patterns):
            return row
    return None


def _row_num(row, idx):
    vals = (row or {}).get("values") or []
    return parse_num(vals[idx]) if idx < len(vals) else None


def _check_table_margins(block, checks, prefix=""):
    """Recompute EBITDA/PAT margin rows in a ``{columns, rows}`` table from the
    underlying Sales and EBITDA/PAT rows, for each value (non-growth) column.

    Works for both the quarterly table (which has YoY/QoQ growth columns) and
    the annual summary (which usually doesn't). ``prefix`` labels the check.
    """
    block = block or {}
    cols = [str(c) for c in (block.get("columns") or [])]
    rows = block.get("rows") or []
    if not cols or not rows:
        return
    growth_idx = {i for i, c in enumerate(cols) if re.search(r"yoy|qoq|growth|chg|change", c, re.I)}
    value_idx = [i for i in range(len(cols)) if i not in growth_idx]

    sales = _find_row(rows, r"\bsales\b", r"\brevenue\b", r"total income",
                      r"net interest income", r"\bnii\b")
    if sales is None:
        return

    for base_pat, margin_pat, disp in (
        (r"ebitda(?! margin)|operating profit", r"ebitda margin|operating margin", "EBITDA margin"),
        (r"(adj\.? )?pat(?! margin)|net profit|net income|profit after tax", r"(pat|net) margin", "PAT margin"),
    ):
        base = _find_row(rows, base_pat)
        margin = _find_row(rows, margin_pat)
        if base is None or margin is None:
            continue
        margin_vals = list(margin.get("values") or [])
        margin_vals += [None] * (len(cols) - len(margin_vals))
        changed = False
        for i in value_idx:
            s, b = _row_num(sales, i), _row_num(base, i)
            if s in (None, 0) or b is None:
                continue
            computed = b / s * 100.0
            reported = parse_num(margin_vals[i]) if i < len(margin_vals) else None
            name = f"{prefix}{disp} — {cols[i]}"
            if reported is None:
                margin_vals[i] = f"{computed:.1f}"
                changed = True
                checks.add(name, None, computed, "filled")
            elif abs(computed - reported) <= MARGIN_TOL_PP:
                checks.add(name, reported, computed, "ok")
            elif abs(computed - reported) >= BASIS_GUARD_PP:
                checks.add(name, reported, computed, "skipped")
            else:
                margin_vals[i] = f"{computed:.1f}"
                changed = True
                checks.add(name, reported, computed, "corrected")
        if changed:
            margin["values"] = margin_vals


# ------------------------------------------------- rating vs implied upside

_BULLISH = {"BUY", "ACCUMULATE"}
_BEARISH = {"REDUCE", "SELL"}


def _check_rating_consistency(data, checks):
    """Flag a rating that contradicts the implied upside (e.g. BUY with
    negative upside, or SELL with positive upside)."""
    co = data.get("company") or {}
    rating_raw = co.get("rating")
    rating = rating_raw.strip().upper() if isinstance(rating_raw, str) else ""
    ret = parse_num(co.get("return_pct"))
    if not rating or ret is None:
        return
    contradicts = (rating in _BULLISH and ret < -1.0) or (rating in _BEARISH and ret > 1.0)
    name = f"Rating vs upside ({rating})"
    if contradicts:
        checks.add(name, f"{rating} @ {ret:.1f}%", None, "mismatch")
    else:
        checks.add(name, f"{rating} @ {ret:.1f}%", None, "ok")


# ------------------------------------------------- derived: chart margins

def _check_chart_margins(data, checks):
    ch = data.get("charts") or {}
    labels = ch.get("quarter_labels") or []
    rev = ch.get("revenue") or []

    for base_key, margin_key, disp in (("ebitda", "ebitda_margin_pct", "EBITDA margin"),
                                       ("pat", "pat_margin_pct", "PAT margin")):
        base = ch.get(base_key) or []
        margins = list(ch.get(margin_key) or [])
        margins += [None] * (len(labels) - len(margins))
        changed = False
        for i in range(min(len(labels), len(rev), len(base))):
            r, b = parse_num(rev[i]), parse_num(base[i])
            if r in (None, 0) or b is None:
                continue
            computed = b / r * 100.0
            reported = parse_num(margins[i]) if i < len(margins) else None
            name = f"{disp} {labels[i]}"
            if reported is None:
                margins[i] = round(computed, 1)
                changed = True
                checks.add(name, None, computed, "filled")
            elif abs(computed - reported) <= MARGIN_TOL_PP:
                checks.add(name, reported, computed, "ok")
            elif abs(computed - reported) >= BASIS_GUARD_PP:
                # reported metric is probably on a different basis (e.g. NIM); leave it
                checks.add(name, reported, computed, "skipped")
            else:
                margins[i] = round(computed, 1)
                changed = True
                checks.add(name, reported, computed, "corrected")
        if changed:
            ch[margin_key] = margins


# ------------------------------------------------------------------ entry

def validate_and_derive(data: dict) -> dict:
    """Run all checks; attach results at data['validation']."""
    data = _normalize_shape(data)
    checks = Checks()
    _check_quarterly(data, checks)
    _check_table_margins(data.get("quarterly_financials"), checks)
    _check_table_margins(data.get("annual_summary"), checks, prefix="Annual ")
    _check_return(data, checks)
    _check_rating_consistency(data, checks)
    _check_chart_margins(data, checks)

    counts = checks.summary()
    data["validation"] = {
        "counts": counts,
        "total": len(checks.items),
        "items": checks.items,
        # non-ok items surfaced in the PDF
        "flagged": [it for it in checks.items if it["status"] != "ok"],
    }
    return data
