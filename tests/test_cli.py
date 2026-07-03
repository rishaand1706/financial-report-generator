"""Tests for the generate_report.py CLI (offline --from-json path only;
the LLM extraction path needs network and is covered by mocked API tests)."""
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
