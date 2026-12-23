"""What was wrong with the JSW Energy report the live site made on 2026-12-22.

Every figure in it was right and all four charts misled: periods ran newest to
oldest, and a pie gave shares of 8 of the 12 entities. ``DECK`` holds the tables
those charts draw on, read off pages 10 and 37 of the Q2 FY26 deck.
"""
import copy

import fitz  # PyMuPDF: test-only, pinned in requirements-dev.txt
import pytest

from charts import MAX_BARS, build_all_charts, build_comparison_panel
from grounding import Source, comparable_periods
from pdf_template import build_pdf
from pdf_text import pdf_safe
from validator import validate_and_derive

ENTITIES = {"Standalone": 780, "JSW Energy (Barmer)": 574, "JSW Energy (Utkal)": 406, "Mahanadi": 1546,
            "JSW Hydro Energy": 391, "O2 Power": 309, "Mytrah": 545, "JSW Renewable Energy (Vijayanagar)": 185,
            "JSW Renew Energy (SECI IX)": 219, "JSW Renew Energy Two (SECI X)": 121, "Kutehr": 78, "JPTL": 11}
DECK = "\n".join([
    "--- page 10 ---", "Particulars in ₹ Crore   Q2 FY26   Q2 FY25",
    "Total Revenue   5,361   3,459", "EBITDA   3,180   1,907", "EBITDA Margin(%)   59%   55%", "Profit After Tax   705   853",
    "--- page 37 ---", "Particulars in ₹ Crore   Q2 FY26",
    *(f"{name}   {value:,}" for name, value in ENTITIES.items()), "Consolidated   5,177"])
LEFT_OUT = ("Standalone", "O2 Power", "Kutehr", "JPTL")         # by the model
LISTED = [name for name in ENTITIES if name not in LEFT_OUT]
REPORT = {"company": {"name": "JSW Energy", "currency_unit": "Rs. cr"}, "charts": {
    "quarter_labels": ["Q2FY26", "Q2FY25"], "revenue": [5361, 3459], "revenue_growth_pct": [55.0, None],
    "ebitda": [3180, 1907], "ebitda_margin_pct": [59, 55], "pat": [705, 853], "pat_margin_pct": [],
    "segment_title": "Entity-wise revenue (Rs. cr)",
    "segment_labels": LISTED, "segment_values": [ENTITIES[name] for name in LISTED]}}


def check(report, deck=DECK):
    return validate_and_derive(copy.deepcopy(report), Source(deck))


def mix(names, values, deck=DECK):
    """The mix panel for these parts, after the source check."""
    report = check({"company": {"currency_unit": "Rs. cr"},
                    "charts": {"segment_labels": list(names), "segment_values": list(values)}}, deck)
    return build_all_charts(report["charts"])["segment"]


def page_text(report, page):
    with fitz.open(stream=build_pdf(report), filetype="pdf") as doc:
        return " ".join(doc[page].get_text().split())


# ------------------------------------------------------------ periods, oldest first

def test_chart_periods_are_put_oldest_first_with_all_their_series():
    charts = check(REPORT)["charts"]
    assert charts["quarter_labels"] == ["Q2FY25", "Q2FY26"]
    assert charts["revenue"] == [3459, 5361]
    assert charts["ebitda"] == [1907, 3180] and charts["ebitda_margin_pct"] == [55, 59]
    assert charts["pat"] == [853, 705] and charts["pat_margin_pct"] == [24.7, 13.2]


def test_growth_the_deck_supports_is_no_longer_removed():
    report = check(REPORT)
    assert report["charts"]["revenue_growth_pct"] == [None, 55.0]
    assert report["validation"]["figures_removed"] == 0


