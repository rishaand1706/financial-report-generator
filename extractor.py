"""
extractor.py — Reads an uploaded context document (PDF / TXT / CSV) and asks
an LLM (Gemini or Groq) to map it onto the report schema defined in report_schema.py.

PDF pages are read in pypdf's layout mode, so a figure stays on its label's line
(see page_layout.py). Free tiers cap tokens per minute (8k on Groq's current
models), so the document is condensed to fit a token budget: boilerplate pages
(disclaimers, photo/title pages) are dropped first, then the least number-dense
pages. Financial statements are the last to go.
"""
import contextlib
import csv
import json
import logging
import os
import re
import threading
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
import openai
from openai import OpenAI

from page_layout import COLUMN_GAP, compact_page
from report_schema import REPORT_JSON_SPEC, EXTRACTION_SYSTEM_PROMPT

log = logging.getLogger(__name__)

# Groq retired llama-3.3-70b-versatile, the model this app was tuned on, on
# 2026-08-16. Its replacements allow 8k tokens a minute on the free tier, too few
# to read a results deck in one request, so Gemini (whose free tier fits a whole
# deck) is used whenever its key is set. Both speak the OpenAI chat API.
# The Gemini default is Flash-Lite: on 2026-10-15 the free tier served
# gemini-3.8-flash at ~26 tokens/s with repeated 503s (236-255 s per ICICI
# report), while gemini-3.5-flash-lite wrote the same report in ~13 s.
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GEMINI_REASONING_EFFORT = os.environ.get("GEMINI_REASONING_EFFORT", "low")
PROVIDERS = {
    "gemini": {
        "id": "gemini", "name": "Gemini", "key_env": "GEMINI_API_KEY",
        "model": os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        # Room for ~130K characters, twice a 49-page deck in layout text. Google
        # counts input tokens only and shows each project's own limit in AI Studio;
        # free-tier users report 250,000 a minute for Flash-Lite (October 2026).
        "tpm_limit": 60000, "completion_tokens": 16000,
    },
    "groq": {
        "id": "groq", "name": "Groq", "key_env": "GROQ_API_KEY",
        "model": os.environ.get("GROQ_MODEL") or os.environ.get("REPORT_MODEL") or "openai/gpt-oss-120b",
        "tpm_limit": 8000, "completion_tokens": 4000,
    },
}
TPM_LIMIT_OVERRIDE = os.environ.get("REPORT_TPM_LIMIT")
COMPLETION_TOKENS_OVERRIDE = os.environ.get("REPORT_COMPLETION_TOKENS")
CHARS_PER_TOKEN = 3.2       # financial text is number-heavy; tokenizes densely
PROMPT_OVERHEAD_TOKENS = 2800  # system prompt + JSON spec + preamble
MAX_ATTEMPTS = int(os.environ.get("REPORT_MAX_ATTEMPTS", "4"))
BACKOFF_BASE_SEC = float(os.environ.get("REPORT_BACKOFF_SEC", "3"))
BACKOFF_CAP_SEC = 30.0


class ExtractionError(RuntimeError):
    """Raised when the document could not be turned into a report dict."""

PAGE_MARK = re.compile(r"\n?--- page (\d+) ---\n?")
BOILERPLATE = ("forward-looking", "safe harbour", "safe harbor", "disclaimer",
               "cautionary statement", "thank you")
STATEMENT_TITLE = re.compile(
    r"balance sheet|profit\s*(?:and|&)\s*loss|income statement|cash\s*flow"
    r"|(?:key|financial)\s*ratios|financial\s*(?:results|highlights|performance)", re.I)


@contextlib.contextmanager
def _pypdf_warnings():
    """Collect what pypdf logs on this thread, instead of letting it reach stderr."""
    messages, thread = [], threading.get_ident()

    class _Collect(logging.Handler):
        def emit(self, record):
            if record.thread == thread:
                messages.append(record.getMessage())

    handler, logger = _Collect(), logging.getLogger("pypdf")
    logger.addHandler(handler)
    try:
        yield messages
    finally:
        logger.removeHandler(handler)


_SPLIT_NUMBER_RE = re.compile(r"\d[.,] +\d|\d +[.,]\d")


