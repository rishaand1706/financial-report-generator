# Financial Research Report Generator

Upload a company's financial context document (results presentation PDF, TXT, CSV, MD)
and get back a downloadable, auto-filled **Geojit-style equity research report PDF** —
tables, narrative sections, and charts included.

## How it works

```
Upload (PDF/TXT/CSV) ──► extractor.py ──► LLM (Groq) fills the report schema (JSON)
                                              │
static/index.html  ◄── app.py (Flask) ◄── pdf_template.py + charts.py ──► final PDF
```

1. **Extraction** — `extractor.py` pulls text from the upload (PyMuPDF for PDFs) and
   sends it to an LLM via the Groq API with a strict JSON spec. The model returns
   structured tables *and* written narrative (headline, summary bullets, outlook
   paragraph, key highlights) plus numeric series for charts.
2. **PDF generation** — `pdf_template.py` (ReportLab) renders a 3-page report that
   mirrors the sample's section order: masthead + rating box, key-changes strip,
   company data / shareholding / price performance / financial summary,
   outlook & valuation, quarterly financials → key highlights + charts + change in
   estimates → full financial statements + rating criteria + disclaimer.
   `charts.py` (matplotlib) draws revenue / EBITDA / PAT bar+line charts and a
   segment-mix donut.
   An optional **4th page** (investment rationale, valuation multiples, peer
   comparison) is appended only when the source document yields that data.
3. **Missing data** — any field the model can't find is `null` and renders as "—";
   whole sections (estimate changes, segment chart, page 4, etc.) are skipped when empty.

## Where the template fields are defined

**`report_schema.py`** — single source of truth. `REPORT_JSON_SPEC` lists every field
the PDF can render, and is embedded verbatim in the extraction prompt. To add a field:
add it to the spec, then render it in `pdf_template.py`. Statement tables are generic
`{columns, rows:[{label, values}]}` blocks, so new companies/industries (banks vs
industrials vs IT) work without code changes.

## Run it

```bash
cd financial-report-generator
python3 -m venv .venv
.venv/bin/pip install flask groq pymupdf matplotlib reportlab python-dotenv

# put your key in .env:
echo 'GROQ_API_KEY=gsk_your_key_here' > .env

.venv/bin/python app.py        # then open http://127.0.0.1:5050
```

Enter a company name, choose a document, click **Generate & Download PDF**.

### CLI (no UI)

```bash
.venv/bin/python generate_report.py "ICICI Bank" ~/Downloads/"ICICI Q2FY26.pdf" examples/icici.pdf
```

Also writes the extracted JSON next to the PDF so you can inspect/debug the mapping.

To re-render a PDF from a saved extractor JSON **without calling the LLM**
(offline; handy when the Groq API is unavailable or for iterating on the
template):

```bash
.venv/bin/python generate_report.py --from-json examples/ICICI_Bank_Research_Report.json out.pdf
```

## HTTP API

The Flask app exposes a small JSON/PDF API (CORS-enabled, so a separately
hosted single-page frontend can call it):

| Method & path | Body | Returns |
|---|---|---|
| `GET /api/health` | — | `{"status":"ok","groq_key_configured":bool}` |
| `POST /api/generate` | multipart `company`, `document` | `application/pdf` (attachment) |
| `POST /generate` | same as above | legacy alias of `/api/generate` |

Errors are always JSON: `{"error": "..."}` with `400` (bad input), `413` (file
too large), `502` (LLM/upstream failure) or `500`.

## Configuration (env vars / .env)

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | — | **required** |
| `REPORT_MODEL` | `llama-3.3-70b-versatile` | Groq model for extraction |
| `REPORT_TPM_LIMIT` | `12000` | tokens/min budget the document is condensed to fit |
| `REPORT_COMPLETION_TOKENS` | `4000` | max completion tokens requested |
| `REPORT_MAX_ATTEMPTS` | `4` | retry attempts for transient/rate-limit errors |
| `REPORT_BACKOFF_SEC` | `3` | base seconds for exponential backoff |
| `MAX_UPLOAD_MB` | `16` | max upload size accepted by the API |
| `CORS_ORIGINS` | `*` | allowed CORS origin(s) for the API |
| `PORT` | `5050` | local dev server port |

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

The suite runs entirely offline — it drives validation, chart rendering and PDF
assembly against the `examples/*.json` fixtures and mocks the Groq call for the
API tests, so no network or API key is needed. CI runs it on every push/PR
(`.github/workflows/ci.yml`).

## Deploy

See [`DEPLOY.md`](DEPLOY.md) for deploying the API to Vercel serverless
(`api/index.py` + `vercel.json`).

## Tech

Python, Flask, Groq SDK, PyMuPDF (input PDFs), ReportLab (output PDF),
matplotlib (charts), vanilla HTML/JS UI.

## Examples

`examples/` contains generated reports from the provided test documents
(ICICI Bank Q2FY26 presentation → bank-style statements; JSW Energy Q2FY26 →
industrial-style statements), demonstrating two input formats and graceful
handling of fields absent from the source (e.g. no broker target price).

> Generated reports are demonstrations, not investment advice.
