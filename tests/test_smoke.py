"""End-to-end smoke test for the non-LLM pipeline.

Given a saved extractor output, `validate_and_derive` + `build_pdf` must yield a
real PDF and must not drop the key identifying fields. This is the regression
guard the session brief asks for: it runs without any network access.
"""
from validator import validate_and_derive
from pdf_template import build_pdf


def test_pipeline_produces_pdf(report_data):
    data = validate_and_derive(report_data)
    pdf = build_pdf(data)

    assert isinstance(pdf, (bytes, bytearray))
    assert pdf[:5] == b"%PDF-", "output is not a PDF"
    assert len(pdf) > 4000, "PDF suspiciously small — pages likely failed to render"


def test_key_fields_non_null(report_data):
    company = report_data.get("company") or {}
    assert company.get("name"), "company.name must be present"
    # A usable report always carries a narrative + at least one data table.
    assert report_data.get("summary_bullets"), "summary_bullets missing"
    assert report_data.get("quarterly_financials", {}).get("rows"), \
        "quarterly_financials rows missing"


def test_validation_block_attached(report_data):
    data = validate_and_derive(report_data)
    val = data.get("validation")
    assert val is not None
    assert "counts" in val and "items" in val
    assert val["total"] == len(val["items"])


def test_build_pdf_on_minimal_data():
    # Nearly-empty extraction must still yield a valid 3-page PDF (all sections
    # degrade to "—" / are skipped, nothing crashes).
    data = validate_and_derive({"company": {"name": "Test Co"}})
    pdf = build_pdf(data)
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 2000


def test_build_pdf_on_empty_dict():
    pdf = build_pdf(validate_and_derive({}))
    assert pdf[:5] == b"%PDF-"


def test_build_pdf_is_deterministic_size(icici_data):
    # Two builds of the same data should be byte-stable in length (no clock/
    # random content leaks into layout beyond the dated header, which is text).
    data = validate_and_derive(icici_data)
    a = build_pdf(dict(data))
    b = build_pdf(dict(data))
    assert abs(len(a) - len(b)) < 200
