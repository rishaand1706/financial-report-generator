# Insight — AI Equity Research Report Generator

Turn a company's quarterly **results deck** into a polished, broker-style **equity
research report PDF** — tables, narrative, live market data and charts — in about
15 seconds. Upload a PDF/TXT/CSV, get back a downloadable report.

<p align="center">
  <img src="assets/report-page1.png" width="49%" alt="Report page 1 — masthead, live market data, financials"/>
  <img src="assets/report-page2.png" width="49%" alt="Report page 2 — highlights and charts"/>
</p>

> **Live demo:** [financial-report-generator-xi.vercel.app](https://financial-report-generator-xi.vercel.app) · runs on the server's Gemini key; you can paste your own free [Gemini](https://aistudio.google.com/apikey) or [Groq](https://console.groq.com/keys) key instead — nothing is stored.

---

## What it does

A language model reads the source document and fills a strict report schema. Every figure
is then **traced back to the document** and the arithmetic **redone in code**; what the
document does not support is removed. The report is enriched with **live market data** and typeset into a 3–4 page PDF that mirrors a
real sell-side note. It adapts to the company — a bank renders NII/deposits/asset
quality; an industrial renders revenue/EBITDA/debt — with no per-company code.

## How it works

```
 upload (PDF/TXT/CSV; a PDF over 4.5 MB is read in the browser and sent as text)
        │
        ▼
 extractor.py + page_layout.py ── page text with its columns and chart labels intact
        │                 │
        │                 └── condense to token budget ──► Gemini LLM ─► report JSON
        ▼                                                                    │
 grounding.py ── is each figure in the document, in that unit, row and period? ◄┤
        │                                                                    │
 market_data.py ── live quote by ticker (Yahoo, stdlib) ─────────────────────┤
        │                                                                    ▼
        └─────────────────────────────► validator.py ── recompute growth %, margins,
                                                         implied return; flag mismatches
                                                                             │
 static/index.html ◄── app.py (Flask) ◄── pdf_template.py + charts.py ──► PDF
```

## Highlights

- **Every figure has a source.** `grounding.py` looks up each number in the tables, charts
  and sentences of the report. It has to be in the document, in the same or an equivalent
  unit (₹1,705 crore is Rs. 17,050 mn, not Rs. 1,705 mn) and not under another line item or
  period. What fails is blanked and listed in the report's "Data Verification" section.
- **Trust-but-verify arithmetic.** `validator.py` recomputes every growth %, margin and
  implied return from the underlying figures, **fills** gaps, **corrects** errors and
  **flags** irreconcilable ones. A margin line on a chart always plots that margin.
- **Reads slides the way they look.** `page_layout.py` keeps table columns apart, ties each
  floating chart label to its axis (`FY25: 48,053   FY26: 54,236`), rejoins headers split
  over two lines and detaches footnote marks that ran into figures (`4.27²` read as `4.272`).
- **Decks of any usual size.** Vercel refuses uploads over 4.5 MB, so the page reads larger
  PDFs itself with pdf.js and sends only the text.
- **Live market data, zero dependencies.** `market_data.py` resolves a ticker from the
  company name and pulls market cap, 52-wk range, beta, dividend yield, shares and CMP
  from Yahoo Finance using **only the Python standard library** (cookie/crumb handshake
  and all) — so the Company Data rail is populated, not a wall of "—".
- **Native vector charts, no matplotlib.** `charts.py` draws bar, bar+line and donut charts
  directly onto the ReportLab canvas. Dropping matplotlib **and** PyMuPDF took the
  serverless bundle from **~180 MB to ~25 MB** with fast cold starts.
- **Graceful degradation.** Anything absent from the source is `null` → renders as "—" or
  the whole section collapses. Optional page 4 (rationale, valuation multiples, peers) is
  appended only when the data exists.
- **Typeset, not templated.** Embedded IBM Plex Sans + Plex Mono (monospace figures),
  a restrained ink/teal palette, hairline-ruled tables and a proper masthead.

## Run it locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
echo 'GEMINI_API_KEY=AQ.your_key_here' > .env    # or GROQ_API_KEY, or paste a key in the web UI

.venv/bin/python app.py        # → http://127.0.0.1:5050
```

**CLI** (writes the PDF and the extracted JSON side by side):

```bash
.venv/bin/python generate_report.py "ICICI Bank" ~/Downloads/"ICICI Q2FY26.pdf" out.pdf
```

**Offline** — re-render from a saved extractor JSON without calling the LLM:

```bash
.venv/bin/python generate_report.py --from-json examples/ICICI_Bank_Research_Report.json out.pdf
```

## HTTP API

| Method & path | Body | Returns |
|---|---|---|
| `GET /api/health` | — | `{"status":"ok","gemini_key_configured":bool,"groq_key_configured":bool}` |
| `POST /api/generate` | multipart `company`, `document`, optional `api_key` | `application/pdf` |
| `POST /generate` | same | legacy alias |
| `POST /api/sample/icici-bank` | optional `api_key` | `application/pdf` from the bundled ICICI Bank Q2 FY26 deck (the page's "Try a sample" button) |

Errors are always JSON `{"error": "..."}` — `400` bad input, `413` too large, `502`
LLM/upstream failure, `500` otherwise.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | server-side Gemini key; used first when set (users can also supply a key in the UI) |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini extraction model (`gemini-3.8-flash` was ~20x slower on the free tier) |
| `GEMINI_REASONING_EFFORT` | `low` | Gemini thinking level (`minimal`/`low`/`medium`/`high`) |
| `GROQ_API_KEY` | — | server-side Groq key; fallback when no Gemini key is set |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Groq extraction model (`REPORT_MODEL` is still read as an alias) |
| `MARKET_DATA` | `1` | set `0` to disable the live market-data fetch |
| `REPORT_TPM_LIMIT` | `60000` Gemini / `8000` Groq | tokens/min budget the document is condensed to fit |
| `REPORT_COMPLETION_TOKENS` | `16000` Gemini / `4000` Groq | output token cap per request (Gemini's includes room for thinking) |
| `CORS_ORIGINS` | _same-origin_ | `*` or a comma-separated allowlist to enable CORS |
| `MAX_UPLOAD_MB` | `4.5` | max upload size in decimal MB; Vercel accepts no more. Larger PDFs are read in the browser |

Keys are recognised by prefix (`AQ.…` or older `AIza…` = Gemini, `gsk_…` = Groq), so a key works under
either variable; `GEMINI_API_KEY` is just the clearer name for a Gemini key.

## Testing

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

550 tests, fully offline: they read small PDFs drawn for the purpose, replay a real faulty
report, and read the finished PDFs back. The Gemini/Groq call and the market-data fetch are
mocked, so no network or API key is needed. The tests of the page's JavaScript run in Node
and are skipped where it is missing. CI runs everything on Python 3.11 & 3.12 on every push.

To measure accuracy on real decks with a live key, see [`benchmark/`](benchmark/README.md).

## Deploy

One Vercel Python function serves the API **and** the SPA; see
[`DEPLOY.md`](DEPLOY.md). A server-side key is optional (users can bring their own).

## Tech

Python · Flask · Gemini / Groq · pypdf and pdf.js (input) · ReportLab (output + native vector charts) ·
Yahoo Finance via stdlib · IBM Plex fonts · vanilla HTML/JS UI · pytest + GitHub Actions.

---

> Generated reports are automated demonstrations built from a user-supplied document —
> **not investment research or advice.** Figures are extracted, not audited; verify
> against original filings.