def _mend_numbers(grid: str, plain: str) -> str:
    """Close up numbers that layout mode has spread out: letter-spaced type turns
    "$337.1" into "$ 3   3   7. 1". The plain text has them in one piece."""
    for number in set(re.findall(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?(?!\d)", plain)):
        if len(number) > 2 and number not in grid:
            spread = r"(?<![\d.,])" + " *".join(map(re.escape, number)) + r"(?!\d)"
            grid = re.sub(spread, lambda m: number.rjust(len(m.group())), grid)
    return grid


def _page_text(page) -> str:
    """One PDF page as a character grid, or as plain text where layout mode fails:
    it returns nothing for some fonts and leaves out rotated text."""
    with _pypdf_warnings() as warnings:
        try:
            grid = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
        except Exception:       # layout mode is stricter than plain about odd PDFs
            log.warning("layout extraction failed; using plain text", exc_info=True)
            grid = ""
        if not grid.strip() or any("Rotated text" in w for w in warnings):
            return page.extract_text() or ""
        if _SPLIT_NUMBER_RE.search(grid):
            grid = _mend_numbers(grid, page.extract_text() or "")
        return grid


def _split_pages(text: str) -> list:
    """``[(page number, page text), ...]``, or ``[]`` when there are no page markers."""
    parts = PAGE_MARK.split(text)
    return [(int(n), body) for n, body in zip(parts[1::2], parts[2::2])]


def _join_pages(pages: list) -> str:
    return "\n".join(f"--- page {n} ---\n{body}" for n, body in pages)


def _read_table(path: str, ext: str) -> str:
    """A CSV or TSV file as text, with its cells spaced like a table row on a PDF page."""
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        head = f.readline()
        f.seek(0)
        delimiter = "\t" if ext == ".tsv" else max(",;\t|", key=head.count)
        rows = [[cell.strip() or "-" for cell in row] for row in csv.reader(f, delimiter=delimiter) if any(row)]
    return "\n".join(COLUMN_GAP.join(row) for row in rows)


def read_document(path: str) -> str:
    """Return text from a PDF, TXT, CSV or MD file, with page markers for PDFs.

    A TXT file with page markers is a PDF the browser has already read into
    character grids (static/index.html does this for files too big to upload),
    so it goes through the same clean-up.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        pages = [(i + 1, _page_text(page)) for i, page in enumerate(PdfReader(path).pages)]
        text = ""
    elif ext in (".csv", ".tsv"):
        pages, text = [], _read_table(path, ext)
    elif ext in (".txt", ".md"):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        pages = _split_pages(text)
    else:
        raise ValueError(f"Unsupported file type: {ext} (use PDF, TXT, CSV or MD)")

    if pages:
        pages = [(n, compact_page(body)) for n, body in pages]
        text = _join_pages(pages) if any(body for _, body in pages) else ""
    text = text.strip()
    if not text:
        raise ValueError("No text could be extracted from the document. "
                         "If it is a scan, it has no text layer to read.")
    return text


# Unicode superscript digits (¹²³⁴…) are footnote reference marks in these
# documents, never real values. Strip them so "4.27²" doesn't reach the model
# as "4.272". (No-op when the PDF extractor already flattened them to digits.)
_SUPERSCRIPTS = "¹²³⁰⁴⁵⁶⁷⁸⁹"
_SUPERSCRIPT_RE = re.compile(f"[{_SUPERSCRIPTS}]")


def _tidy(page: str) -> str:
    page = _SUPERSCRIPT_RE.sub("", page)
    page = re.sub(r" *\t *| {3,}", COLUMN_GAP, page)         # keep the gap between columns
    page = re.sub(r"(?<! )  (?! )", " ", page)
    return re.sub(r"\n\s*\n", "\n", page).strip()


def _digit_score(page: str) -> int:
    return sum(ch.isdigit() for ch in page)


def _page_value(page: str) -> tuple:
    """Sort key for what to keep: financial statements, then the densest numbers."""
    digits = _digit_score(page)
    return (digits >= 40 and bool(STATEMENT_TITLE.search(page[:200])), digits)


def condense_to_budget(text: str, budget_chars: int) -> str:
    """Drop boilerplate pages, then the least valuable pages, until the document
    fits the budget. Page order is preserved and dropped pages are logged."""
    pages = [(n, body) for n, body in _split_pages(text) if body.strip()]
    if len(pages) <= 1:  # TXT/CSV without page markers: plain truncation
        return _tidy(PAGE_MARK.sub("\n", text))[:budget_chars]

    kept = []
    for n, body in pages:
        low = body.lower()
        if any(k in low for k in BOILERPLATE) and _digit_score(body) / max(len(body), 1) < 0.03:
            continue  # legal/decorative page with almost no numbers
        kept.append((n, _tidy(body)))

    if sum(len(body) for _, body in kept) > budget_chars:
        chosen, used = set(), 0
        for n, body in sorted(kept, key=lambda page: _page_value(page[1]), reverse=True):
            if used + len(body) <= budget_chars:
                chosen.add(n)
                used += len(body) + 2       # the blank line between pages
        dropped = [n for n, _ in kept if n not in chosen]
        log.warning("document over budget (%d chars): left out %d of %d pages: %s%s", budget_chars, len(dropped),
                    len(kept), dropped[:40], "..." if len(dropped) > 40 else "")
        kept = [(n, body) for n, body in kept if n in chosen]
    return "\n\n".join(body for _, body in kept)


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


def _provider_for_key(key: str, default: dict) -> dict:
    """Trust a key's shape over the variable it came from. Google AI Studio keys
    start with "AQ." (every key created since 2026-05-28) or, if older, "AIza";
    Groq keys start with "gsk_". Anything else keeps ``default``."""
    if key.startswith(("AQ.", "AIza")):
        return PROVIDERS["gemini"]
    if key.startswith("gsk_"):
        return PROVIDERS["groq"]
    return default


def _server_keys() -> list:
    """``[(provider, key, env_name), ...]`` for each usable server key, Gemini first."""
    found = []
    for provider in (PROVIDERS["gemini"], PROVIDERS["groq"]):
        key = os.environ.get(provider["key_env"], "").strip()
        if key and not key.startswith("paste-"):
            found.append((_provider_for_key(key, provider), key, provider["key_env"]))
    return sorted(found, key=lambda found_key: found_key[0] is not PROVIDERS["gemini"])


def configured_providers() -> set:
    """Ids of the providers the server holds a usable key for, e.g. ``{"gemini"}``."""
    return {provider["id"] for provider, _key, _env in _server_keys()}


def _pick_provider(api_key: str = None):
    """Return ``(provider, key, source)`` for one request, or all ``None`` if no key.

    A key typed into the app wins; otherwise the server's keys decide, Gemini
    first. ``source`` names where the key came from, for error messages.
    """
    key = (api_key or "").strip()
    if key:
        return _provider_for_key(key, PROVIDERS["groq"]), key, "the key entered in the app"
    found = _server_keys()
    return found[0] if found else (None, None, None)


def _request_options(provider: dict, completion_tokens: int) -> dict:
    """Model and sampling arguments for ``chat.completions.create``."""
    opts = {"model": provider["model"], "response_format": {"type": "json_object"}}
    if provider is PROVIDERS["gemini"]:
        # Gemini 3 cannot switch thinking off and bills it as output, so keep it
        # low. Its guidance is to leave temperature at the default.
        opts.update(max_tokens=completion_tokens, reasoning_effort=GEMINI_REASONING_EFFORT)
    else:
        opts.update(max_completion_tokens=completion_tokens, temperature=0.2)
    return opts


def extract_report_data(document_text: str, company_name: str, api_key: str = None) -> dict:
    """Send the (budget-fitted) document to the LLM and return the report dict.

    ``api_key`` — a Gemini or Groq key supplied per-request (e.g. entered in the
    web UI); falls back to ``GEMINI_API_KEY``, then ``GROQ_API_KEY``.

    Retries transient failures (connection/timeout/5xx) with exponential
    backoff, shrinks the document and honours ``Retry-After`` on 413/429, and
    raises :class:`ExtractionError` with a readable message on give-up.
    """
    provider, key, source = _pick_provider(api_key)
    if not key:
        raise ExtractionError(
            "No API key. Enter one in the app, or set GEMINI_API_KEY or GROQ_API_KEY in the environment."
        )

    name = provider["name"]
    if provider is PROVIDERS["gemini"]:
        client = OpenAI(api_key=key, base_url=GEMINI_BASE_URL)
    else:
        client = Groq(api_key=key)
    tpm_limit = int(TPM_LIMIT_OVERRIDE or provider["tpm_limit"])
    completion_tokens = int(COMPLETION_TOKENS_OVERRIDE or provider["completion_tokens"])
    input_budget_tokens = tpm_limit - completion_tokens - PROMPT_OVERHEAD_TOKENS - 400
    budget_chars = max(2500, int(input_budget_tokens * CHARS_PER_TOKEN))     # a page or so, on Groq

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
        options = _request_options(provider, completion_tokens)
        started = time.monotonic()
        try:
            try:
                resp = client.chat.completions.create(
                    **options,
                    messages=[
                        {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                )
            finally:   # latency per attempt, success or not, for the deployment logs
                log.info("%s %s attempt %d: %.1fs, %d doc chars", name, options["model"],
                         attempt + 1, time.monotonic() - started, len(doc))
            log.info("%s usage: %s", name, getattr(resp, "usage", None))
            break
        except (AuthenticationError, openai.AuthenticationError) as e:
            raise ExtractionError(
                f"{name} rejected the API key (401). Check {source}."
            ) from e
        except (RateLimitError, openai.RateLimitError) as e:   # 429: rate/token limit
            last_err = e
            budget_chars = int(budget_chars * 0.6)       # shrink for TPM headroom
            time.sleep(_retry_after_seconds(e, attempt))
            continue
        except (APIStatusError, openai.APIStatusError) as e:
            last_err = e
            if e.status_code == 413:                     # payload too large: shrink
                budget_chars = int(budget_chars * 0.6)
                time.sleep(_retry_after_seconds(e, attempt))
                continue
            if e.status_code >= 500:                     # transient server error: back off
                time.sleep(min(BACKOFF_BASE_SEC * (2 ** attempt), BACKOFF_CAP_SEC))
                continue
            raise ExtractionError(f"{name} API error {e.status_code}: {e}") from e
        except (APIConnectionError, APITimeoutError,
                openai.APIConnectionError, openai.APITimeoutError) as e:
            last_err = e
            time.sleep(min(BACKOFF_BASE_SEC * (2 ** attempt), BACKOFF_CAP_SEC))
            continue

    if resp is None:
        raise ExtractionError(
            f"Could not reach the {name} API after {MAX_ATTEMPTS} attempts: {last_err}"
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
