"""API tests for app.py using Flask's test client.

The Groq call is monkeypatched to return a committed fixture, so the whole
request/response path (validation, PDF assembly, CORS, error mapping) is
exercised without any network access.
"""
import io
import json
import os

import pytest

import app as app_module

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()


@pytest.fixture
def fake_extract(monkeypatch):
    with open(os.path.join(ROOT, "examples", "ICICI_Bank_Research_Report.json")) as f:
        data = json.load(f)

    def _fake(text, company, api_key=None):
        d = dict(data)
        d["company"] = dict(d.get("company") or {})
        d["company"]["name"] = company
        return d

    monkeypatch.setattr(app_module, "extract_report_data", _fake)
    return _fake


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["groq_key_configured"] is True


def test_cors_default_is_same_origin(client):
    # Secure default: no wildcard Allow-Origin is emitted unless configured.
    r = client.get("/api/health")
    assert r.headers.get("Access-Control-Allow-Origin") is None
    assert "POST" in r.headers.get("Access-Control-Allow-Methods", "")


def test_cors_wildcard_when_configured(client, monkeypatch):
    monkeypatch.setattr(app_module, "_ALLOWED_ORIGINS", {"*"})
    r = client.get("/api/health")
    assert r.headers.get("Access-Control-Allow-Origin") == "*"


def test_cors_reflects_allowed_origin(client, monkeypatch):
    monkeypatch.setattr(app_module, "_ALLOWED_ORIGINS",
                        {"https://a.example.com", "https://b.example.com"})
    r = client.get("/api/health", headers={"Origin": "https://b.example.com"})
    assert r.headers.get("Access-Control-Allow-Origin") == "https://b.example.com"
    assert "Origin" in r.headers.get("Vary", "")


def test_cors_denies_unlisted_origin(client, monkeypatch):
    monkeypatch.setattr(app_module, "_ALLOWED_ORIGINS", {"https://a.example.com"})
    r = client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    # No allow-origin header echoed for a disallowed origin.
    assert r.headers.get("Access-Control-Allow-Origin") is None


def test_preflight_options(client, monkeypatch):
    monkeypatch.setattr(app_module, "_ALLOWED_ORIGINS", {"*"})
    r = client.open("/api/generate", method="OPTIONS")
    assert r.status_code == 204
    assert r.headers.get("Access-Control-Allow-Origin") == "*"


def test_generate_requires_company(client):
    r = client.post("/api/generate", data={"document": (io.BytesIO(b"x"), "d.txt")})
    assert r.status_code == 400
    assert "company" in r.get_json()["error"].lower()


def test_generate_requires_document(client):
    r = client.post("/api/generate", data={"company": "ICICI Bank"})
    assert r.status_code == 400


