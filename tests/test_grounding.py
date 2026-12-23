"""Every figure in the report must be in the source document.

``homefirst_live_2026-12-22.json`` is the report the live site made from the Home
First Q2FY27 deck, errors included; ``homefirst_q2fy27_excerpt.txt`` holds the
tables and phrases of the deck it draws on. Expected values were read off the
deck's pages, not off this code's output.
"""
import copy
import json
import os
import time

import pytest

import grounding
from grounding import Source, _remove, figures_in, line_items
from page_layout import compact_page
from validator import ground_company_data, validate_and_derive

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


def check(data, text):
    """Run the whole validation on ``data`` against ``text``; returns the report."""
    source = Source(text)
    return validate_and_derive(ground_company_data(copy.deepcopy(data), source), source)


def flagged(report, *statuses):
    return {(f["check"], f["reported"]): f["status"] for f in report["validation"]["flagged"]
            if not statuses or f["status"] in statuses}


def table(label, columns, values, **more):
    """A report with one Balance Sheet row."""
    return {"company": {"currency_unit": "Rs. mn"}, **more, "financial_statements": {
        "balance_sheet": {"columns": columns, "rows": [{"label": label, "values": list(values)}]}}}


def cells(report):
    return report["financial_statements"]["balance_sheet"]["rows"][0]["values"]


# ------------------------------------------------------- the live report, replayed

@pytest.fixture(scope="module")
def home_first():
    return check(json.loads(_fixture("homefirst_live_2026-12-22.json")), _fixture("homefirst_q2fy27_excerpt.txt"))


def _annual(report, label):
    return next(r["values"] for r in report["annual_summary"]["rows"] if r["label"] == label)


def test_eps_the_deck_never_gives_is_removed(home_first):
    assert _annual(home_first, "Diluted EPS (Rs)") == [None, None, "42.1", "51.6"]
    removed = flagged(home_first, "not in source")
    assert ("Financial Summary: Diluted EPS (Rs), FY23A", "26.0") in removed
    assert ("Financial Summary: Diluted EPS (Rs), FY24A", "34.5") in removed


def test_unit_slip_is_removed_from_the_sentence(home_first):
    assert "Quarterly disbursements reached a high during Q2FY27." in home_first["key_highlights"]
    item = next(f for f in home_first["validation"]["flagged"] if f["reported"] == "Rs. 1,705 Mn")
    assert (item["status"], item["computed"]) == ("not in source", "source: ₹1,705 crore")


def test_spliced_row_keeps_one_line_item(home_first):
    """FY23 and FY24 came from "Income from Operations", FY25 and FY26 from "Total Income"."""
    assert _annual(home_first, "Total Income") == [None, None, "15,392.0", "19,227.2"]
    assert flagged(home_first, "wrong line item") == {
        ("Financial Summary: Total Income, FY23A", "7,910.0"): "wrong line item",
        ("Financial Summary: Total Income, FY24A", "11,374.0"): "wrong line item"}


def test_basis_the_deck_does_not_state_is_dropped_from_the_title(home_first):
    assert home_first["quarterly_financials"]["title"] == "Quarterly Financials"


def test_pat_chart_plots_pat_margin_instead_of_roa(home_first):
    assert home_first["charts"]["pat_margin_pct"] == [27.5, None, None, 29.6, 30.0]


def test_every_correct_figure_survives(home_first):
    """136 of 142 figures are right, among them "Borrowings & Debt Securities",
    which is two of the deck's rows added up."""
    original = json.loads(_fixture("homefirst_live_2026-12-22.json"))
    val = home_first["validation"]
    assert (val["figures_checked"], val["figures_removed"]) == (142, 6)
    assert home_first["quarterly_financials"]["rows"] == original["quarterly_financials"]["rows"]
    assert home_first["financial_statements"] == original["financial_statements"]
    assert home_first["summary_bullets"] == original["summary_bullets"]
    assert home_first["shareholding"] == original["shareholding"]


# --------------------------------------------------------------- reading figures

def test_figures_carry_their_unit_and_kind():
    found = figures_in("PAT of Rs. 1,702 Mn (+29.1% YoY), up 40 bps, at 2.1x; 443 MW; ₹1,80,098 Mn; $337.1 million")
    assert [(f.value, f.kind, f.scale, f.currency) for f in found] == [
        (1702, "", 1e6, "INR"), (29.1, "%", None, ""), (40, "bps", None, ""), (2.1, "x", None, ""),
        (443, "W", 1e6, ""), (180098, "", 1e6, "INR"), (337.1, "", 1e6, "USD")]


