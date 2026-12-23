"""
validator.py — Numeric verification layer.

The LLM extracts figures; this module trusts neither its copying nor its
arithmetic. It:
  1. traces every figure back to the source document and blanks the ones that
     are not there (grounding.py; needs the document text),
  2. re-computes growth percentages from the underlying value columns and flags
     rows that don't reconcile,
  3. computes derived metrics in code (implied return from target vs CMP,
     chart margin series from the raw revenue/EBITDA/PAT arrays), filling
     gaps and correcting inconsistencies,
  4. records every check in data["validation"], which the PDF renders as a
     "Data Verification" section.

Statuses:
  ok             reported value reconciles with recomputation (within tolerance)
  filled         value was missing; computed in code from raw figures
  corrected      reported value replaced by the recomputed one
  mismatch       irreconcilable — left as reported, flagged in the PDF
  skipped        no true revenue row to recompute a table margin from — noted only
  dropped        chart margin on another basis, with nothing to recompute it from
  not in source    the document does not contain this figure — removed
  wrong line item  the document gives this figure for another item — removed
  wrong period     the document gives this figure for another period — removed
"""
import re

from grounding import NOT_IN_SOURCE, WRONG_ITEM, WRONG_PERIOD, Grounder, Source, comparable_periods

REMOVED = (NOT_IN_SOURCE, WRONG_ITEM, WRONG_PERIOD)
GROWTH_TOL_PP = 0.8      # tolerance for growth % checks (percentage points)
MARGIN_TOL_PP = 0.5      # tolerance for margin checks
BASIS_GUARD_PP = 15.0    # beyond this, assume a different metric basis; don't "correct"

_NUM_RE = re.compile(r"^[-+]?\(?\s*-?[\d,]+(?:\.\d+)?\s*\)?%?$")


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


_CHART_SERIES = ("revenue", "revenue_growth_pct", "ebitda", "ebitda_margin_pct", "pat", "pat_margin_pct")


def _sort_chart_periods(data):
    """Put the chart's periods oldest first, as the spec asks; models also copy a
    table's newest-first columns, and then growth is drawn as a fall.

    The order is left alone when a label cannot be read, or when quarters are mixed
    with longer periods: those are not points on one line.
    """
    charts = data.get("charts") or {}
    labels = charts.get("quarter_labels")
    if not isinstance(labels, list):
        return
    groups = comparable_periods(labels)
    if len(groups) != 1 or len(groups[0]) != len(labels) or groups[0] == sorted(groups[0]):
        return
    order = groups[0]
    charts["quarter_labels"] = [labels[i] for i in order]
    for key in _CHART_SERIES:
        series = charts.get(key)
        if isinstance(series, list) and series:
            charts[key] = [series[i] if i < len(series) else None for i in order] + series[len(labels):]


def _growth(cur, prev):
    if cur is None or prev in (None, 0):
        return None
    return (cur / prev - 1.0) * 100.0


class Checks:
    """The record of every check, shared with grounding.py.

    ``verified`` holds the cells whose value was recomputed here and ``derived``
    the percentages computed along the way: neither has to be in the document.
    ``gaps`` holds the rows grounding.py has blanked an amount in.
    """

    def __init__(self):
        self.items = []
        self.verified = set()
        self.derived = []
        self.gaps = set()
        self._disputed = {}

    def add(self, name, reported, computed, status, cell=None):
        fmt = lambda x: "—" if x is None else (f"{x:,.1f}" if isinstance(x, float) else str(x))
        self.items.append({"check": name, "reported": fmt(reported),
                           "computed": fmt(computed), "status": status})
        if cell is not None and status in ("ok", "filled", "corrected"):
            self.verified.add(cell)
            self.derived.append(computed)
        elif cell is not None:
            self._disputed[cell] = self.items[-1]

    def withdraw(self, cell):
        """Forget a mismatch on a cell that has since been blanked."""
        item = self._disputed.pop(cell, None)
        if item in self.items:
            self.items.remove(item)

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
                checks.add(name, reported, best, "ok", cell=(id(row), gi))
            elif id(row) not in checks.gaps:    # else the amount it was computed from is gone
                checks.add(name, reported, best, "mismatch", cell=(id(row), gi))


