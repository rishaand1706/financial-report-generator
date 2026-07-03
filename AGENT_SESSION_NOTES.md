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

- **Setup**: created venv, installed deps, wrote `.env` (gitignored — never
  committed). Confirmed the validator+PDF pipeline renders both example
  fixtures offline. Discovered the Groq egress block (above).

## TODO / remaining
- (in progress) hardening, tests, features, CORS API, Vercel config — see below.
