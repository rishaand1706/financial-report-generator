# Agent Session Notes — 2026-07-03

Branch: `auto/agent-session-2026-07-03` (never commit to `main`).
Owner is building the **frontend** on `main` in parallel — this session touches
**backend / tests / deploy config only**. `static/`, `index.html`, `src/`,
`*.jsx`, `*.css`, `vite.config.js`, `package.json`, `public/` are OFF-LIMITS.

## Environment constraint (important)

`api.groq.com` is **blocked by this environment's egress policy** — the agent
proxy returns `403` on `CONNECT`. So the **live LLM extraction / true
end-to-end baseline cannot run in this web session**. Everything downstream of
the LLM (validator, charts, PDF, API error paths, config) is testable offline
using the committed JSON fixtures in `examples/*.json`.

To enable live generation in future web sessions, allowlist `api.groq.com` in
the environment's network policy.

### How to run the true baseline (on a machine with Groq access)

```
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
# .env must contain GROQ_API_KEY=... and REPORT_MODEL=llama-3.3-70b-versatile
.venv/bin/python generate_report.py "ICICI Bank" examples/ICICI_Q2FY26.txt /tmp/icici.pdf
```

## Offline verification (works here, no network)

```
.venv/bin/pip install -r requirements-dev.txt   # adds pytest
.venv/bin/python -m pytest -q                    # runs the offline test suite
```

The tests drive `validate_and_derive()` + `build_pdf()` against the example
JSON fixtures, so they exercise the whole non-LLM pipeline and guard against
regressions.

---

## Changelog (most recent first)

- **Example reports regenerated, listing codes checked** (2026-12-23, `examples/regenerate`; 568 tests):
  - `Grounder._check_listing_codes` drops an NSE, BSE or Bloomberg code that the document does not print. The prompt from
    #4 made the model invent "JSWE IN" in four JSW runs of five; the old prompt never did. The code is listed under Data
    Verification but not counted as a figure.
  - It also cuts the NSE series: Yahoo knows "JSWENERGY", not "JSWENERGY-EQ", so those reports had no market data.
  - Where the deck prints no NSE code (ICICI, Home First), Yahoo is now searched by name. The search writes "Ltd." as
    "Limited", without which "Home First Finance Company India Ltd." finds nothing and "Infosys Ltd" finds HCL Infosystems.
  - Examples: made from the decks with `generate_report.py`, not edited by hand. JSW is the second of two runs with this
    code; the first had one chart, with a margin in % beside amounts in crore. ICICI was made just before the code
    check, so it still shows a BSE code that its deck does not print.
  - The README screenshots are pages 1 and 2 of the ICICI example at 150 dpi.
  - The page-4 tests used to rely on the examples having no page 4; they now remove those sections themselves.
  - Known fault: `charts.build_comparison_panel` can put a "Margin (%)" row next to money amounts.

- **Prompt: drivers and debt, measured live** (2026-12-23, `prompt/drivers-and-debt`; 559 tests):
  - First runs with a live key (gemini-3.5-flash-lite, low effort). Results are in `benchmark/README.md`.
  - The prompt names what drove growth, acquisitions included, and puts net debt first among the risks. The model
    follows the field descriptions in `REPORT_JSON_SPEC` far more than the rules list: as a rule alone, the debt
    request was ignored in three runs of three.
  - **Do not ask for a year-ago debt figure outright.** Of five JSW runs that were asked, one gave the right one,
    two gave wrong ones (net debt without projects under construction, p. 12) and two gave none. A comparison is
    now allowed only where one chart line or table row has both dates.
  - The "years" columns in the spec were not why JSW's statements were empty: the old wording gave a half-year P&L too.
  - Code faults the live runs exposed: "+55%" could not be parsed and was removed; a margin within tolerance kept
    the model's rounding (13.15% as 13.1); adjusted net worth passed as net worth where a chart shows both.
  - `GEMINI_REASONING_EFFORT=medium` was no more accurate and took 20 to 45 s. Left at low.
  - Known limits: most JSW reports still repeat the deck's phrase "healthy balance sheet". The source check does not
    compare the date in a sentence with the figure's. The free tier allows 15 requests a minute.

