"""
extractor.py — Reads an uploaded context document (PDF / TXT / CSV) and asks
an LLM (via Groq) to map it onto the report schema defined in report_schema.py.

Groq free-tier models have small tokens-per-minute limits (12k TPM for the
default model), so the document is condensed to fit a token budget: boilerplate
pages (disclaimers, photo/title pages) are dropped first, then the least
number-dense pages, keeping financial tables and commentary.
"""
import json
import os
import re
import time

from pypdf import PdfReader
from groq import (
    Groq,
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    RateLimitError,
)

from report_schema import REPORT_JSON_SPEC, EXTRACTION_SYSTEM_PROMPT

MODEL = os.environ.get("REPORT_MODEL", "llama-3.3-70b-versatile")
TPM_LIMIT = int(os.environ.get("REPORT_TPM_LIMIT", "12000"))
COMPLETION_TOKENS = int(os.environ.get("REPORT_COMPLETION_TOKENS", "4000"))
CHARS_PER_TOKEN = 3.2       # financial text is number-heavy; tokenizes densely
PROMPT_OVERHEAD_TOKENS = 2800  # system prompt + JSON spec + preamble
MAX_ATTEMPTS = int(os.environ.get("REPORT_MAX_ATTEMPTS", "4"))
BACKOFF_BASE_SEC = float(os.environ.get("REPORT_BACKOFF_SEC", "3"))
BACKOFF_CAP_SEC = 30.0


class ExtractionError(RuntimeError):
    """Raised when the document could not be turned into a report dict."""

PAGE_MARK = re.compile(r"\n?--- page \d+ ---\n?")
BOILERPLATE = ("forward-looking", "safe harbour", "safe harbor", "disclaimer",
               "cautionary statement", "thank you")


