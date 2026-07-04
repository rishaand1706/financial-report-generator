# Deploying to Vercel

The whole app — Flask API **and** the single-page frontend — runs as one Vercel
Python serverless function (`@vercel/python`). `vercel.json` routes every request
to the Flask app, which serves the SPA at `/` and the API at `/api/generate`,
`/api/health` (and the legacy `/generate` alias).

## What's already wired up

- `api/index.py` — exposes the Flask WSGI `app` for the Python runtime.
- `vercel.json` — rewrites `/(.*)` to the function, bundles `static/**`, sets
  memory (1024 MB) and `maxDuration` (60 s; LLM extraction can take 10–30 s).
- `.vercelignore` — trims dev/test files from the bundle.
- `requirements.txt` — Flask, groq, pypdf, reportlab, python-dotenv. **No
  matplotlib/PyMuPDF**, so the function is ~25 MB and well under Vercel's limit
  with fast cold starts.

## API key: no server secret required

The web UI has an optional **Groq API key** field; the key is sent per-request
(over HTTPS) and never stored. So the deploy works with **no** `GROQ_API_KEY`
set on Vercel — visitors supply their own. Optionally set a server-side default:

- `GROQ_API_KEY` — a fallback key so users needn't enter one.
- `REPORT_MODEL` — defaults to `llama-3.3-70b-versatile`.
- `CORS_ORIGINS` — defaults to same-origin (no CORS headers). Set to `*` or a
  comma-separated allowlist only if a *different* origin must call the API.

## Deploy — Option A: Vercel CLI (fastest)

```bash
cd ~/Desktop/financial-report-generator
vercel login          # choose GitHub; approves in the browser
vercel --prod         # accept the defaults; prints the production URL
```

The first run asks a couple of link questions (scope + project name) — defaults
are fine. It creates a gitignored `.vercel/` dir and deploys.

## Deploy — Option B: Git integration (auto-deploys)

1. <https://vercel.com/new> → **Import** `rishaand1706/financial-report-generator`.
2. Framework preset: **Other** (the `vercel.json` drives the build). Leave
   build/output settings empty.
3. (Optional) add the env vars above.
4. **Deploy.** Every push to `main` then redeploys automatically.

## Verify after deploy

```bash
curl https://<your-deployment>.vercel.app/api/health
# -> {"status":"ok","groq_key_configured":false}   # false is fine — see above
```

Then open the deployment URL, paste a Groq key (or rely on a server one), upload
a results doc, and download the report.
