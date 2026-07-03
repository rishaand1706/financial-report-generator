# Deploying the API to Vercel

This repo is configured to run the Flask API as a Vercel serverless function
(`@vercel/python`) while leaving the Vite/React frontend to Vercel's zero-config
framework detection.

## What's already wired up

- `api/index.py` — exposes the Flask WSGI `app` for the Python runtime.
- `vercel.json` — rewrites `/api/(.*)` to that function; sets memory (1024 MB)
  and `maxDuration` (60 s, needed because LLM extraction can take 10–30 s).
- `.vercelignore` — trims dev/test files from the function bundle.
- `requirements.txt` — the Python runtime installs these for the function.

The rewrite is scoped to `/api/*` only, so the frontend build is untouched:
Vercel still auto-detects Vite and serves the SPA at `/`, and the SPA calls
`/api/generate` and `/api/health` on the same origin.

## Deploy steps

### Option A — Git integration (recommended)

1. Go to <https://vercel.com/new> and import `rishaand1706/financial-report-generator`.
2. Framework preset: **Vite** (auto-detected). Leave build settings default.
3. Add an **Environment Variable**:
   - `GROQ_API_KEY` = your Groq key  (Production + Preview)
   - `REPORT_MODEL` = `llama-3.3-70b-versatile`  (optional; this is the default)
   - `CORS_ORIGINS` = your frontend origin (optional; defaults to `*`)
4. Deploy. Every push to the connected branch redeploys.

### Option B — Vercel CLI

```bash
npm i -g vercel
vercel login
vercel link                       # creates .vercel/ (gitignored)
vercel env add GROQ_API_KEY       # paste the key when prompted
vercel deploy --prod              # or plain `vercel deploy` for a preview URL
```

## Verify after deploy

```bash
curl https://<your-deployment>.vercel.app/api/health
# -> {"status":"ok","groq_key_configured":true}
```

`groq_key_configured` will be `false` until `GROQ_API_KEY` is set in the Vercel
project — the function still deploys and serves health/CORS without it.

## Caveat: serverless bundle size

The API depends on `matplotlib`, `pymupdf`, `reportlab` and (transitively)
`numpy`/`pillow`. Unzipped this is a large bundle and may approach Vercel's
250 MB serverless function limit. If a deploy fails on size:

- Ensure `.vercelignore` is excluding `.venv/`, `tests/`, caches (it does).
- Consider pinning slimmer wheels or moving PDF/chart rendering to a dedicated
  function. The report pipeline is already modular (`charts.py`, `pdf_template.py`)
  so it can be split without touching the request-handling code.