- **Charts that read the right way, no false "not available"** (2026-12-23, `fix/charts-and-statements`; 550 tests):
  - Why: a JSW Energy report from the live site had every figure right and all four charts misleading.
  - **Periods.** `validator._sort_chart_periods` puts the chart's periods oldest first, labels and six series
    together, before the source check. The model had copied a newest-first table, so growth looked like a fall
    and the correct 55% was removed. `grounding.comparable_periods` does the ordering; it leaves labels alone
    that it cannot read or that differ in length (a quarter and a half-year). `build_comparison_panel` uses it too,
    so the fallback chart never sets a quarter against a year.
  - **Mix chart.** A pie only when up to six parts make a whole: about 100%, or a sum the deck prints on the page
    the parts came from (`Grounder._segment_total`, saved as `charts.segment_total`). Anything else is a bar per
    part with its amount. JSW's pie had shown Mahanadi at 39% of 8 listed entities; it is 30% of all 12.
  - **Statements.** Empty statement tables are left out. The PDF used to say "Not available in source document",
    which was false for JSW: nobody knows why the model returned nothing.
  - "Diluted EPS (Rs. )" is now "(Rs.)".
  - Known limit: a chart series sent as a bare number instead of a list still crashes `_check_chart_margins`.
  - **Not verified:** no model call was made. Whether the model fills the JSW statement tables is a prompt question.

