"""score.py — How many of a deck's key figures does the app get right?

  # Run the app on each deck and score its reports. Needs GEMINI_API_KEY or GROQ_API_KEY.
  python benchmark/score.py --decks path/to/pdfs

  # Five runs a deck, to see the spread and the slowest one
  python benchmark/score.py --decks path/to/pdfs --runs 5

  # The same decks through another checkout, for a "before" number
  git worktree add ../before da20ac3
  python benchmark/score.py --decks path/to/pdfs --repo ../before

  # Score a saved report without calling a model. --recheck first applies the current
  # source checks to it, which needs the deck.
  python benchmark/score.py --report homefirst=report.json [--recheck --decks path/to/pdfs]

Each figure in benchmark/truth/*.json is one of:
  exact    every place in the report that gives it agrees with the deck
  wrong    some place gives another value (or any value, where the deck gives none)
  missing  the report does not give it

Standard library only; the app is imported from --repo. This file reads numbers,
units and periods with its own code, so that the app is not graded by the app.
"""
import argparse
import glob
import hashlib
import importlib
import json
import math
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# What a table row (whole label) or a sentence (somewhere in it) calls each metric.
METRICS = {
    "revenue": r"(?:(?:total |net )?(?:revenues?|sales|turnover)|(?:total )?income)(?: from operations)?",
    "total_income": r"(?:total |net )?(?:revenues?|sales)|total income",
    "total_income_only": r"total income",
    "nii": r"(?:core )?net interest income|nii",
    "net_total_income": r"net total income",
    "non_interest_income": r"non[- ]?interest income|other income",
    "gross_profit": r"gross profit",
    "opex": r"(?:total )?operating (?:expenses?|costs?)|opex",
    "ebitda": r"(?:reported |adj\w*\.? |operating )?ebitda",
    "ebit": r"(?:reported )?ebit|operating profit",
    "ppop": r"(?:core )?(?:ppop|operating profit)|pre-?provision(?:ing)? (?:operating )?profit",
    "provisions": r"provisions?(?: (?:and|&) contingencies)?|credit costs?",
    "depreciation": r"depreciation(?: (?:and|&) amorti[sz]ation)?",
    "finance_cost": r"(?:finance|interest) (?:costs?|expenses?)",
    "pbt": r"pbt|profit before tax|pre-?tax profit",
    "pat": r"(?:reported |adj\w*\.? )?(?:pat|net (?:profit|income)(?: after tax)?|profit after tax|profit for the \w+)",
    "cash_pat": r"cash (?:pat|profit(?: after tax)?)",
    "eps": r"(?:(?:basic|diluted|adj\w*\.?|weighted|average) )*(?:eps|earnings per share)",
    "ebitda_margin": r"(?:ebitda|operating) margins?|opm",
    "ebit_margin": r"(?:ebit|operating) margins?",
    "pat_margin": r"(?:pat|net|net profit|net income) margins?|npm",
    "roe": r"roa?e|return on (?:average )?(?:equity|net worth)",
    "roa": r"roaa?|return on (?:average )?(?:total )?assets",
    "nim": r"net interest margins?|nims?",
    "cost_to_income": r"cost[- ]to[- ]income(?: ratio)?|cost ?/ ?income(?: ratio)?|c/i(?: ratio)?",
    "gnpa": r"gross (?:stage 3|npas?)(?: assets| ratio)?|gnpas?(?: ratio)?",
    "nnpa": r"net (?:stage 3|npas?)(?: assets| ratio)?|nnpas?(?: ratio)?",
    "pcr": r"provision(?:ing)? coverage(?: ratio)?|pcr",
    "cet1": r"cet[- ]?1(?: ratio| capital)?|common equity tier 1(?: ratio)?",
    "aum": r"aum|assets under management",
    "disbursement": r"(?:\w+ )?disburs(?:ements?|als?)",
    "total_assets": r"total assets",
    "net_worth": r"net ?worth|(?:total )?(?:shareholders?'? ?)?(?:equity|funds)",
    "deposits": r"(?:total )?deposits",
    "advances": r"(?:total |net )?(?:advances|loans)(?: (?:and|&) advances)?",
    "cash": r"cash(?: (?:and|&) (?:cash )?(?:equivalents|bank(?: balances?)?))?",
    "net_debt": r"net debt",
    "nd_equity": r"(?:net )?(?:debt|nd)(?: ?/ ?| to )equity",
    "nd_ebitda": r"(?:net )?(?:debt|nd)(?: ?/ ?| to )(?:\w+ )*ebitda",
    "cost_of_debt": r"(?:(?:weighted|wtd\.?|average|avg\.?) )*cost of (?:debt|borrowings?)",
    "cfo": r"(?:net )?(?:operating cash ?flow|cfo|cash (?:flow )?(?:from|generated from|provided by) operat\w+(?: activities)?)",
    "fcf": r"free cash ?flow|fcf",
    "attrition": r"(?:ltm |voluntary )*attrition(?: rate)?",
    "headcount": r"(?:total )?(?:headcount|employees|employee count)",
}
# Held at a date rather than earned over a period: Sep-25, Q2FY26 and H1FY26 are then one column.
AT_A_DATE = {"aum", "total_assets", "net_worth", "deposits", "advances", "cash", "net_debt", "nd_equity",
             "nd_ebitda", "cost_of_debt", "gnpa", "nnpa", "pcr", "cet1", "attrition", "headcount"}
