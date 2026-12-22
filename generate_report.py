"""generate_report.py — build a report PDF without the web UI.

Usage:
  # Extract from a source document via the LLM, then render:
  .venv/bin/python generate_report.py "ICICI Bank" "path/to/doc.pdf" [out.pdf]

  # Skip the LLM and render straight from a saved extractor JSON (offline;
  # handy when the Groq API is unavailable or for debugging the mapping):
  .venv/bin/python generate_report.py --from-json "path/to/data.json" [out.pdf]
"""
import json
import os
import sys

from dotenv import load_dotenv

load_dotenv()

from extractor import ExtractionError, extract_report_data, read_document
from grounding import Source
from market_data import enrich as enrich_market_data
from pdf_template import build_pdf
from validator import ground_company_data, validate_and_derive


def _write_outputs(data: dict, out_path: str, source_json: str = None, text: str = None) -> None:
    source = Source(text) if text else None
    if source:
        data = ground_company_data(data, source)   # before Yahoo fills the blanks
    data = enrich_market_data(data)   # best-effort live Company Data / CMP
    data = validate_and_derive(data, source)
    val = data.get("validation") or {}
    print(f"Verification: {val.get('total', 0)} checks — {val.get('counts')}")

    json_path = out_path.rsplit(".", 1)[0] + ".json"
    # Never clobber the input file (can happen for --from-json with no out arg).
    if source_json and os.path.abspath(json_path) == os.path.abspath(source_json):
        print(f"Skipping sidecar JSON — would overwrite the input {source_json}")
    else:
        with open(json_path, "w") as f:
            json.dump(data, f, indent=2)
        print(f"Structured data saved to {json_path}")

    with open(out_path, "wb") as f:
        f.write(build_pdf(data))
    print(f"Report written to {out_path}")


def main() -> int:
    args = sys.argv[1:]

    # Offline path: render an existing extractor JSON without calling the LLM.
    if args and args[0] == "--from-json":
        if len(args) < 2:
            print(__doc__)
            return 1
        json_path = args[1]
        out_path = args[2] if len(args) > 2 else json_path.rsplit(".", 1)[0] + ".pdf"
        print(f"Loading extracted data from {json_path} ...")
        with open(json_path) as f:
            data = json.load(f)
        _write_outputs(data, out_path, source_json=json_path)
        return 0

    if len(args) < 2:
        print(__doc__)
        return 1

    company, doc_path = args[0], args[1]
    out_path = args[2] if len(args) > 2 else f"{company.replace(' ', '_')}_Research_Report.pdf"

    print(f"Reading {doc_path} ...")
    text = read_document(doc_path)
    print(f"Read {len(text):,} chars from {doc_path}; condensing to the model's token budget ...")
    try:
        data = extract_report_data(text, company)
    except ExtractionError as e:
        print(f"Extraction failed: {e}", file=sys.stderr)
        return 2
    _write_outputs(data, out_path, text=text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