- **Right figures from real investor decks** (2026-12-22, `fix/real-deck-extraction`; 515 tests, coverage 94%):
  - Why: the live site refused the 4.6 MB Home First deck, and its report on a compressed copy had a crore
    figure labelled Mn, ROA plotted as "PAT margin", EPS for years the deck does not give, and one table row
    made of two line items.
  - **Uploads.** Vercel refuses request bodies over 4.5 MB (decimal). `static/index.html` reads larger PDFs
    with pdf.js and posts a `.txt` with one character grid per page. Its first script block, `id="reader"`,
    has no DOM code, so `tests/test_large_uploads.py` runs it in Node. pdf.js is pinned and hash-checked:
    to upgrade, change the version and both hashes. `MAX_UPLOAD_MB` defaults to 4.5.
  - **Page text.** `extractor._page_text` uses pypdf's layout mode, with plain text for pages where that fails.
    `page_layout.py` (new) turns either grid into compact text: chart values attached to their axis labels,
    split headers rejoined, footnote digits detached. `compact_page` must run once per page, since a second
    pass closes the column gaps. Statement pages are the last to be dropped, and dropped pages are logged.
  - **Source check.** `grounding.py` (new) looks up every figure of the report in the document, by unit, line
    item and period, and blanks what it cannot find. `ground_company_data` runs before Yahoo fills the blanks,
    `validate_and_derive(data, source)` after. Figures of up to three digits must match exactly and be the same
    kind of number. Home First's deck has a growth rate of 26.1% (p41) and "a median age of 26 years" (p5): with
    one unit of slack in the last decimal, either would vouch for the invented EPS of 26.0.
  - **Margins.** A chart's margin line is recomputed from its own bars, or kept where the document prints that
    very margin. Points that cannot be recomputed are dropped once the series proves to be another ratio.
  - **PDF.** `fit_table` gives value columns the width of their longest figure and lets the label column wrap.
    `fit_name` shrinks, then wraps, the company name before it reaches the rating.
  - **Benchmark.** `benchmark/` has 97 page-referenced figures for four decks and a scorer. Saved reports went
    from 45 exact and 13 wrong of 74 to 53 and 1 with the checks alone, no model call involved.
  - Groq: its first request was always over the 8k TPM limit, because a floor of 6,000 characters overrode the
    computed budget. It now fits. `test_first_groq_request_fits_its_tokens_per_minute` fails if the prompt
    outgrows its allowance.
  - `samples/ICICI_Bank_Q2FY26.txt` and `examples/ICICI_Q2FY26.txt` are now page grids, so the sample button
    gives what uploading the PDF gives. To make one:
    `_join_pages([(i + 1, _page_text(p)) for i, p in enumerate(PdfReader(path).pages)])`.
  - Known limits: a dropped qualifier passes (JSW's "Adjusted net worth" printed as "Net worth"); sentences are
    checked for the figure and its unit, not for its line item or period.
  - **Not verified:** no LLM access here, so the effect of the new page text and prompt on the model's own
    answers is unmeasured. `benchmark/README.md` has the commands for a live before and after. The reports in
    `examples/` predated all this and contained wrong figures; regenerated on 2026-12-23, see above.

- **Gemini by default, Groq as fallback; PDF text safe for any model** (2026-10-15, `main`; 159 tests, coverage 86%):
  - Why: Groq retired `llama-3.3-70b-versatile` on 2026-08-16 (`model_not_found`). Its suggested
    replacement `openai/gpt-oss-120b` gets 8k TPM free, so only a slice of the ICICI deck fit; a live
    run gave no key highlights, no statements, standalone NII under a "Consolidated" header and
    boxes for hyphens. That config was reverted the same day.
  - `extractor.py`: `PROVIDERS` table, `_provider_for_key` (`AQ.`/`AIza` = Gemini, `gsk_` = Groq,
    whichever variable holds the key), `_server_keys`, `configured_providers`, `_pick_provider`,
    `_request_options` (Gemini: `max_tokens`, `reasoning_effort=low`, default temperature; Groq call
    unchanged). Gemini runs on its OpenAI-compatible endpoint through the `openai` SDK, and the
    retry loop catches both SDKs' exceptions. Per-attempt latency and token usage are logged.
  - Model choice, measured on production with `examples/ICICI_Q2FY26.txt`: `gemini-3.8-flash` took
    236 s and 255 s (repeated 503s, then ~26 tokens/s); `gemini-3.5-flash-lite` took 12.9 s with
    clean statements, standalone labels, footnotes stripped and all 10 arithmetic checks consistent.
  - New runtime dependency `openai==3.31.0`: the `openai` SDK mirrors the `groq` client and its
    exception classes, so no hand-written HTTP or retry code. httpx, pydantic and anyio already come
    with `groq`; the bundle grows by a few MB.
  - `pdf_text.py` (new): `pdf_safe` maps the rupee sign, U+2010/2011/2012, U+2212, narrow/figure/thin
    spaces and a few math arrows. `pdf_template.py` uses it in place of its rupee-only `_pdf_safe`;
    `charts.py::draw_panel` cleans panel labels, since Helvetica lacks these glyphs too.
  - `app.py`: the 400 guard and `/api/health` use `configured_providers()`; health adds
    `gemini_key_configured`. `static/index.html`: the key field takes a Gemini or Groq key.
  - Earlier the same day: `005c52c` removed the `vercel.json` catch-all rewrite. Vercel CLI 64 builds
    the repo as a Flask app, where rewrites pass the destination path, so every route had 404'd.
  - Production note: the Gemini key currently sits in the `GROQ_API_KEY` variable. Prefix detection
    routes it to Gemini, and `/api/health` reports `gemini_key_configured: true`.
  - Test how: `pytest` (159 pass); both fixtures re-rendered via `--from-json` are pixel-identical to
    the pre-change renders; `curl -X POST -F document=@examples/ICICI_Q2FY26.txt -F "company=ICICI Bank"
    <url>/api/generate` returns a 4-page PDF in ~13 s.

- **Robustness hardening + more coverage** (120 tests):
  - `tests/test_robustness.py` fuzzes `validate_and_derive`+`build_pdf` with
    adversarial input; it surfaced two more crash paths, now fixed: a non-string
    `rating` and wrong-typed container fields. `validate_and_derive` runs a
    `_normalize_shape` pass; `rating_color` is str-safe.
  - `tests/test_extractor_retry.py` mocks the Groq client to test the
    retry/backoff/error paths (connection/rate-limit/5xx retry, auth-error raise,
    give-up, Retry-After) — coverage for code that can't run without Groq.

- **Self code-review + fixes** (6 real issues caught by a review pass over the
  diff, all fixed with tests; 96 tests passing):
  - `pdf_template.py`: **XML-escape all dynamic text** before ReportLab
    Paragraph — raw `&`/`<`/`>` (R&D, AT&T, "P/E < 15x") used to crash the whole
    report with a paraparser error (latent bug on the core path).
  - `pdf_template.py`: peer table infers columns from the widest row when
    `peer_comparison` has rows but no `columns` (was dropping cells + crashing).
  - `charts.py`: `_clean` no longer IndexErrors when a series is longer than
    `quarter_labels`.
  - `generate_report.py`: `--from-json` with no out arg no longer overwrites the
    input JSON.
  - `vercel.json`: legacy `/generate` alias now rewritten too (was unreachable
    on Vercel).
  - `app.py`: `CORS_ORIGINS` comma-list now reflects the matching request Origin
    instead of emitting one invalid comma-joined header.

- **DX polish**: `.env.example`, a `Makefile` (`make install-dev`, `make test`,
  `make run`, `make report`), type hints + docstrings on `charts.py`, and a
  dedicated `tests/test_charts.py`. Generalized the validator margin check to
  the annual summary too. **85 tests passing; GitHub Actions CI green on 3.11 &
  3.12** (verified on the PR).
- **PR**: opened #1 against `main`
  (https://github.com/rishaand1706/financial-report-generator/pull/1). Branch
  was already cleanly based on `origin/main` (0 behind), so no rebase needed.
- **CI**: `.github/workflows/ci.yml` runs the offline suite on every push/PR.

- **Vercel deploy config** (`api/index.py`, `vercel.json`, `.vercelignore`,
  `DEPLOY.md`): the Flask API runs as a `@vercel/python` serverless function;
  `vercel.json` rewrites only `/api/(.*)` to it, so the owner's Vite frontend
  build is left to Vercel's zero-config detection. Verified the WSGI entrypoint
  serves `/api/health` and CORS preflight locally.
  **Not auto-deployed** — the Vercel MCP `deploy_to_vercel` tool only returns
  instructions to run the `vercel` CLI / use Git integration, and this
  environment has no `vercel` CLI or `VERCEL_TOKEN`. No Vercel project exists
  for the repo yet (checked via MCP). Exact deploy steps + the serverless
  bundle-size caveat are in `DEPLOY.md`. Owner action needed: import the repo
  at vercel.com/new and set `GROQ_API_KEY` in project env.

- **New report sections (page 4, conditional)**: `report_schema.py` gained
  `investment_positives`, `investment_risks`, `valuation_multiples` (P/E, P/B,
  EV/EBITDA… by year) and `peer_comparison` (peer table). `pdf_template.py`
  renders these on a **new page 4 that is added only when at least one section
  has data** — existing 3-page reports are byte-identical (verified: ICICI
  fixture PDF is unchanged at 9297 bytes / 3 pages). Nulls render as "—".
  Test how: `pytest tests/test_features.py`; or eyeball
  `python -c "..."` building a report with the fields set (see test file).
- **Hardening** (`extractor.py`, `app.py`, `validator.py`, `charts.py`):
  - extractor: retries transient failures (connection/timeout/5xx) with
    exponential backoff, honours `Retry-After` on 429/413, guards a missing
    API key, tolerant JSON parsing (code fences, prose, trailing commas,
    non-object). Failures raise `ExtractionError`.
  - app: CORS + OPTIONS preflight, `/api/health`, `/api/generate` (+ legacy
    `/generate`), upload size cap, JSON error mapping (400/502/413/500).
  - validator: recomputes quarterly EBITDA/PAT margin *rows* from Sales/EBITDA/
    PAT; flags ratings that contradict the implied upside.
  - charts: sans-serif fallback removes the Helvetica "font not found" warning.
  - Test how: `pytest` (unit + API tests, LLM mocked).
- **Test harness**: `tests/` + `pytest.ini` + `requirements-dev.txt`. Smoke
  test drives validate+build_pdf over `examples/*.json`; unit tests for
  parse/JSON/derivation; API tests via Flask test client (Groq mocked).
- **Setup**: created venv, installed deps, wrote `.env` (gitignored — never
  committed). Confirmed the validator+PDF pipeline renders both example
  fixtures offline. Discovered the Groq egress block (above).

## TODO / remaining
- Vercel serverless deploy config (`api/index.py` + `vercel.json`).