COMPUTED = {"ebitda_margin", "ebit_margin", "pat_margin"}       # a report may give more decimals than the deck


# ------------------------------------------------- reading numbers and periods

SCALES = {"lakh": 1e5, "mn": 1e6, "million": 1e6, "cr": 1e7, "crore": 1e7, "bn": 1e9, "billion": 1e9,
          "tn": 1e12, "trillion": 1e12, "lakh crore": 1e12}
NUMBER = re.compile(r"(?P<cur>₹|Rs\.?|INR|US\$|USD|\$)?\s*(?P<num>\d[\d,]*(?:\.\d+)?)\)?\s*"
                    r"(?P<unit>%|x\b|lakh crore|(?:crore|cr|lakh|million|mn|billion|bn|trillion|tn)\b)?", re.I)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def numbers(text):
    """``(value, decimals, unit, currency)`` of each number in ``text``."""
    out = []
    for m in NUMBER.finditer(str(text)):
        num = m["num"].rstrip(",").replace(",", "")
        out.append((float(num), len(num.partition(".")[2]), (m["unit"] or "").lower(), m["cur"] or ""))
    return out


def period(text):
    """``(kind, quarter it ends in, fiscal year)``: "Q2FY27" is ("Q", 2, 27) and
    "Sep-26" is ("date", 2, 27), for fiscal years that end in March."""
    t = re.sub(r"[\s'’\-.,_/]", "", str(text)).lower()
    m = re.fullmatch(r"(?:q([1-4])|([1-4])q|h([12])|([12])h|(9)m)?(?:fy)?(?:20)?(\d\d)[ae]?", t)
    if m:
        quarter, half = m[1] or m[2], m[3] or m[4]
        kind = "Q" if quarter else "H" if half else "9M" if m[5] else "FY"
        end = int(quarter) if quarter else 2 * int(half) if half else 3 if m[5] else 4
        return kind, end, int(m[6])
    m = re.fullmatch(r"(?:\d{1,2})?([a-z]{3})[a-z]*(?:\d{1,2}(?=20\d\d$))?(?:20)?(\d\d)", t)
    if m and m[1] in MONTHS:
        month = MONTHS.index(m[1]) + 1
        return "date", (month - 4) % 12 // 3 + 1, int(m[2]) + (month > 3)
    return None


def same_period(wanted, column, metric):
    a, b = period(wanted), period(column)
    if not a or not b or a[1:] != b[1:]:
        return False
    return metric in AT_A_DATE or a[0] == b[0] or "date" in (a[0], b[0])


def unit_scale(text):
    m = re.search(r"\b(lakh crore|crore|cr|lakh|million|mn|billion|bn)\b", str(text or ""), re.I)
    return SCALES[m[1].lower()] if m else None