def read_document(path: str) -> str:
    """Return plain text from a PDF, TXT, CSV or MD file (with page markers for PDFs)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        reader = PdfReader(path)
        pages = [f"\n--- page {i + 1} ---\n" + (page.extract_text() or "")
                 for i, page in enumerate(reader.pages)]
        text = "".join(pages)
    elif ext in (".txt", ".csv", ".md", ".tsv"):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    else:
        raise ValueError(f"Unsupported file type: {ext} (use PDF, TXT, CSV or MD)")

    text = text.strip()
    if not text:
        raise ValueError("No text could be extracted from the document.")
    return text


# Unicode superscript digits (¹²³⁴…) are footnote reference marks in these
# documents, never real values. Strip them so "4.27²" doesn't reach the model
# as "4.272". (No-op when the PDF extractor already flattened them to digits.)
_SUPERSCRIPTS = "¹²³⁰⁴⁵⁶⁷⁸⁹"
_SUPERSCRIPT_RE = re.compile(f"[{_SUPERSCRIPTS}]")


def _tidy(page: str) -> str:
    page = _SUPERSCRIPT_RE.sub("", page)
    page = re.sub(r"[ \t]+", " ", page)
    return re.sub(r"\n{2,}", "\n", page).strip()


def _digit_score(page: str) -> int:
    return sum(ch.isdigit() for ch in page)


def condense_to_budget(text: str, budget_chars: int) -> str:
    """Drop boilerplate pages, then the least number-dense pages, until the
    document fits the budget. Page order is preserved."""
    pages = [p for p in PAGE_MARK.split(text) if p.strip()]
    if len(pages) <= 1:  # TXT/CSV without page markers: plain truncation
        return _tidy(text)[:budget_chars]

    kept = []
    for p in pages:
        low = p.lower()
        if any(k in low for k in BOILERPLATE) and _digit_score(p) / max(len(p), 1) < 0.03:
            continue  # legal/decorative page with almost no numbers
        kept.append(_tidy(p))

    total = sum(len(p) for p in kept)
    if total > budget_chars:
        by_value = sorted(range(len(kept)), key=lambda i: -_digit_score(kept[i]))
        chosen, used = set(), 0
        for i in by_value:
            if used + len(kept[i]) <= budget_chars:
                chosen.add(i)
                used += len(kept[i])
        kept = [kept[i] for i in sorted(chosen)]
    return "\n\n".join(kept)


_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _strip_trailing_commas(s: str) -> str:
    """Remove ``, }`` / ``, ]`` trailing commas that trip json.loads."""
    return _TRAILING_COMMA_RE.sub(r"\1", s)


def _parse_json(raw: str) -> dict:
    """Parse model output into JSON, tolerating code fences, stray prose and
    trailing commas. Raises ValueError with the offending text on failure."""
    if not raw or not raw.strip():
        raise ValueError("model returned an empty response")
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()

    candidates = [raw]
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start : end + 1])          # slice out the object
    candidates += [_strip_trailing_commas(c) for c in list(candidates)]

    last_err = None
    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except json.JSONDecodeError as e:
            last_err = e
            continue
        if isinstance(parsed, dict):
            return parsed
        last_err = ValueError("top-level JSON was not an object")
    raise ValueError(f"could not parse model output as JSON: {last_err}\n---\n{raw[:500]}")


def _retry_after_seconds(err: APIStatusError, attempt: int) -> float:
    """Honour a server-provided Retry-After header if present, else back off
    exponentially with a cap."""
    try:
        hdr = err.response.headers.get("retry-after")
        if hdr:
            return min(float(hdr), BACKOFF_CAP_SEC)
    except Exception:
        pass
    return min(BACKOFF_BASE_SEC * (2 ** attempt), BACKOFF_CAP_SEC)


def extract_report_data(document_text: str, company_name: str, api_key: str = None) -> dict:
    """Send the (budget-fitted) document to the LLM and return the report dict.

    ``api_key`` — a Groq key supplied per-request (e.g. entered in the web UI);
    falls back to the ``GROQ_API_KEY`` environment variable when not given.

    Retries transient failures (connection/timeout/5xx) with exponential
    backoff, shrinks the document and honours ``Retry-After`` on 413/429, and
    raises :class:`ExtractionError` with a readable message on give-up.
    """
    key = (api_key or "").strip() or os.environ.get("GROQ_API_KEY")
    if not key:
        raise ExtractionError(
            "No Groq API key. Enter one in the app, or set GROQ_API_KEY in the environment."
        )

    client = Groq(api_key=key)
    input_budget_tokens = TPM_LIMIT - COMPLETION_TOKENS - PROMPT_OVERHEAD_TOKENS - 400
    budget_chars = max(6000, int(input_budget_tokens * CHARS_PER_TOKEN))

    resp = None
    last_err = None
    for attempt in range(MAX_ATTEMPTS):
        doc = condense_to_budget(document_text, budget_chars)
        user_prompt = (
            f"Company name (given by the user): {company_name}\n\n"
            f"Produce the research-report JSON for this company from the document below.\n\n"
            f"JSON spec:\n{REPORT_JSON_SPEC}\n\n"
            f"=== SOURCE DOCUMENT START ===\n{doc}\n=== SOURCE DOCUMENT END ==="
        )
        try:
            resp = client.chat.completions.create(
                model=MODEL,
                max_completion_tokens=COMPLETION_TOKENS,
                temperature=0.2,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
            )
            break
        except AuthenticationError as e:
            raise ExtractionError("Groq rejected the API key (401). Check GROQ_API_KEY.") from e
        except RateLimitError as e:                      # 429: rate/token limit
            last_err = e
            budget_chars = int(budget_chars * 0.6)       # shrink for TPM headroom
            time.sleep(_retry_after_seconds(e, attempt))
            continue
        except APIStatusError as e:
            last_err = e
            if e.status_code == 413:                     # payload too large: shrink
                budget_chars = int(budget_chars * 0.6)
                time.sleep(_retry_after_seconds(e, attempt))
                continue
            if e.status_code >= 500:                     # transient server error: back off
                time.sleep(min(BACKOFF_BASE_SEC * (2 ** attempt), BACKOFF_CAP_SEC))
                continue
            raise ExtractionError(f"Groq API error {e.status_code}: {e}") from e
        except (APIConnectionError, APITimeoutError) as e:
            last_err = e
            time.sleep(min(BACKOFF_BASE_SEC * (2 ** attempt), BACKOFF_CAP_SEC))
            continue

    if resp is None:
        raise ExtractionError(
            f"Could not reach the Groq API after {MAX_ATTEMPTS} attempts: {last_err}"
        ) from last_err

    content = resp.choices[0].message.content if resp.choices else None
    try:
        data = _parse_json(content or "")
    except ValueError as e:
        raise ExtractionError(str(e)) from e

    if not isinstance(data.get("company"), dict):
        data["company"] = {}
    if not data["company"].get("name"):
        data["company"]["name"] = company_name
    return data
