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
3. **Missing data** — any field the model can't find is `null` and renders as "—";
   whole sections (estimate changes, segment chart, etc.) are skipped when empty.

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

## Configuration (env vars / .env)

| Variable | Default | Purpose |
|---|---|---|
| `GROQ_API_KEY` | — | required |
| `REPORT_MODEL` | `llama-3.3-70b-versatile` | Groq model for extraction |
| `REPORT_MAX_DOC_CHARS` | `90000` | document truncation (lower it if you hit rate limits) |

## Tech

Python, Flask, Groq SDK, PyMuPDF (input PDFs), ReportLab (output PDF),
matplotlib (charts), vanilla HTML/JS UI.

## Examples

`examples/` contains generated reports from the provided test documents
(ICICI Bank Q2FY26 presentation → bank-style statements; JSW Energy Q2FY26 →
industrial-style statements), demonstrating two input formats and graceful
handling of fields absent from the source (e.g. no broker target price).

> Generated reports are demonstrations, not investment advice.
