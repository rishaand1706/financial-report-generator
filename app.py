"""app.py — Flask API: upload a company context document, get a research-report PDF.

Endpoints
---------
GET  /                 serves the bundled static UI (owner's SPA), if present
GET  /api/health       liveness + which server LLM keys (Gemini, Groq) are configured
POST /api/generate     multipart {company, document} -> application/pdf
POST /api/sample/<id>  runs the same pipeline on a bundled sample deck (optional api_key)
POST /generate         legacy alias of /api/generate (kept for the old UI)

CORS is enabled (configurable via CORS_ORIGINS) so a separately-hosted
single-page frontend can call the API directly. Errors are always returned as
JSON: ``{"error": "..."}`` with an appropriate status code.

Run:  .venv/bin/python app.py   (needs GEMINI_API_KEY or GROQ_API_KEY in .env or the environment)
"""
from __future__ import annotations

import io
import os
import re
import tempfile
from typing import Tuple

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request, send_file, send_from_directory

load_dotenv()  # reads .env in this directory (GEMINI_API_KEY=..., GROQ_API_KEY=...)

from extractor import ExtractionError, configured_providers, extract_report_data, read_document
from grounding import Source
from market_data import enrich as enrich_market_data
from pdf_template import build_pdf
from validator import ground_company_data, validate_and_derive

ALLOWED_EXTS = {".pdf", ".txt", ".csv", ".md", ".tsv"}
# Vercel refuses request bodies over 4.5 MB (decimal) before they reach this app.
# static/index.html knows the limit too, and reads larger PDFs in the browser.
MAX_UPLOAD_MB = float(os.environ.get("MAX_UPLOAD_MB", "4.5"))
CORS_ORIGINS = os.environ.get("CORS_ORIGINS", "")
# Parsed allowlist. Default is empty → same-origin only (no CORS headers), which
# is correct when this app serves its own SPA. Set CORS_ORIGINS to "*" to allow
# any origin, or to a comma-separated list to reflect only matching Origins (a
# comma-joined value is invalid per the CORS spec and rejected by browsers).
_ALLOWED_ORIGINS = {o.strip() for o in CORS_ORIGINS.split(",") if o.strip()}

# Bundled sample inputs, so a visitor can see a real report without uploading
# anything: id -> (company name, file in samples/). The files are public results
# disclosures; vercel.json ships samples/ with the function.
SAMPLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")
SAMPLES = {
    "icici-bank": ("ICICI Bank", "ICICI_Bank_Q2FY26.txt"),
}

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = int(MAX_UPLOAD_MB * 1_000_000)


# --------------------------------------------------------------------- CORS

@app.after_request
def _add_cors_headers(resp: Response) -> Response:
    """Attach CORS headers so a cross-origin SPA can call the API.

    Emits ``Access-Control-Allow-Origin: *`` when configured with ``*``;
    otherwise reflects the request's Origin only when it is in the allowlist.
    """
    if "*" in _ALLOWED_ORIGINS:
        resp.headers["Access-Control-Allow-Origin"] = "*"
    else:
        origin = request.headers.get("Origin")
        if origin and origin in _ALLOWED_ORIGINS:
            resp.headers["Access-Control-Allow-Origin"] = origin
        # Append (not overwrite) so an existing Vary (e.g. Accept-Encoding) survives.
        existing = resp.headers.get("Vary")
        if not existing:
            resp.headers["Vary"] = "Origin"
        elif "origin" not in existing.lower():
            resp.headers["Vary"] = f"{existing}, Origin"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
    resp.headers["Access-Control-Max-Age"] = "3600"
    return resp


# ------------------------------------------------------------------- errors

@app.errorhandler(413)
def _too_large(_e) -> Tuple[Response, int]:
    return jsonify(error=f"Uploaded file is too large (max {MAX_UPLOAD_MB:g} MB)."), 413


@app.errorhandler(404)
def _not_found(_e) -> Tuple[Response, int]:
    return jsonify(error="Not found."), 404


@app.errorhandler(405)
def _method_not_allowed(_e) -> Tuple[Response, int]:
    return jsonify(error="Method not allowed."), 405


# ------------------------------------------------------------------- helpers