# --------------------------------------------------------- finding them in a report

def plain(label):
    """"Diluted EPS2 (Rs)" -> "diluted eps"."""
    label = re.sub(r"\([^)]*\)|%|\brs\.?(?= |$)", " ", str(label).lower().replace("’", "'"))
    label = re.sub(r"(?<=[a-z])\d(?!\w)", "", re.sub(r"\b(stage|cet|tier)[ -]?(\d)", r"\1~\2", label)).replace("~", " ")
    return re.sub(r"\s+", " ", label).strip(" -:*,")


def table_cells(report):
    """``(place, label, column, text)`` for each table cell and chart point."""
    statements = report.get("financial_statements") or {}
    blocks = [("Quarterly", report.get("quarterly_financials")), ("Financial Summary", report.get("annual_summary")),
              ("Valuation", report.get("valuation_multiples"))]
    blocks += [(key.replace("_", " ").title(), block) for key, block in statements.items()]
    for place, block in blocks:
        if not isinstance(block, dict):
            continue
        above = ""
        for row in block.get("rows") or []:
            label = str(row.get("label") or "")
            bare = re.fullmatch(r"margins?", plain(label))      # "Margin (%)" under "EBITDA"
            label, above = (f"{above} margin (%)", above) if bare else (label, label)
            for column, value in zip(block.get("columns") or [], row.get("values") or []):
                if value is not None:
                    yield place, label, column, value
    charts = report.get("charts") or {}
    for key, label in (("revenue", charts.get("revenue_label") or "Revenue"), ("ebitda", charts.get("ebitda_label") or "EBITDA"),
                       ("pat", "PAT"), ("ebitda_margin_pct", "EBITDA margin (%)"), ("pat_margin_pct", "PAT margin (%)")):
        for column, value in zip(charts.get("quarter_labels") or [], charts.get(key) or []):
            if isinstance(value, (int, float)):
                yield f"{label} chart", label, column, f"{value:g}"


def sentences(report):
    company = report.get("company") or {}
    texts = [("Headline", company.get("headline")), ("Outlook", report.get("outlook_valuation"))]
    for key in ("summary_bullets", "key_highlights", "investment_positives", "investment_risks"):
        texts += [(f"{key.replace('_', ' ').capitalize()} {i + 1}", t) for i, t in enumerate(report.get(key) or [])]
    for place, text in texts:
        for sentence in re.split(r"\.\s+(?=[A-Z])", str(text or "")):      # not at "Rs. 1,702"
            yield place, sentence


def agrees(shown, truth, metric):
    """Is ``shown`` the deck's figure, allowing for rounding? Both are ``(value, decimals)``."""
    (value, places), (true, true_places) = shown, truth
    if places > true_places and metric not in COMPUTED:
        return abs(value - true) < 1e-9 * max(1, true)          # 4.272 is not 4.27
    return abs(value - true) <= 0.5 * 10.0 ** -min(places, true_places) + 1e-9


def _accepted(figure):
    return [figure["value"]] + ([figure["or"]["value"]] if figure.get("or") else [])


def _places(value, unit):
    return len(repr(value).partition(".")[2].rstrip("0")) if unit != "%" or value % 1 else 0