@pytest.mark.parametrize("labels,expected", [
    (["Q1FY26", "Q4FY25", "Q2 FY25"], ["Q2 FY25", "Q4FY25", "Q1FY26"]),
    (["Q2-2026", "Q1-2026", "Q2-2025"], ["Q2-2025", "Q1-2026", "Q2-2026"]),
    (["H1FY26", "H2FY25"], ["H2FY25", "H1FY26"]),
    (["FY26", "FY25", "FY24"], ["FY24", "FY25", "FY26"]),
    (["Sep-25", "Jun-25", "Dec-24"], ["Dec-24", "Jun-25", "Sep-25"]),
    # left alone: already in order, unreadable, or not points on one line
    (["Q2FY25", "Q2FY26"], ["Q2FY25", "Q2FY26"]),
    (["Q2FY26", "Previous year"], ["Q2FY26", "Previous year"]),
    (["Q2FY26", "FY25"], ["Q2FY26", "FY25"]),
    (["Q2FY26", "H1FY25"], ["Q2FY26", "H1FY25"]),
    (["9MFY26", "6MFY26"], ["9MFY26", "6MFY26"]),
])
def test_only_periods_of_one_length_are_reordered(labels, expected):
    data = {"charts": {"quarter_labels": list(labels), "revenue": list(range(len(labels)))}}
    charts = validate_and_derive(data)["charts"]
    assert charts["quarter_labels"] == expected
    assert charts["revenue"] == [labels.index(label) for label in expected]


def test_series_of_another_length_keep_their_own_periods():
    data = {"charts": {"quarter_labels": ["Q2FY26", "Q1FY26", "Q2FY25"],
                       "revenue": [30, 20], "pat": [3, 2, 1, 99], "ebitda": None}}
    charts = validate_and_derive(data)["charts"]
    assert charts["revenue"] == [None, 20, 30]
    assert charts["pat"] == [1, 2, 3, 99] and charts["ebitda"] is None


def test_comparable_periods_groups_by_length():
    assert comparable_periods(["Q2FY26", "Q2FY25", "YoY", "H1FY26", "H1FY25", "FY25"]) == [[1, 0], [4, 3], [5]]


@pytest.mark.parametrize("columns,older,newer", [
    (["Q2FY26", "Q2FY25", "YoY (%)"], "Q2FY25", "Q2FY26"),
    (["Q2FY26", "Q2FY25", "YoY (%)", "Q1FY26", "QoQ (%)"], "Q2FY25", "Q2FY26"),
    (["Q2FY26", "Q2FY25", "H1FY26", "H1FY25"], "Q2FY25", "Q2FY26"),     # not a quarter against a half-year
    (["This quarter", "Last quarter"], "This quarter", "Last quarter"),  # unreadable: as given
])
def test_fallback_chart_compares_the_older_period_with_the_newer(columns, older, newer):
    rows = [{"label": "Revenue", "values": [str(100 + i) for i in range(len(columns))]},
            {"label": "PAT", "values": [str(10 + i) for i in range(len(columns))]}]
    panel = build_comparison_panel({"columns": columns, "rows": rows})
    assert (panel["a_label"], panel["b_label"]) == (older, newer)
    assert panel["a"][0] == 100 + columns.index(older) and panel["b"][0] == 100 + columns.index(newer)


# ------------------------------------------------------ a pie needs the whole of something

def test_an_incomplete_list_is_drawn_as_amounts_with_every_part_named():
    text = page_text(check(REPORT), 1)
    assert "39%" not in text                            # Mahanadi is 30% of 5,177
    for name in LISTED:
        assert name in text and f"{ENTITIES[name]:,}" in text


def test_parts_that_add_up_to_the_printed_total_make_a_pie():
    # ICICI Bank Q2 FY26, page 11: unconsolidated segment-wise PBT
    deck = "\n".join(["--- page 11 ---", "Profit before tax   Q2-2025   Q2-2026", "(₹ billion)",
                      "Retail   55.56   63.18", "Wholesale   51.98   57.60", "Treasury   46.03   41.42",
                      "Others   1.33   1.64", "Total   154.90   163.84"])
    names, values = ["Retail", "Wholesale", "Treasury", "Others"], [63.18, 57.60, 41.42, 1.64]
    assert mix(names, values, deck)["kind"] == "donut"
    assert mix(names[:3], values[:3], deck)["kind"] == "hbar"