def _safe_filename(company: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", company).strip("_") or "company"


def _build_report_pdf(company: str, upload, api_key: str = None) -> bytes:
    """Read the upload, run extraction + validation + rendering, return PDF bytes.

    ``api_key`` is an optional per-request Gemini or Groq key; falls back to the
    server's ``GEMINI_API_KEY``, then ``GROQ_API_KEY``. Raises ValueError for bad
    user input and ExtractionError for LLM failures; the caller maps these to
    HTTP status codes.
    """
    ext = os.path.splitext(upload.filename)[1].lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Use PDF, TXT, CSV or MD.")

    fd, tmp_path = tempfile.mkstemp(suffix=ext)
    os.close(fd)
    try:
        upload.save(tmp_path)
        text = read_document(tmp_path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)

    return _report_from_text(text, company, api_key=api_key)


def _report_from_text(text: str, company: str, api_key: str = None) -> bytes:
    """Extraction + live market data + validation + rendering, return PDF bytes.

    ``text`` is kept for validation: every figure in the report has to be in it."""
    source = Source(text)
    data = extract_report_data(text, company, api_key=api_key)
    data = ground_company_data(data, source)   # before Yahoo fills the blanks
    data = enrich_market_data(data)            # best-effort live Company Data / CMP
    data = validate_and_derive(data, source)
    return build_pdf(data)


def _no_key_error():
    """400 response when neither the form nor the server supplies an LLM key, else None."""
    api_key = (request.form.get("api_key") or "").strip() or None
    if not api_key and not configured_providers():
        return jsonify(error="No API key: enter one in the form, or set GEMINI_API_KEY "
                             "or GROQ_API_KEY on the server."), 400
    return None


def _generate() -> Response:
    """Shared handler for the generate endpoints."""
    company = (request.form.get("company") or "").strip()
    upload = request.files.get("document")
    api_key = (request.form.get("api_key") or "").strip() or None
    missing_key = _no_key_error()
    if missing_key:
        return missing_key
    if not company:
        return jsonify(error="Please provide a company name."), 400
    if not upload or not upload.filename:
        return jsonify(error="Please upload a context document (PDF, TXT, CSV or MD)."), 400

    return _report_response(company, lambda: _build_report_pdf(company, upload, api_key=api_key))


def _generate_sample(sample_id: str) -> Response:
    """Run the full pipeline on a bundled sample deck: no upload needed."""
    if sample_id not in SAMPLES:
        return jsonify(error="Unknown sample."), 404
    missing_key = _no_key_error()
    if missing_key:
        return missing_key
    api_key = (request.form.get("api_key") or "").strip() or None
    company, filename = SAMPLES[sample_id]
    path = os.path.join(SAMPLES_DIR, filename)
    return _report_response(company, lambda: _report_from_text(read_document(path), company, api_key=api_key))


def _report_response(company: str, make_pdf) -> Response:
    """Call ``make_pdf`` and map its failures to JSON errors, or return the PDF."""
    try:
        pdf_bytes = make_pdf()
    except ValueError as e:                      # bad input (extension, empty doc)
        return jsonify(error=str(e)), 400
    except ExtractionError as e:                  # LLM / upstream failure
        return jsonify(error=str(e)), 502
    except Exception as e:                        # anything else: readable 500
        return jsonify(error=f"{type(e).__name__}: {e}"), 500

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"{_safe_filename(company)}_Research_Report.pdf",
    )


# -------------------------------------------------------------------- routes

@app.route("/")
def index():
    """Serve the SPA if the owner has bundled one; otherwise a JSON hint."""
    static_dir = app.static_folder or ""
    if os.path.exists(os.path.join(static_dir, "index.html")):
        return send_from_directory(static_dir, "index.html")
    return jsonify(
        service="financial-report-generator",
        endpoints=["GET /api/health", "POST /api/generate"],
    )


@app.route("/api/health")
def health():
    providers = configured_providers()
    return jsonify(status="ok", gemini_key_configured="gemini" in providers,
                   groq_key_configured="groq" in providers)


@app.route("/api/generate", methods=["POST", "OPTIONS"])
def api_generate():
    if request.method == "OPTIONS":
        return ("", 204)
    return _generate()


@app.route("/api/sample/<sample_id>", methods=["POST", "OPTIONS"])
def api_sample(sample_id):
    if request.method == "OPTIONS":
        return ("", 204)
    return _generate_sample(sample_id)


@app.route("/generate", methods=["POST", "OPTIONS"])
def generate():
    """Legacy alias kept so the previous UI keeps working."""
    if request.method == "OPTIONS":
        return ("", 204)
    return _generate()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    app.run(host="127.0.0.1", port=port, debug=True)
