"""
generate_report.py — CLI: build a report PDF without the web UI.

Usage:
  .venv/bin/python generate_report.py "ICICI Bank" "path/to/doc.pdf" [out.pdf]
"""
import json
import sys

from dotenv import load_dotenv

load_dotenv()

from extractor import read_document, extract_report_data
from validator import validate_and_derive
from pdf_template import build_pdf


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    company, doc_path = sys.argv[1], sys.argv[2]
    out_path = sys.argv[3] if len(sys.argv) > 3 else f"{company.replace(' ', '_')}_Research_Report.pdf"

    print(f"Reading {doc_path} ...")
    text = read_document(doc_path)
    print(f"Extracting report data for {company} ({len(text):,} chars sent to LLM) ...")
    data = extract_report_data(text, company)
    data = validate_and_derive(data)
    val = data.get("validation") or {}
    print(f"Verification: {val.get('total', 0)} checks — {val.get('counts')}")

    json_path = out_path.rsplit(".", 1)[0] + ".json"
    with open(json_path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"Structured data saved to {json_path}")

    with open(out_path, "wb") as f:
        f.write(build_pdf(data))
    print(f"Report written to {out_path}")


if __name__ == "__main__":
    main()