def _check_growth_rows(block, checks, prefix=""):
    """Recompute "Growth (%)" rows, which a report prints under the row they
    describe: each period against the one before it, in either column order."""
    base = None
    for row in (block or {}).get("rows") or []:
        vals = row.get("values") or []
        if not re.search(r"growth", str(row.get("label") or ""), re.I):
            base = [parse_num(v) for v in vals]
            continue
        for i, reported in enumerate(parse_num(v) for v in vals):
            if reported is None or base is None or i >= len(base):
                continue
            cands = [_growth(base[i], base[j]) for j in (i - 1, i + 1) if 0 <= j < len(base)]
            best = min((g for g in cands if g is not None), key=lambda g: abs(g - reported), default=None)
            if best is not None and abs(best - reported) <= max(GROWTH_TOL_PP, abs(reported) * 0.03):
                cols = block.get("columns") or []
                checks.add(f"{prefix}{row.get('label')} — {cols[i] if i < len(cols) else i + 1}",
                           reported, best, "ok", cell=(id(row), i))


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


def _check_table_margins(block, checks, prefix="", printed=None):
    """Recompute EBITDA/PAT margin rows in a ``{columns, rows}`` table from the
    underlying Sales and EBITDA/PAT rows, for each value (non-growth) column.

    Works for both the quarterly table (which has YoY/QoQ growth columns) and
    the annual summary (which usually doesn't). ``prefix`` labels the check.
    A bank table may offer only net interest income to divide by, which is not
    what "PAT margin" means: there a large gap is noted, not corrected. A margin
    the document itself prints (``printed``, see Grounder.prints) is right as it
    is: its revenue may leave out other income where ours does not.
    """
    block = block or {}
    cols = [str(c) for c in (block.get("columns") or [])]
    rows = block.get("rows") or []
    if not cols or not rows:
        return
    growth_idx = {i for i, c in enumerate(cols) if re.search(r"yoy|qoq|growth|chg|change", c, re.I)}
    value_idx = [i for i in range(len(cols)) if i not in growth_idx]

    sales = _find_row(rows, r"\bsales\b", r"\brevenue\b", r"total income")
    true_revenue = sales is not None
    sales = sales or _find_row(rows, r"net interest income", r"\bnii\b")
    if sales is None:
        return

    for base_pat, margin_pat, disp in (
        (r"ebitda(?! margin)|operating profit", r"ebitda margin|operating margin|\bopm\b", "EBITDA margin"),
        (r"(adj\.? )?pat(?! margin)|net profit|net income|profit after tax", r"(pat|net) margin", "PAT margin"),
    ):
        base = _find_row(rows, base_pat)
        margin = _find_row(rows, margin_pat)
        if base is not None and margin is None:     # "Margin (%)" describes the row above it
            below = rows[rows.index(base) + 1:][:1]
            margin = _find_row(below, r"^\s*margins?\s*(\(%\)|%)?\s*$")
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
            cell = (id(margin), i)
            if reported is None:
                margin_vals[i] = f"{computed:.1f}"
                changed = True
                checks.add(name, None, computed, "filled", cell=cell)
            elif printed and printed(margin_vals[i], disp, cols[i]):
                checks.add(name, reported, computed, "ok", cell=cell)
            elif abs(computed - reported) <= MARGIN_TOL_PP:
                if printed:             # ours, not the document's: 13.15 is 13.2, not 13.1
                    margin_vals[i], changed = f"{computed:.1f}", True
                checks.add(name, reported, computed, "ok", cell=cell)
            elif abs(computed - reported) >= BASIS_GUARD_PP and not true_revenue:
                checks.add(name, reported, computed, "skipped")
            else:
                margin_vals[i] = f"{computed:.1f}"
                changed = True
                checks.add(name, reported, computed, "corrected", cell=cell)
        if changed:
            margin["values"] = margin_vals


def _check_statement_margins(statements, checks, printed=None):
    """Margins printed in the Ratios table, recomputed from the P&L beside it."""
    statements = statements or {}
    pl, ratios = statements.get("profit_loss") or {}, statements.get("ratios") or {}
    cols = [str(c) for c in ratios.get("columns") or []]
    pl_cols = [str(c) for c in pl.get("columns") or []]
    if not cols or not pl_cols:
        return
    at = [pl_cols.index(c) if c in pl_cols else None for c in cols]
    aligned = [{"label": r.get("label"),
                "values": [(r.get("values") or [])[j] if j is not None and j < len(r.get("values") or []) else None
                           for j in at]}
               for r in pl.get("rows") or []]
    margins = [r for r in ratios.get("rows") or [] if re.search(r"margin", str(r.get("label") or ""), re.I)]
    _check_table_margins({"columns": cols, "rows": aligned + margins}, checks, prefix="Ratios ", printed=printed)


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