def test_periods_and_names_are_not_figures():
    text = "In Q2FY27 and FY 2026, Gross Stage 3 and 30+ DPD (1st Oct 2025, Sep 30, 2025, Ind AS 109, 24x7)"
    assert figures_in(text) == []


@pytest.mark.parametrize("label,item", [
    ("Net profit after tax", "profit after tax"), ("Adj. PAT", "profit after tax"), ("PAT Margin (%)", "PAT margin"),
    ("Cash Profit After Tax 1", "cash PAT"), ("Diluted EPS2 (₹)", "EPS"), ("ND/Equity", "debt to equity"),
    ("Shareholders' Funds", "net worth"), ("Net cash provided by operating activities", "operating cash flow")])
def test_labels_are_recognised_however_they_are_worded(label, item):
    assert line_items(label) == {item}


# --------------------------------------------------------------- matching numbers

PAGE = "--- page 1 ---\nAll figures in ₹ Mn\nParticulars   Q2FY27   Q2FY26\n{}\n"


@pytest.mark.parametrize("printed,reported,kept", [
    ("1,80,098", "180,098", True),          # Indian and Western grouping
    ("1,701.9", "1,702", True),             # rounded
    ("7,910", "7,910.0", True),             # padded
    ("17,048.3", "17,048.4", True),         # one unit in the last decimal
    ("17,048.3", "17,048.9", False),
    ("41,705", "1,705", False),             # part of a longer number
    ("1,705.4", "705.4", False),
    ("(643)", "-643", True),                # accountants' minus
])
def test_table_cell_against_a_printed_number(printed, reported, kept):
    report = check(table("Investments", ["Q2FY27"], [reported]), PAGE.format(f"Investments   {printed}   12,345.6"))
    assert (cells(report) == [reported]) is kept


@pytest.mark.parametrize("text,kept", [
    ("Disbursements were Rs. 17,050 mn.", True),        # 1 crore = 10 mn
    ("Disbursements were Rs. 17.05 bn.", True),         # 1 crore = 0.01 bn
    ("Disbursements were Rs. 1,705 cr.", True),
    ("Disbursements were Rs. 1.7 thousand crore.", True),
    ("Disbursements were Rs. 1,705 mn.", False),
    ("Disbursements were Rs. 170.5 bn.", False),
    ("Disbursements were USD 1,705 crore.", False),
])
def test_prose_must_carry_the_right_unit(text, kept):
    report = check({"key_highlights": [text]}, "--- page 1 ---\nDisbursements of ₹1,705 crore in the quarter")
    assert (report["key_highlights"] == [text]) is kept


def test_a_short_figure_must_be_the_same_kind_of_number():
    """The deck has 26.1% and a median age of 26 years. Neither is an EPS of 26.0."""
    text = PAGE.format("Basic EPS   16.3   12.8\nCollections   26.1%   25.0%") + "a median age of 26 years"
    assert cells(check(table("Diluted EPS (Rs)", ["FY23"], ["26.0"]), text)) == [None]


def test_rupee_figure_from_a_dollar_table_is_removed():
    text = "--- page 1 ---\nUSD million   Q2FY26   Q2FY25\nRevenue   337.1   306.8"
    assert cells(check(table("Revenue", ["Q2FY26"], ["337.1"]), text)) == [None]


# ------------------------------------------------------------ right row, right column

STATEMENT = ("--- page 1 ---\n₹ in crore\nParticulars   Q2 FY26   Q2 FY25   YoY   H1 FY26\n"
             "Total Revenue   5,361   3,459   55%   10,772\n"
             "EBITDA   3,180   1,907   67%   6,237\n"
             "Finance Cost   1,418   518   174%   2,723\n"
             "One-offs   -   -   -   -\n"
             "Inventories   2,815   1,204   134%   2,815\n"
             "Net Worth   29,124   27,970   29,124\n")
CRORE = {"company": {"currency_unit": "Rs. cr"}}


@pytest.mark.parametrize("label,column,value,status", [
    ("EBITDA", "Q2FY26", "3,180", None),
    ("Operating Profit", "Q2FY26", "3,180", None),      # another name for it
    ("EBITDA", "Q2FY26", "1,418", "wrong line item"),   # finance cost
    ("Inventories", "Q2FY26", "1,418", "wrong line item"),
    ("EBITDA", "Q2FY26", "1,907", "wrong period"),      # last year's
    ("EBITDA", "Q2FY26", "6,237", "wrong period"),      # the half year's
    ("EBITDA", "Q1FY26", "3,180", "wrong period"),
    ("Net Worth", "Sep-25", "29,124", None),            # dates and quarters are not compared
    ("Net Worth", "Q2FY26", "29,124", None),            # a row that leaves the growth column blank
    ("Net Worth", "H1FY26", "29,124", None),            # same closing date
])
def test_value_must_come_from_its_own_row_and_column(label, column, value, status):
    report = check(table(label, [column], [value], **CRORE), STATEMENT)
    assert cells(report) == [None if status else value]
    assert list(flagged(report).values()) == ([status] if status else [])