def test_generate_rejects_bad_extension(client, fake_extract):
    r = client.post("/api/generate", data={
        "company": "ICICI Bank",
        "document": (io.BytesIO(b"binary"), "d.exe"),
    }, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "unsupported" in r.get_json()["error"].lower()


def test_generate_returns_pdf(client, fake_extract):
    r = client.post("/api/generate", data={
        "company": "ICICI Bank",
        "document": (io.BytesIO(b"Revenue 100 PAT 20"), "d.txt"),
    }, content_type="multipart/form-data")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"
    assert r.data[:5] == b"%PDF-"
    assert "ICICI_Bank" in r.headers.get("Content-Disposition", "")


def test_legacy_generate_alias(client, fake_extract):
    r = client.post("/generate", data={
        "company": "ICICI Bank",
        "document": (io.BytesIO(b"Revenue 100"), "d.txt"),
    }, content_type="multipart/form-data")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"


def test_health_reports_a_misnamed_gemini_key_as_gemini(client, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "AQ.Misnamed")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    body = client.get("/api/health").get_json()
    assert body["gemini_key_configured"] is True
    assert body["groq_key_configured"] is False


def test_missing_key_returns_400(client, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r = client.post("/api/generate", data={
        "company": "X",
        "document": (io.BytesIO(b"data"), "d.txt"),
    }, content_type="multipart/form-data")
    assert r.status_code == 400
    assert "GROQ_API_KEY" in r.get_json()["error"]


def test_api_key_in_form_allows_generation(client, monkeypatch, fake_extract):
    # With no server key, a key supplied in the form should unblock generation.
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    r = client.post("/api/generate", data={
        "company": "ICICI Bank",
        "document": (io.BytesIO(b"Revenue 100 PAT 20"), "d.txt"),
        "api_key": "gsk_user_supplied_key",
    }, content_type="multipart/form-data")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"


def test_unknown_route_returns_json_404(client):
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert r.get_json()["error"] == "Not found."


def test_wrong_method_returns_json_405(client):
    r = client.get("/api/generate")  # only POST/OPTIONS allowed
    assert r.status_code == 405
    assert "error" in r.get_json()


def test_index_serves_something(client):
    r = client.get("/")
    assert r.status_code == 200


def test_extraction_error_maps_to_502(client, monkeypatch, fake_extract):
    def _boom(text, company, api_key=None):
        raise app_module.ExtractionError("upstream down")
    monkeypatch.setattr(app_module, "extract_report_data", _boom)
    r = client.post("/api/generate", data={
        "company": "X",
        "document": (io.BytesIO(b"data"), "d.txt"),
    }, content_type="multipart/form-data")
    assert r.status_code == 502
    assert "upstream down" in r.get_json()["error"]


# ------------------------------------------------------------ bundled sample

def test_sample_runs_pipeline_on_bundled_deck(client, monkeypatch, fake_extract):
    seen = {}

    def _spy(text, company, api_key=None):
        seen["text"], seen["company"] = text, company
        return fake_extract(text, company, api_key)

    monkeypatch.setattr(app_module, "extract_report_data", _spy)
    r = client.post("/api/sample/icici-bank")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"
    assert r.data[:5] == b"%PDF-"
    assert "ICICI_Bank" in r.headers.get("Content-Disposition", "")
    assert seen["company"] == "ICICI Bank"
    assert "Net interest income" in seen["text"]      # the real deck, not a stub


def test_sample_passes_form_key_through(client, monkeypatch, fake_extract):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    seen = {}

    def _spy(text, company, api_key=None):
        seen["key"] = api_key
        return fake_extract(text, company, api_key)

    monkeypatch.setattr(app_module, "extract_report_data", _spy)
    r = client.post("/api/sample/icici-bank", data={"api_key": "AQ.visitor"})
    assert r.status_code == 200
    assert seen["key"] == "AQ.visitor"


def test_unknown_sample_is_404(client):
    r = client.post("/api/sample/nope")
    assert r.status_code == 404
    assert "error" in r.get_json()


def test_sample_without_any_key_is_400(client, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    r = client.post("/api/sample/icici-bank")
    assert r.status_code == 400


def test_sample_extraction_error_maps_to_502(client, monkeypatch):
    def _boom(text, company, api_key=None):
        raise app_module.ExtractionError("upstream down")

    monkeypatch.setattr(app_module, "extract_report_data", _boom)
    r = client.post("/api/sample/icici-bank")
    assert r.status_code == 502


def test_samples_ship_with_the_vercel_function():
    with open(os.path.join(ROOT, "vercel.json")) as f:
        include = json.load(f)["functions"]["api/index.py"]["includeFiles"]
    assert "samples" in include
    with open(os.path.join(ROOT, ".vercelignore")) as f:
        ignored = {line.strip().rstrip("/") for line in f if line.strip() and not line.startswith("#")}
    assert "samples" not in ignored
    for _company, filename in app_module.SAMPLES.values():
        assert os.path.isfile(os.path.join(app_module.SAMPLES_DIR, filename))


def test_index_offers_the_sample_button(client):
    html = client.get("/").get_data(as_text=True)
    assert 'id="try"' in html
    assert "/api/sample/icici-bank" in html


# --------------------------------------------------- figures checked against the upload

def test_report_figures_are_checked_against_the_uploaded_text(client, monkeypatch):
    """The upload's text reaches the validator, and Yahoo's figures are not held to it."""
    monkeypatch.setattr(app_module, "extract_report_data", lambda text, company, api_key=None: {
        "company": {"name": company, "currency_unit": "Rs. cr"},
        "company_data": {"face_value": "10", "beta": "0.9"},
        "key_highlights": ["PAT rose to Rs. 705 cr.", "Capex was Rs. 1,000 cr."]})

    def yahoo(data):
        assert data["company_data"] == {"face_value": None, "beta": None}       # not in the upload
        data["company_data"]["beta"] = "1.12"
        return data

    rendered = {}
    monkeypatch.setattr(app_module, "enrich_market_data", yahoo)
    monkeypatch.setattr(app_module, "build_pdf", lambda data: rendered.update(data) or b"%PDF-")
    r = client.post("/api/generate", data={
        "company": "JSW Energy", "document": (io.BytesIO("PAT of ₹705 crore".encode()), "d.txt"),
    }, content_type="multipart/form-data")
    assert r.status_code == 200
    assert rendered["company_data"]["beta"] == "1.12"
    assert rendered["key_highlights"] == ["PAT rose to Rs. 705 cr.", "Capex was [not in source]."]
    assert {f["reported"] for f in rendered["validation"]["flagged"]} == {"10", "0.9", "Rs. 1,000 cr"}


def test_bundled_sample_is_in_the_layout_format():
    """samples/ holds page grids, so the button shows what uploading the PDF gives."""
    text = app_module.read_document(os.path.join(app_module.SAMPLES_DIR, "ICICI_Bank_Q2FY26.txt"))
    assert "(₹ billion)   FY2025   Q2-2025   H1-2025   Q1-2026   Q2-2026   H1-2026   Q2-o-Q2" in text
    assert "Net interest income   811.65   200.48¹   396.01   216.35¹   215.29¹   431.64   7.4%" in text