def judge(report, figure):
    """``(verdict, what the report shows, where)`` for one truth figure."""
    metric, unit, pattern = figure["metric"], figure["unit"], METRICS[figure["metric"]]
    report_scale = unit_scale((report.get("company") or {}).get("currency_unit"))
    ratio = unit_scale(unit) / report_scale if unit_scale(unit) and report_scale else 1.0
    right = None
    for place, label, column, text in table_cells(report):
        if not re.fullmatch(pattern, plain(label)) or not same_period(figure["period"], column, metric):
            continue
        found = numbers(text)
        if not found:
            continue
        if figure["value"] is None:
            return "wrong", str(text), place
        value, places = found[0][:2]
        truths = [(true * ratio, _places(round(true * ratio, 6), unit)) for true in _accepted(figure)]
        if any(agrees((value, places), truth, metric) for truth in truths):
            right = right or ("exact", str(text), place)
        elif unit != "%" or "%" in label or re.search(r"ratio|margin|return|ro[ae]|nim", plain(label)):
            return "wrong", str(text), place                    # not the rupee amount of the same item
    if figure["value"] is None:
        return "exact", "blank", ""
    if right:
        return right

    slip = None
    for place, sentence in sentences(report):
        if not re.search(rf"(?<![\w-])(?:{pattern})(?!\w)", sentence.lower()):
            continue
        for value, places, shown_unit, currency in numbers(sentence):
            for true in _accepted(figure):
                if unit in ("%", "x"):
                    if shown_unit == unit and agrees((value, places), (true, _places(true, unit)), metric):
                        return "exact", f"{value:g}{unit}", place
                    continue
                if unit_scale(unit) and shown_unit not in SCALES:
                    continue
                as_shown = true * (unit_scale(unit) or 1) / SCALES.get(shown_unit, 1)
                if agrees((value, places), (as_shown, _places(round(as_shown, 6), unit)), metric):
                    return "exact", f"{currency} {value:,g} {shown_unit}".strip(), place
                power = math.log10(value / as_shown) if value and as_shown else 0
                if value >= 100 and round(power) and abs(power - round(power)) < 0.001:
                    slip = "wrong", f"{currency} {value:,g} {shown_unit}".strip(), place       # right digits, wrong unit
    return slip or ("missing", "", "")


def score(report, truth):
    return [{**figure, "verdict": verdict, "shown": shown, "where": where}
            for figure in truth["figures"] for verdict, shown, where in [judge(report, figure)]]


# ------------------------------------------------------------------ running the app

def load_truth(only=None):
    decks = {}
    for path in sorted(glob.glob(os.path.join(HERE, "truth", "*.json"))):
        with open(path, encoding="utf-8") as f:
            decks[os.path.basename(path)[:-5]] = json.load(f)
    if only:
        decks = {name: d for name, d in decks.items() if any(name.startswith(o.strip()) for o in only.split(","))}
    return decks