def test_a_total_after_eliminations_still_counts_and_a_chance_match_does_not():
    rows = ["--- page 5 ---", "Particulars   Q2 FY26", "Coal   2,000", "Wind   3,200"]
    names, values = ["Coal", "Wind"], [2000, 3200]
    assert mix(names, values, "\n".join(rows + ["Consolidated   5,177"]))["kind"] == "donut"
    assert mix(names, values, "\n".join(rows + ["Employees   5,177"]))["kind"] == "hbar"
    assert mix(names, values, "\n".join(rows + ["--- page 6 ---", "Total   5,200"]))["kind"] == "hbar"
    small = ["--- page 5 ---", "Particulars   Q2 FY26", "Coal   2", "Wind   3", "Plants   5"]
    assert mix(names, [2, 3], "\n".join(small))["kind"] == "hbar"


@pytest.mark.parametrize("values,kind", [
    ([84, 1, 15], "donut"),                 # percentages, whole
    ([43, 28, 17, 12], "donut"),
    ([33, 33, 33], "donut"),                # rounding
    ([43, 28, 17], "hbar"),                 # one part missing
    ([120, -20], "hbar"),                   # a loss has no slice
    ([15, 15, 15, 15, 15, 15, 10], "hbar"),  # more parts than colours
])
def test_percentages_make_a_pie_only_near_a_hundred(values, kind):
    labels = [f"Part {i}" for i in range(len(values))]
    panel = build_all_charts({"segment_labels": labels, "segment_values": values})["segment"]
    assert panel["kind"] == kind and panel["labels"] == labels


def test_only_the_document_decides_what_the_whole_is():
    claimed = copy.deepcopy(REPORT)
    claimed["charts"]["segment_total"] = sum(claimed["charts"]["segment_values"])
    assert "segment_total" not in check(claimed)["charts"]


def test_bars_that_do_not_fit_are_counted():
    count = MAX_BARS + 3
    charts = {"segment_labels": [f"Unit-{i}" for i in range(count)], "segment_values": [10 + i for i in range(count)]}
    assert "+ 3 smaller, not shown" in page_text({"charts": charts}, 1)


def test_values_a_pdf_cannot_draw_are_left_out():
    panel = build_all_charts({"segment_labels": ["A", "B", "C"], "segment_values": [float("nan"), 7, 9]})["segment"]
    assert panel["labels"] == ["B", "C"]


# ------------------------------------------------------------ statements and labels

def _statements(*filled):
    return {key: {"title": title, "columns": ["H1FY26", "H1FY25"],
                  "rows": [{"label": "Finance Cost", "values": ["2,723", "1,029"]}] if key in filled else []}
            for key, title in (("profit_loss", "Profit & Loss"), ("balance_sheet", "Balance Sheet"),
                               ("cashflow", "Cashflow"), ("ratios", "Ratios"))}


def test_the_report_makes_no_claim_about_what_the_deck_lacks():
    text = page_text({"financial_statements": _statements()}, 2)
    assert "Not available" not in text and "FINANCIAL STATEMENTS" not in text
    assert "INVESTMENT RATING CRITERIA" in text


@pytest.mark.parametrize("filled", [("profit_loss",), ("profit_loss", "ratios"), ("balance_sheet", "cashflow", "ratios")])
def test_only_statements_with_figures_are_printed(filled):
    text = page_text({"financial_statements": _statements(*filled)}, 2)
    titles = {"profit_loss": "Profit & Loss", "balance_sheet": "Balance Sheet", "cashflow": "Cashflow", "ratios": "Ratios"}
    assert "FINANCIAL STATEMENTS" in text and text.count("2,723") == len(filled)
    for key, title in titles.items():
        assert (title in text) == (key in filled)


