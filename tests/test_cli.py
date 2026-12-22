"""Tests for the generate_report.py CLI (offline --from-json path only;
the LLM extraction path needs network and is covered by mocked API tests)."""
import json
import os

import generate_report

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "examples", "ICICI_Bank_Research_Report.json")


def test_from_json_renders_pdf(tmp_path, monkeypatch):
    out = tmp_path / "report.pdf"
    monkeypatch.setattr("sys.argv", ["generate_report.py", "--from-json", FIXTURE, str(out)])
    rc = generate_report.main()
    assert rc == 0
    assert out.exists()
    assert out.read_bytes()[:5] == b"%PDF-"
    # sidecar JSON is written next to the PDF
    assert (tmp_path / "report.json").exists()


def test_from_json_default_output_path(tmp_path, monkeypatch):
    src = tmp_path / "data.json"
    src.write_text(open(FIXTURE).read())
    monkeypatch.setattr("sys.argv", ["generate_report.py", "--from-json", str(src)])
    rc = generate_report.main()
    assert rc == 0
    assert (tmp_path / "data.pdf").exists()


def test_from_json_does_not_overwrite_input(tmp_path, monkeypatch):
    # --from-json with no explicit out arg must not clobber the source JSON.
    src = tmp_path / "data.json"
    original = open(FIXTURE).read()
    src.write_text(original)
    monkeypatch.setattr("sys.argv", ["generate_report.py", "--from-json", str(src)])
    rc = generate_report.main()
    assert rc == 0
    assert src.read_text() == original, "input JSON was overwritten"
    assert (tmp_path / "data.pdf").exists()


def test_no_args_prints_usage(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["generate_report.py"])
    rc = generate_report.main()
    assert rc == 1
    assert "Usage" in capsys.readouterr().out


def test_document_figures_are_checked_and_the_record_survives_a_re_render(tmp_path, monkeypatch, capsys):
    doc = tmp_path / "deck.txt"
    doc.write_text("Revenue of Rs. 5,361 cr", encoding="utf-8")
    monkeypatch.setattr(generate_report, "extract_report_data", lambda text, company: {
        "company": {"name": company}, "summary_bullets": ["Revenue was Rs. 5,361 cr.", "PAT was Rs. 999 cr."]})
    monkeypatch.setattr("sys.argv", ["generate_report.py", "JSW Energy", str(doc), str(tmp_path / "r.pdf")])
    assert generate_report.main() == 0
    saved = json.loads((tmp_path / "r.json").read_text())
    assert saved["summary_bullets"] == ["Revenue was Rs. 5,361 cr.", "PAT was [not in source]."]
    assert (saved["validation"]["figures_checked"], saved["validation"]["figures_removed"]) == (2, 1)

    monkeypatch.setattr("sys.argv", ["generate_report.py", "--from-json", str(tmp_path / "r.json"), str(tmp_path / "again.pdf")])
    assert generate_report.main() == 0
    again = json.loads((tmp_path / "again.json").read_text())["validation"]
    assert again["counts"] == {"not in source": 1} and again["figures_checked"] == 2


def test_failed_extraction_is_reported(tmp_path, monkeypatch, capsys):
    def fail(text, company):
        raise generate_report.ExtractionError("no key")
    doc = tmp_path / "d.txt"
    doc.write_text("Revenue 1")
    monkeypatch.setattr(generate_report, "extract_report_data", fail)
    monkeypatch.setattr("sys.argv", ["generate_report.py", "X", str(doc)])
    assert generate_report.main() == 2
    assert "no key" in capsys.readouterr().err