def find_deck(folder, truth):
    """The PDF in ``folder`` with the truth file's checksum, whatever it is called."""
    for path in sorted(glob.glob(os.path.join(folder, "**", "*.[pP][dD][fF]"), recursive=True)):
        with open(path, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() == truth["sha256"]:
                return path
    return None


def load_app(repo):
    """Import the app from ``repo`` and have it hand over each report it renders."""
    os.environ.setdefault("MARKET_DATA", "0")       # Yahoo's figures are not under test
    sys.path.insert(0, os.path.abspath(repo))
    app = importlib.import_module("app")
    render, app.reports = app.build_pdf, []

    def build_pdf(data):
        app.reports.append(data)
        return render(data)

    app.build_pdf = build_pdf
    return app


def run_app(app, deck, company):
    """One report through the app's own pipeline: ``(report, seconds)``."""
    start = time.perf_counter()
    app._report_from_text(app.read_document(deck), company)
    return app.reports.pop(), time.perf_counter() - start


def recheck(app, report, deck):
    """What this checkout's validation makes of a saved report."""
    source = sys.modules["grounding"].Source(app.read_document(deck))
    return app.validate_and_derive(app.ground_company_data(report, source), source)


# --------------------------------------------------------------------------- output

def count(results):
    return {v: sum(r["verdict"] == v for r in results) for v in ("exact", "wrong", "missing")}


def print_run(name, run, results, seconds=None):
    c = count(results)
    took = f"{seconds:8.1f} s" if seconds is not None else ""
    print(f"{name:24} {run:>4} {c['exact']:>4}/{len(results):<3} {c['wrong']:>6} {c['missing']:>8} {took}")


def print_details(runs):
    for name, results in runs:
        for r in results:
            if r["verdict"] == "wrong":
                deck = "nothing" if r["value"] is None else f"{r['value']:,} {r['unit']}"
                print(f"  wrong    {name}: {r['name']} — report {r['shown']} ({r['where']}), deck {deck} (p. {r['page']})")
    for name, results in runs:
        missing = [r["name"] for r in results if r["verdict"] == "missing"]
        if missing:
            print(f"  missing  {name}: {'; '.join(missing)}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--decks", help="folder with the PDFs (found by checksum, so any file name works)")
    parser.add_argument("--only", help="comma-separated deck names, e.g. homefirst,jsw")
    parser.add_argument("--runs", type=int, default=1, help="reports per deck (default 1)")
    parser.add_argument("--repo", default=os.path.dirname(HERE), help="checkout of the app to run (default: this one)")
    parser.add_argument("--report", action="append", default=[], metavar="DECK=FILE", help="score a saved report JSON")
    parser.add_argument("--recheck", action="store_true", help="apply the source checks to --report files first")
    parser.add_argument("--save", help="folder to keep the generated report JSONs in")
    args = parser.parse_args(argv)
    if not args.decks and (args.recheck or not args.report):
        parser.error("--decks is needed to run the app or to --recheck")

    decks, runs, times, failed = load_truth(args.only), [], [], 0
    app = load_app(args.repo) if args.decks else None
    paths = {name: find_deck(args.decks, truth) for name, truth in decks.items()} if args.decks else {}
    if not args.report:
        providers = app.configured_providers()
        if not providers:
            print("No API key: set GEMINI_API_KEY or GROQ_API_KEY.", file=sys.stderr)
            return 2
        extractor = sys.modules["extractor"]
        effort = f", reasoning effort {extractor.GEMINI_REASONING_EFFORT}" if "gemini" in providers else ""
        print(f"{' then '.join(extractor.PROVIDERS[p]['model'] for p in providers)}{effort}; code from {args.repo}\n")
    print(f"{'deck':24} {'run':>4} {'exact':>8} {'wrong':>6} {'missing':>8} {'time':>10}")

    if args.report:
        for item in args.report:
            wanted, _, path = item.partition("=")
            name = next((n for n in decks if n.startswith(wanted)), None)
            if not name:
                parser.error(f"no truth file for '{wanted}' (have: {', '.join(decks)})")
            with open(path, encoding="utf-8") as f:
                report = json.load(f)
            if args.recheck:
                if not paths[name]:
                    parser.error(f"{decks[name]['deck']} is not in {args.decks}")
                report = recheck(app, report, paths[name])
            runs.append((name, score(report, decks[name])))
            print_run(name, "-", runs[-1][1])
    else:
        for name, truth in decks.items():
            if not paths[name]:
                print(f"{name:24} skipped: {truth['deck']} is not in {args.decks}")
                continue
            for run in range(1, args.runs + 1):
                try:
                    report, seconds = run_app(app, paths[name], truth["company"])
                except Exception as e:      # the user would have got no report: nothing is right
                    failed += 1
                    print(f"{name:24} {run:>4} no report: {type(e).__name__}: {e}")
                    report, seconds = {}, None
                if args.save and report:
                    os.makedirs(args.save, exist_ok=True)
                    with open(os.path.join(args.save, f"{name}_run{run}.json"), "w", encoding="utf-8") as f:
                        json.dump(report, f, indent=2, ensure_ascii=False)
                results = score(report, truth) if report else [{**f, "verdict": "missing", "shown": "", "where": ""}
                                                               for f in truth["figures"]]
                runs.append((f"{name} run {run}" if args.runs > 1 else name, results))
                if seconds is not None:
                    times.append((seconds, name))
                    print_run(name, run, results, seconds)

    if not runs:
        return 2
    total = count([r for _, results in runs for r in results])
    n = sum(total.values())
    print(f"\n{'all':24} {len(runs):>4} {total['exact']:>4}/{n:<3} {total['wrong']:>6} {total['missing']:>8}"
          f"    {total['exact'] / n:.0%} exact")
    if times:
        print(f"slowest: {max(times)[0]:.1f} s ({max(times)[1]}); a report has to finish within 60 s")
    print()
    print_details(runs)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