def test_new_table_header_replaces_the_one_above():
    """LTTS p11: the cash flow below a balance sheet is headed "YTD FY26", not "Q2 FY26"."""
    text = ("--- page 1 ---\n₹ in million\nFY25   Q2 FY26\nTotal Assets   96,435   97,316\n"
            "FY25   YTD FY26\nFree Cash Flow   13,793   4,166")
    assert cells(check(table("Free Cash Flow", ["FY25", "H1FY26"], ["13,793", "4,166"]), text)) == ["13,793", "4,166"]


def test_chart_values_know_their_period():
    text = "--- page 1 ---\nNet Debt (₹ Mn)\nDec-24: 26,448   Mar-25: 43,962   Jun-25: 59,313"
    report = check(table("Net Debt", ["Mar-25", "Jun-25"], ["26,448", "59,313"]), text)
    assert cells(report) == [None, "59,313"]
    assert report["validation"]["flagged"][0]["computed"] == "source column: Dec-24"


def test_sum_of_two_rows_is_accepted():
    text = "--- page 1 ---\n₹ in million\nDebt Securities   3,785.6\nBorrowings   1,18,675.5"
    label = "Borrowings & Debt Securities"
    assert cells(check(table(label, ["Sep-26"], ["1,22,461.1"]), text)) == ["1,22,461.1"]
    assert cells(check(table(label, ["Sep-26"], ["1,22,561.1"]), text)) == [None]


def test_unit_label_that_contradicts_its_table_is_corrected():
    rows = [f"Item {name}   {value}" for name, value in
            zip("abcdef", ("29,795", "21,462", "8,333", "4,908", "3,982", "3,287"))]
    data = {"company": {"currency_unit": "Rs. cr"}, "financial_statements": {"profit_loss": {
        "columns": ["Q2FY26"], "rows": [{"label": r.split("   ")[0], "values": [r.split("   ")[1]]} for r in rows]}}}
    report = check(data, "--- page 1 ---\nAmount in ₹ million\n" + "\n".join(rows))
    assert report["company"]["currency_unit"] == "Rs. mn"
    assert report["validation"]["counts"] == {"corrected": 1}


def test_growth_computed_from_a_removed_amount_is_not_called_a_mismatch():
    data = {**CRORE, "quarterly_financials": {
        "columns": ["Q2FY26", "Q2FY25", "YoY Growth (%)"],
        "rows": [{"label": "EBITDA", "values": ["31,800", "1,907", "67"]},
                 {"label": "Finance Cost", "values": ["1,418", "518", "150"]}]}}
    report = check(data, STATEMENT)
    assert report["quarterly_financials"]["rows"][0]["values"] == [None, "1,907", "67"]     # 67% is on that row
    assert report["quarterly_financials"]["rows"][1]["values"] == ["1,418", "518", None]    # 150% is nowhere
    assert set(flagged(report).values()) == {"not in source"}


# --------------------------------------------------------------------- charts

def test_chart_points_are_checked_and_growth_may_follow_from_the_bars():
    data = {**CRORE, "charts": {"quarter_labels": ["Q2FY25", "Q1FY26", "Q2FY26"], "revenue": [3459, 6000, 5361],
                                "revenue_growth_pct": [10, None, 55.0]}}
    charts = check(data, STATEMENT)["charts"]
    assert charts["revenue"] == [3459, None, 5361]
    assert charts["revenue_growth_pct"] == [None, None, 55.0]


def test_bank_charts_are_named_after_what_they_plot():
    """A bank has no revenue line, so a model fills that series with net interest income."""
    text = ("--- page 1 ---\n(₹ billion)   Q2-2025   Q2-2026\nNet interest income   200.48   215.29\n"
            "Core operating profit   160.43   170.78\nProfit after tax   117.46   123.59")
    data = {"company": {"currency_unit": "Rs. bn"}, "charts": {
        "quarter_labels": ["Q2FY25", "Q2FY26"], "revenue": [200.48, 215.29], "ebitda": [160.43, 170.78],
        "pat": [117.46, 123.59], "pat_margin_pct": [None, None]}}
    charts = check(data, text)["charts"]
    assert charts["revenue"] == [200.48, 215.29]
    assert (charts["revenue_label"], charts["ebitda_label"]) == ("Net interest income", "Operating profit")
    assert "pat_label" not in charts
    assert charts["pat_margin_pct"] == [None, None]         # PAT over net interest income is not a PAT margin


