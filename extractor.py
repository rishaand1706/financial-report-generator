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

import fitz  # PyMuPDF
from groq import Groq, APIStatusError

from report_schema import REPORT_JSON_SPEC, EXTRACTION_SYSTEM_PROMPT

MODEL = os.environ.get("REPORT_MODEL", "llama-3.3-70b-versatile")
TPM_LIMIT = int(os.environ.get("REPORT_TPM_LIMIT", "12000"))
COMPLETION_TOKENS = int(os.environ.get("REPORT_COMPLETION_TOKENS", "4000"))
CHARS_PER_TOKEN = 3.2       # financial text is number-heavy; tokenizes densely
PROMPT_OVERHEAD_TOKENS = 2800  # system prompt + JSON spec + preamble

PAGE_MARK = re.compile(r"\n?--- page \d+ ---\n?")
BOILERPLATE = ("forward-looking", "safe harbour", "safe harbor", "disclaimer",
               "cautionary statement", "thank you")


def read_document(path: str) -> str:
    """Return plain text from a PDF, TXT, CSV or MD file (with page markers for PDFs)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        doc = fitz.open(path)
        pages = [f"\n--- page {i + 1} ---\n" + page.get_text("text") for i, page in enumerate(doc)]
        doc.close()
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


def _tidy(page: str) -> str:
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


def _parse_json(raw: str) -> dict:
    """Parse model output into JSON, tolerating code fences / stray prose."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start != -1 and end > start:
            return json.loads(raw[start : end + 1])
        raise


def extract_report_data(document_text: str, company_name: str) -> dict:
    """Send the (budget-fitted) document to the LLM and return the report dict."""
    client = Groq()  # uses GROQ_API_KEY from environment
    input_budget_tokens = TPM_LIMIT - COMPLETION_TOKENS - PROMPT_OVERHEAD_TOKENS - 400
    budget_chars = max(6000, int(input_budget_tokens * CHARS_PER_TOKEN))

    last_err = None
    for attempt in range(3):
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
        except APIStatusError as e:
            last_err = e
            if e.status_code in (413, 429):  # too large / rate limited: shrink & retry
                budget_chars = int(budget_chars * 0.6)
                time.sleep(5)
                continue
            raise
    else:
        raise last_err

    data = _parse_json(resp.choices[0].message.content)
    data.setdefault("company", {})
    if not data["company"].get("name"):
        data["company"]["name"] = company_name
    return data