def _check_chart_margins(data, checks, printed=None):
    """Make each chart's "Margin (%)" line plot that margin.

    The label defines the metric, so EBITDA or PAT over revenue is right by
    definition. Where the model's series disagrees with it, the series is some
    other ratio (return on assets, a bank's NIM): the computed margin replaces it,
    and points with no revenue to compute from are dropped rather than left to
    mix two metrics on one line. ``printed`` is as in _check_table_margins.
    """
    ch = data.get("charts") or {}
    labels = ch.get("quarter_labels") or []
    rev = ch.get("revenue") or []
    if ch.get("revenue_label"):
        return      # a bank's net interest income: PAT over that is not a PAT margin

    for base_key, margin_key, disp in (("ebitda", "ebitda_margin_pct", "EBITDA margin"),
                                       ("pat", "pat_margin_pct", "PAT margin")):
        base = ch.get(base_key) or []
        margins = list(ch.get(margin_key) or [])
        margins += [None] * (len(labels) - len(margins))
        computed = {}
        for i in range(min(len(labels), len(rev), len(base))):
            r, b = parse_num(rev[i]), parse_num(base[i])
            if r not in (None, 0) and b is not None:
                computed[i] = b / r * 100.0
        if not computed:
            continue

        other_metric = False
        for i, margin in computed.items():
            reported = parse_num(margins[i])
            if reported is None:
                status = "filled"
            elif printed and printed(reported, disp, labels[i]):
                status = "ok"
            elif abs(margin - reported) <= MARGIN_TOL_PP:
                status = "ok"
                if printed:             # as in _check_table_margins
                    margins[i] = round(margin, 1)
            else:
                status, other_metric = "corrected", True
            if status != "ok":
                margins[i] = round(margin, 1)
            checks.add(f"{disp} {labels[i]}", reported, margin, status, cell=("charts", margin_key, i))
        if other_metric:
            for i, label in enumerate(labels):
                if i not in computed and parse_num(margins[i]) is not None:
                    checks.add(f"{disp} {label}", parse_num(margins[i]), None, "dropped")
                    margins[i] = None
        ch[margin_key] = margins


# ------------------------------------------------------------------ entry

def ground_company_data(data: dict, source: Source) -> dict:
    """Blank quote-page fields (market cap, CMP, face value...) that the document
    does not give. Call this before market_data.enrich, so that live data fills
    them and Yahoo's own figures are never checked against the document."""
    data = _normalize_shape(data)
    checks = Checks()
    grounder = Grounder(source, data, checks)
    grounder.check_company_data()
    data["company_data_checks"] = {"items": checks.items, "checked": grounder.checked,
                                   "removed": grounder.removed}
    return data


def validate_and_derive(data: dict, source: Source = None) -> dict:
    """Run all checks; attach results at data['validation'].

    ``source`` is the document the figures came from. Without it (rendering a
    saved JSON, say) only the arithmetic is checked.
    """
    data = _normalize_shape(data)
    _sort_chart_periods(data)       # before any check that reads one period against the last
    checks = Checks()
    earlier = data.pop("company_data_checks", None) or {}
    if source is None:                      # a saved report: keep the record of what was removed
        saved = data.get("validation") if isinstance(data.get("validation"), dict) else {}
        earlier = {"items": [it for it in saved.get("items") or [] if it.get("status") in REMOVED],
                   "checked": saved.get("figures_checked"), "removed": saved.get("figures_removed")}
    checks.items += earlier.get("items") or []
    grounder = Grounder(source, data, checks) if source else None
    printed = None
    if grounder:
        grounder.check_values()     # first, so nothing is recomputed from invented figures
        printed = grounder.prints
    _check_quarterly(data, checks)
    _check_table_margins(data.get("quarterly_financials"), checks, printed=printed)
    _check_table_margins(data.get("annual_summary"), checks, prefix="Annual ", printed=printed)
    _check_growth_rows(data.get("annual_summary"), checks, prefix="Annual ")
    _check_statement_margins(data.get("financial_statements"), checks, printed)
    _check_return(data, checks)
    _check_rating_consistency(data, checks)
    _check_chart_margins(data, checks, printed)
    if grounder:
        grounder.check_derived()

    counts = checks.summary()
    data["validation"] = {
        "counts": counts,
        "total": len(checks.items),
        "items": checks.items,
        # non-ok items surfaced in the PDF
        "flagged": [it for it in checks.items if it["status"] != "ok"],
    }
    if grounder or earlier.get("checked"):
        data["validation"]["figures_checked"] = (grounder.checked if grounder else 0) + (earlier.get("checked") or 0)
        data["validation"]["figures_removed"] = (grounder.removed if grounder else 0) + (earlier.get("removed") or 0)
    return data