def test_margin_the_deck_prints_is_not_overwritten():
    """Its margin may be on revenue without other income, so ours comes out lower.
    Replacing it would also drop the quarters we cannot compute."""
    text = ("--- page 1 ---\n₹ in crore\nParticulars   Q4FY25   Q1FY26   Q2FY26\nTotal income   -   980   1,050\n"
            "EBITDA   -   245   273\nEBITDA margin   25.8%   26.1%   27.3%\nReturn on assets   3.8%   4.0%   4.2%")
    rows = [{"label": "Total Income", "values": ["1,050"]}, {"label": "EBITDA", "values": ["273"]}]
    printed = {**CRORE, "quarterly_financials": {"columns": ["Q2FY26"], "rows": rows + [
        {"label": "EBITDA Margin (%)", "values": ["27.3"]}]},
        "charts": {"quarter_labels": ["Q4FY25", "Q1FY26", "Q2FY26"], "revenue": [None, 980, 1050],
                   "ebitda": [None, 245, 273], "ebitda_margin_pct": [25.8, 26.1, 27.3]}}
    report = check(printed, text)
    assert report["quarterly_financials"]["rows"][2]["values"] == ["27.3"]
    assert report["charts"]["ebitda_margin_pct"] == [25.8, 26.1, 27.3]

    printed["quarterly_financials"]["rows"][2]["values"] = ["4.2"]          # return on assets, on the other hand
    printed["charts"]["ebitda_margin_pct"] = [3.8, 4.0, 4.2]
    report = check(printed, text)
    assert report["quarterly_financials"]["rows"][2]["values"] == ["26.0"]
    assert report["charts"]["ebitda_margin_pct"] == [None, 25.0, 26.0]


# ---------------------------------------------------------------------- prose

@pytest.mark.parametrize("before,figure,after", [
    ("Disbursements reached a high of Rs. 1,705 Mn during Q2FY27.", "Rs. 1,705 Mn",
     "Disbursements reached a high during Q2FY27."),
    ("Revenue grew by 15.8% YoY, driven by volumes.", "15.8%", "Revenue grew, driven by volumes."),
    ("PAT rose to Rs. 705 cr (+17% YoY) in Q2.", "+17%", "PAT rose to Rs. 705 cr in Q2."),
    ("An EBITDA margin of 59% was a record.", "59%", "An EBITDA margin of [not in source] was a record."),
    ("The bank has 7,246 branches.", "7,246", "The bank has [not in source] branches."),
])
def test_removing_a_figure_leaves_a_readable_sentence(before, figure, after):
    fig = next(f for f in figures_in(before) if f.text == figure)
    assert _remove(before, fig) == after


def test_prose_may_use_figures_computed_from_supported_ones():
    text = "--- page 1 ---\n₹ in million\nEBITDA margin   16.5%   16.1%\nRevenue   29,795   25,729"
    bullets = ["EBITDA margin expanded 40 bps to 16.5% from 16.1%.",
               "Revenue grew 15.8% to Rs. 29,795 mn from Rs. 25,729 mn.",
               "Revenue was about Rs. 30,000 mn, one of the top 3 results."]
    assert check({"summary_bullets": bullets}, text)["summary_bullets"] == bullets


def test_outlook_headline_and_risks_are_checked_too():
    data = {"company": {"headline": "PAT up 99%", "description": "Has 12,345 staff."},
            "outlook_valuation": "We expect growth of 18%.", "investment_risks": ["Debt is 4.4x EBITDA."]}
    report = check(data, "--- page 1 ---\nPAT 100")
    assert report["validation"]["figures_removed"] == 4
    assert report["outlook_valuation"] == "We expect growth."


# ------------------------------------------------------------------ other fields

def test_company_data_from_memory_is_removed_before_live_data_fills_it():
    text = "--- page 1 ---\nFace value of ₹2 per share\nMedian age 45 years"
    data = ground_company_data({"company": {"cmp": 1234.5}, "company_data": {"face_value": "2", "beta": "0.45"}},
                               Source(text))
    assert data["company_data"] == {"face_value": "2", "beta": None}
    assert data["company"]["cmp"] is None
    data["company_data"]["beta"], data["company"]["cmp"] = "1.12", 1300.0       # what Yahoo Finance adds
    report = validate_and_derive(data, Source(text))
    assert (report["company_data"]["beta"], report["company"]["cmp"]) == ("1.12", 1300.0)
    assert report["validation"]["figures_removed"] == 2


