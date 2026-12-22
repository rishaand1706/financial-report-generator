"""The benchmark's truth files and scorer. No deck and no model is needed here."""
import hashlib
import importlib.util
import json
import os

import pytest
from reportlab.pdfgen import canvas

import app as app_module
from grounding import Source
from validator import ground_company_data, validate_and_derive

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")

_spec = importlib.util.spec_from_file_location("score", os.path.join(ROOT, "benchmark", "score.py"))
score = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(score)

TRUTH = score.load_truth()


def _live_report():
    with open(os.path.join(FIXTURES, "homefirst_live_2026-12-22.json"), encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- truth files

@pytest.mark.parametrize("name", TRUTH)
def test_truth_file_can_be_checked_by_hand(name):
    truth = TRUTH[name]
    assert 15 <= len(truth["figures"]) <= 25
    assert len(truth["sha256"]) == 64 and truth["deck"].endswith(".pdf") and truth["slide_number"]
    assert len({f["name"] for f in truth["figures"]}) == len(truth["figures"])
    for f in truth["figures"]:
        for figure in [f] + ([f["or"]] if "or" in f else []):
            assert 1 <= figure["page"] <= truth["pages"], f["name"]
        assert f["metric"] in score.METRICS and score.period(f["period"]), f["name"]
        assert isinstance(f["value"], (int, float)) or f["why"], f["name"]


def test_there_is_a_truth_file_for_each_deck():
    assert [n.split("_")[0] for n in TRUTH] == ["homefirst", "icici", "jsw", "ltts"]


# ----------------------------------------------------------- periods and labels

@pytest.mark.parametrize("wanted,column,metric,same", [
    ("Q2FY27", "Q2 FY27", "pat", True), ("Q2FY27", "Q2-2027", "pat", True), ("Q2FY27", "2QFY27", "pat", True),
    ("Q2FY27", "Q1FY27", "pat", False), ("Q2FY27", "H1FY27", "pat", False), ("Q2FY27", "Sep-26", "pat", True),
    ("Sep-26", "Q2FY27", "net_worth", True), ("Sep-26", "H1FY27", "net_worth", True),
    ("Sep-25", "Sep 30, 2025", "deposits", True), ("Sep-25", "30 Sep 2025", "deposits", True),
    ("Sep-25", "Sep 30, 2024", "deposits", False), ("FY26", "FY26A", "pat", True), ("FY26", "Mar'26", "net_worth", True),
    ("FY26", "YoY Growth (%)", "pat", False), ("H1FY26", "1HFY26", "pat", True),
])
def test_periods(wanted, column, metric, same):
    assert score.same_period(wanted, column, metric) is same


@pytest.mark.parametrize("label,metric", [
    ("Profit After Tax (PAT)", "pat"), ("Adj. PAT", "pat"), ("Net Profit", "pat"), ("Diluted EPS2 (Rs)", "eps"),
    ("Gross Stage 3 (%)", "gnpa"), ("CET-1 ratio (%)", "cet1"), ("Net Debt / EBITDA (x)", "nd_ebitda"),
    ("Shareholders' Funds", "net_worth"), ("Loan disbursals", "disbursement"), ("Total Revenue (Rs cr)", "revenue")])
def test_labels(label, metric):
    assert score.re.fullmatch(score.METRICS[metric], score.plain(label))


@pytest.mark.parametrize("label,metric", [
    ("Net Income", "revenue"), ("Cash PAT", "pat"), ("PAT Margin (%)", "pat"), ("Net Total Income", "total_income_only"),
    ("PAT Growth (%)", "pat"), ("Net Interest Income", "revenue")])
def test_labels_of_other_items(label, metric):
    assert not score.re.fullmatch(score.METRICS[metric], score.plain(label))


# -------------------------------------------------------------------- verdicts

def _judge(report, metric, value, unit="Rs. mn", period="Q2FY27", **more):
    report = {"company": {"currency_unit": "Rs. mn"}, **report}
    return score.judge(report, {"metric": metric, "value": value, "unit": unit, "period": period, "page": 1, **more})[0]


def _row(label, value, column="Q2FY27"):
    return {"quarterly_financials": {"columns": [column], "rows": [{"label": label, "values": [value]}]}}


@pytest.mark.parametrize("shown,verdict", [
    ("1,701.9", "exact"), ("1,702", "exact"), ("1,701.90", "exact"), ("1,703", "wrong"), ("17,019", "wrong"), (None, "missing")])
def test_table_cell(shown, verdict):
    assert _judge(_row("PAT", shown), "pat", 1701.9) == verdict


def test_units_are_converted():
    crore = {"company": {"currency_unit": "Rs. cr"}, **_row("PAT", "170.2")}
    assert score.judge(crore, {"metric": "pat", "value": 1701.9, "unit": "Rs. mn", "period": "Q2FY27"})[0] == "exact"
    assert _judge(_row("PAT", "170.2"), "pat", 1701.9) == "wrong"


def test_extra_digits_are_wrong_except_in_a_computed_margin():
    assert _judge(_row("NIM (%)", "4.272"), "nim", 4.27, "%") == "wrong"
    assert _judge(_row("EBITDA Margin (%)", "59.3"), "ebitda_margin", 59, "%") == "exact"


def test_one_wrong_place_outweighs_a_right_one():
    report = {**_row("PAT", "1,701.9"), "charts": {"quarter_labels": ["Q2FY27"], "pat": [1598.5]}}
    assert _judge(report, "pat", 1701.9) == "wrong"


def test_either_basis_is_right():
    figure = {"or": {"value": 133.57, "page": 42, "basis": "consolidated"}}
    for shown, verdict in (("123.59", "exact"), ("133.57", "exact"), ("127.68", "wrong")):
        assert _judge(_row("PAT", shown), "pat", 123.59, **figure) == verdict


def test_figure_the_deck_does_not_give_must_stay_blank():
    assert _judge(_row("EPS (Rs)", None, "FY23"), "eps", None, "Rs", "FY23") == "exact"
    assert _judge(_row("EPS (Rs)", "26.0", "FY23"), "eps", None, "Rs", "FY23") == "wrong"


def test_bare_margin_row_belongs_to_the_row_above():
    rows = [{"label": "EBITDA", "values": ["4,908"]}, {"label": "Margin (%)", "values": ["16.5"]}]
    assert _judge({"quarterly_financials": {"columns": ["Q2FY27"], "rows": rows}}, "ebitda_margin", 16.5, "%") == "exact"


@pytest.mark.parametrize("sentence,verdict", [
    ("Disbursements reached Rs. 17,048 mn.", "exact"), ("Disbursements reached ₹1,705 crore.", "exact"),
    ("Disbursements reached Rs. 1,705 Mn.", "wrong"),           # the live report's unit slip
    ("Disbursements reached a high.", "missing"), ("AUM reached Rs. 17,048 mn.", "missing")])
def test_sentences_count_when_no_table_has_the_figure(sentence, verdict):
    assert _judge({"key_highlights": [sentence]}, "disbursement", 17048) == verdict


# --------------------------------------------------- the live report, before and after

def test_live_home_first_report_before_and_after_the_source_check():
    truth = TRUTH["homefirst_q2fy27"]
    before = score.count(score.score(validate_and_derive(_live_report()), truth))
    with open(os.path.join(FIXTURES, "homefirst_q2fy27_excerpt.txt"), encoding="utf-8") as f:
        source = Source(f.read())
    after = score.count(score.score(validate_and_derive(ground_company_data(_live_report(), source), source), truth))
    assert before == {"exact": 20, "wrong": 5, "missing": 0}        # the chart fix alone already helps
    assert after == {"exact": 24, "wrong": 0, "missing": 1}


# ---------------------------------------------------------------- command line

def test_saved_report_is_scored_without_a_key(capsys):
    path = os.path.join(FIXTURES, "homefirst_live_2026-12-22.json")
    assert score.main(["--report", f"homefirst={path}"]) == 0
    out = capsys.readouterr().out
    assert "19/25" in out and "76% exact" in out
    assert "Disbursement, Q2FY27 — report Rs. 1,705 mn (Key highlights 2), deck 17,048 Rs. mn (p. 3)" in out


@pytest.fixture
def tiny_deck(tmp_path, monkeypatch):
    """A one-page deck with a truth file of its own, and the app with a stand-in model."""
    path = tmp_path / "decks" / "renamed.pdf"
    path.parent.mkdir()
    c = canvas.Canvas(str(path), pagesize=(960, 540))
    c.drawString(40, 400, "Profit after tax of Rs. 705 crore in Q2FY26")
    c.save()
    truth = {"company": "JSW Energy", "deck": "JSW.pdf", "pages": 1, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
             "figures": [{"name": "PAT", "metric": "pat", "period": "Q2FY26", "value": 705, "unit": "Rs. cr", "page": 1}]}
    monkeypatch.setattr(score, "load_truth", lambda only=None: {"tiny": truth})
    monkeypatch.setattr(app_module, "build_pdf", app_module.build_pdf)      # undone after the test
    monkeypatch.setattr(app_module, "extract_report_data", lambda text, company, api_key=None: {
        "company": {"name": company, "currency_unit": "Rs. cr"}, **_row("PAT", "705", "Q2FY26")})
    return str(path.parent)


def test_app_is_run_timed_and_saved(tiny_deck, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.secret-value")
    assert score.main(["--decks", tiny_deck, "--runs", "2", "--save", str(tmp_path / "saved")]) == 0
    out = capsys.readouterr().out
    assert out.count("1/1") == 2 and "100% exact" in out and "slowest:" in out
    assert "secret-value" not in out
    assert sorted(os.listdir(tmp_path / "saved")) == ["tiny_run1.json", "tiny_run2.json"]


def test_failed_report_counts_against_the_app(tiny_deck, monkeypatch, capsys):
    def fail(text, company, api_key=None):
        raise app_module.ExtractionError("model is busy")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(app_module, "extract_report_data", fail)
    assert score.main(["--decks", tiny_deck]) == 1
    out = capsys.readouterr().out
    assert "no report: ExtractionError: model is busy" in out and "0% exact" in out


def test_missing_key_and_missing_deck_are_explained(tiny_deck, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert score.main(["--decks", tiny_deck]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    assert score.main(["--decks", str(tmp_path / "nowhere")]) == 2
    assert "skipped: JSW.pdf is not in" in capsys.readouterr().out
