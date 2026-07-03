"""
app.py — Flask app: upload a company context document, get a research-report PDF.

Run:  .venv/bin/python app.py   (needs ANTHROPIC_API_KEY in .env or environment)
"""
import io
import os
import re
import tempfile

from dotenv import load_dotenv
from flask import Flask, request, send_file, send_from_directory, jsonify

load_dotenv()  # reads .env in this directory (GROQ_API_KEY=...)

from extractor import read_document, extract_report_data
from validator import validate_and_derive
from pdf_template import build_pdf

app = Flask(__name__, static_folder="static")

ALLOWED_EXTS = {".pdf", ".txt", ".csv", ".md", ".tsv"}


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/generate", methods=["POST"])
def generate():
    key = os.environ.get("GROQ_API_KEY", "")
    if not key or key.startswith("paste-"):
        return jsonify(error="GROQ_API_KEY is not set. Put it in financial-report-generator/.env"), 500

    company = (request.form.get("company") or "").strip()
    upload = request.files.get("document")
    if not company:
        return jsonify(error="Please enter a company name."), 400
    if not upload or not upload.filename:
        return jsonify(error="Please upload a context document (PDF, TXT or CSV)."), 400

    ext = os.path.splitext(upload.filename)[1].lower()
    if ext not in ALLOWED_EXTS:
        return jsonify(error=f"Unsupported file type '{ext}'. Use PDF, TXT, CSV or MD."), 400

    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            upload.save(tmp.name)
            tmp_path = tmp.name
        try:
            text = read_document(tmp_path)
        finally:
            os.unlink(tmp_path)

        data = extract_report_data(text, company)
        data = validate_and_derive(data)
        pdf_bytes = build_pdf(data)
    except Exception as e:  # surface a readable error to the UI
        return jsonify(error=f"{type(e).__name__}: {e}"), 500

    safe = re.sub(r"[^A-Za-z0-9]+", "_", company).strip("_") or "company"
    return send_file(io.BytesIO(pdf_bytes), mimetype="application/pdf",
                     as_attachment=True, download_name=f"{safe}_Research_Report.pdf")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=True)