JSW_COVER = "--- page 1 ---\nBSE Limited   National Stock Exchange of India Limited\n" \
            "Scrip Code: 533148   Scrip Code: JSWENERGY- EQ\nSEC / JSWEL"


@pytest.mark.parametrize("nse", ["JSWENERGY", "JSWENERGY-EQ", "JSWENERGY- EQ", "jswenergy"])
def test_listing_codes_have_to_be_in_the_document(nse):
    company = {"nse_code": nse, "bse_code": "533148", "bloomberg_code": "JSWE IN"}
    report = check({"company": company}, JSW_COVER)
    assert [report["company"][k] for k in ("nse_code", "bse_code", "bloomberg_code")] == ["JSWENERGY", "533148", None]
    assert flagged(report) == {("Bloomberg code", "JSWE IN"): "not in source"}
    assert report["validation"]["figures_removed"] == 0         # a code is not a figure


def test_part_of_a_code_or_the_name_in_prose_is_not_the_code():
    company = {"nse_code": "HOMEFIRST", "bse_code": 53314, "bloomberg_code": "JSWE"}
    report = check({"company": company}, JSW_COVER + "\nHomeFirst lends to first-time buyers")
    assert [report["company"][k] for k in ("nse_code", "bse_code", "bloomberg_code")] == [None, None, None]


def test_a_printed_bloomberg_code_stays():
    report = check({"company": {"bloomberg_code": "JSW IN"}}, "--- page 1 ---\nBloomberg: JSW  IN   BSE: 533148")
    assert report["company"]["bloomberg_code"] == "JSW IN"


def test_peer_table_is_checked():
    data = {"peer_comparison": {"columns": ["Company", "P/E (x)"], "rows": [{"values": ["Peer A", "16.1"]},
                                                                           {"values": ["Peer B", "19.9"]}]}}
    report = check(data, "--- page 1 ---\nCompany   P/E (x)\nPeer A   16.1x")
    assert [r["values"] for r in report["peer_comparison"]["rows"]] == [["Peer A", "16.1"], ["Peer B", None]]


def test_plain_text_and_csv_documents_work():
    text = "Revenue\t5,361\t3,459\nPAT was Rs. 705 crore."
    report = check(table("Revenue", ["Q2FY26"], ["5,361"], key_highlights=["PAT was Rs. 705 crore."]), text)
    assert report["validation"]["figures_removed"] == 0


def test_without_a_source_only_the_arithmetic_is_checked(icici_data):
    del icici_data["validation"]        # the example's own record of its source check
    report = validate_and_derive(icici_data)
    assert "figures_checked" not in report["validation"]
    assert not flagged(report, "not in source", "wrong line item", "wrong period")


@pytest.mark.parametrize("data", [
    {}, {"company": "text", "charts": [], "financial_statements": 5},
    {"quarterly_financials": {"columns": None, "rows": [None, "x", {"label": None, "values": None},
                                                        {"label": 5, "values": [True, 1.5, {}, "—", "1,2,3"]}]}},
    {"summary_bullets": [None, 5, "₹ ( % ) 1,234,"], "charts": {"quarter_labels": None, "revenue": [None, "x", 7]}},
    {"company": {"currency_unit": 7}, "peer_comparison": {"columns": None, "rows": [{"values": None}, {"values": []}]},
     "shareholding": {"rows": [{"category": "FIIs", "values": ["47.9"]}]}},
])
def test_malformed_reports_do_not_crash(data):
    for text in ("", _fixture("homefirst_q2fy27_excerpt.txt")):
        check(data, text)


@pytest.mark.parametrize("text", ["(" * 300_000, "1,234.5   " * 60_000, "Rs. " * 100_000 + "5",
                                  "FY22   FY23   FY24\n" * 30_000])
def test_hostile_documents_are_indexed_in_reasonable_time(text):
    start = time.perf_counter()
    Source(compact_page(text))
    assert time.perf_counter() - start < 10     # seconds; quadratic patterns took minutes


def test_the_index_is_bounded(monkeypatch, caplog):
    """4.4 MB of "7 8 9" took 947 MB to index, and the function has 1 GB."""
    monkeypatch.setattr(grounding, "_MAX_NUMBERS", 100)
    source = Source("--- page 1 ---\nPAT   1,701.9\n" + "7 8 9 " * 1000)
    assert len(source.figures) < 100 and source.find(figures_in("1,701.9")[0])
    assert "first ones only" in caplog.text
