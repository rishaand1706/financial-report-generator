# Deploying to Vercel

The whole app — Flask API **and** the single-page frontend — runs as one Vercel
Python serverless function (`@vercel/python`). `vercel.json` routes every request
to the Flask app, which serves the SPA at `/` and the API at `/api/generate`,
`/api/health` (and the legacy `/generate` alias).

## What's already wired up

- `api/index.py` — exposes the Flask WSGI `app` for the Python runtime.
- `vercel.json` — function settings: bundles `static/**` and `fonts/**`, sets
  `maxDuration` (60 s; LLM extraction can take 10–30 s). Its `memory` value is
  ignored on Active CPU billing. **No rewrites:** Vercel now builds this repo as a
  Flask app and routes every path to it. The old catch-all rewrite to
  `/api/index` made Flask see `/api/index` for every request and 404 on all
  routes (removed in `005c52c`, 2026-10-15).
- `.vercelignore` — trims dev/test files from the bundle.
- **Upload limit.** Vercel answers `413 FUNCTION_PAYLOAD_TOO_LARGE`, in plain text, to any
  request body over 4.5 MB before the app sees it. `MAX_UPLOAD_MB` defaults to that. The page
  checks the size first and reads larger PDFs in the browser with pdf.js, loaded from
  jsDelivr at a pinned version and checked against its hash. If you add a
  Content-Security-Policy, allow `connect-src https://cdn.jsdelivr.net` and `script-src` and
  `worker-src` `blob:`.
- `requirements.txt` — Flask, groq, openai, pypdf, reportlab, python-dotenv. **No
  matplotlib/PyMuPDF**, so the function is ~25 MB and well under Vercel's limit
  with fast cold starts.

## API key: no server secret required

The web UI has an optional **API key** field (a Gemini `AQ.…` or Groq `gsk_…`
key); the key is sent per-request (over HTTPS) and never stored. So the deploy
works with **no** server key set on Vercel — visitors supply their own.
Optionally set server-side defaults:

- `GEMINI_API_KEY` — used first, so users needn't enter a key. Its free tier
  fits a whole results deck in one request.
- `GROQ_API_KEY` — fallback when no Gemini key is set. Groq retired
  `llama-3.3-70b-versatile` on 2026-08-16, and its current models allow only
  8k tokens a minute on the free tier, which yields thin reports.
- `GEMINI_MODEL` / `GROQ_MODEL` — default to `gemini-3.5-flash-lite` /
  `openai/gpt-oss-120b`.
- The server recognises a key by its prefix (`AQ.…` or older `AIza…` Gemini,
  `gsk_…` Groq), so
  a key works under either variable name.
- `CORS_ORIGINS` — defaults to same-origin (no CORS headers). Set to `*` or a
  comma-separated allowlist only if a *different* origin must call the API.

## Deploy — Option A: Vercel CLI (fastest)

```bash
cd ~/Desktop/workspace/financial-report-generator
vercel login          # choose GitHub; approves in the browser
vercel --prod         # accept the defaults; prints the production URL
```

The first run asks a couple of link questions (scope + project name) — defaults
are fine. It creates a gitignored `.vercel/` dir and deploys.

## Deploy — Option B: Git integration (auto-deploys)

1. <https://vercel.com/new> → **Import** `rishaand1706/financial-report-generator`.
2. Framework preset: Vercel detects **Flask** on its own. Leave build/output
   settings empty.
3. (Optional) add the env vars above.
4. **Deploy.** Every push to `main` then redeploys automatically.

## Verify after deploy

```bash
curl https://<your-deployment>.vercel.app/api/health
# -> {"status":"ok","gemini_key_configured":true,"groq_key_configured":false}
#    both false is fine too — see above
```

Then open the deployment URL, paste a Gemini or Groq key (or rely on a server one), upload
a results doc, and download the report.