def test_rupee_sign_in_a_column_unit_has_no_stray_space():
    assert pdf_safe("Diluted EPS (₹)") == "Diluted EPS (Rs.)"
    assert pdf_safe("₹ 4.04 (₹4.89)") == "Rs. 4.04 (Rs. 4.89)"


@pytest.mark.parametrize("growth", ["55%", "+55%", "+55.0"])
def test_growth_with_a_plus_sign_is_recomputed_like_any_other(growth):
    # two live runs on 2026-12-23 wrote "+55%", which was removed as "not in source"
    report = check({"company": {"currency_unit": "Rs. cr"}, "quarterly_financials": {
        "columns": ["Q2FY26", "Q2FY25", "YoY Growth (%)"],
        "rows": [{"label": "Total Revenue", "values": ["5,361", "3,459", growth]}]}})
    assert report["quarterly_financials"]["rows"][0]["values"][2] == growth


def test_a_margin_the_deck_does_not_print_is_rounded_by_us():
    report = copy.deepcopy(REPORT)
    report["charts"]["pat_margin_pct"] = [13.1, 24.7]           # 705 / 5,361 = 13.15%
    report["quarterly_financials"] = {"columns": ["Q2FY26", "Q2FY25"], "rows": [
        {"label": "Total Revenue", "values": ["5,361", "3,459"]}, {"label": "EBITDA", "values": ["3,180", "1,907"]},
        {"label": "EBITDA Margin (%)", "values": ["59%", "55%"]}, {"label": "PAT", "values": ["705", "853"]},
        {"label": "PAT Margin (%)", "values": ["13.1", "24.7"]}]}
    report = check(report)
    assert report["charts"]["pat_margin_pct"] == [24.7, 13.2]
    rows = {row["label"]: row["values"] for row in report["quarterly_financials"]["rows"]}
    assert rows["PAT Margin (%)"] == ["13.2", "24.7"]
    assert rows["EBITDA Margin (%)"] == ["59%", "55%"]          # printed on page 10, so kept as it is


@pytest.mark.parametrize("label,value,kept", [
    ("Net Worth", "22,031", False), ("Net worth (Rs. cr)", "29,124", False),    # which bar is which?
    ("Adjusted Net Worth", "22,031", True), ("Net Debt", "61,960", True)])
def test_net_worth_is_left_blank_when_the_chart_also_shows_adjusted_net_worth(label, value, kept):
    # page 13: 22,031 is the dark part of the bar (adjusted), 29,124 the whole bar; page 15 names the first
    deck = "\n".join(["--- page 13 ---", "Net Debt (₹ Cr)   Net Worth (₹ Cr)* & Cash Returns (%)",
                      "Jun-25: 27,738, 21,378   Sep-25: 29,124, 22,031", "Jun-25: 59,313   Sep-25: 61,960",
                      "Adjusted Net Worth (₹ Cr) **   Net Worth (₹ Cr)",
                      "--- page 15 ---", "Particulars   Jun-25   Sep-25", "Adjusted Net Worth*   21,378   22,031"])
    report = check({"company": {"currency_unit": "Rs. cr"}, "financial_statements": {"balance_sheet": {
        "columns": ["Sep-25"], "rows": [{"label": label, "values": [value]}]}}}, deck)
    assert report["financial_statements"]["balance_sheet"]["rows"][0]["values"] == [value if kept else None]


def test_a_row_the_deck_only_gives_adjusted_is_kept():
    deck = "\n".join(["--- page 4 ---", "Rs. crore   Q2 FY26   Q2 FY25", "Adjusted EBITDA   3,180   1,907"])
    report = check({"company": {"currency_unit": "Rs. cr"}, "quarterly_financials": {
        "columns": ["Q2FY26", "Q2FY25"], "rows": [{"label": "EBITDA", "values": ["3,180", "1,907"]}]}}, deck)
    assert report["quarterly_financials"]["rows"][0]["values"] == ["3,180", "1,907"]
