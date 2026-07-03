"""
report_schema.py — Single source of truth for the report template fields.

Every field the PDF template can render is defined here. The LLM is asked to
return JSON matching REPORT_JSON_SPEC; anything it cannot find in the source
document must be null (scalars) or [] (lists). The PDF renderer shows "—"
for missing values, so partial data degrades gracefully.

To add a new field: add it to the spec below, then render it in pdf_template.py.
"""

# This spec is embedded verbatim in the extraction prompt. Keep keys stable.
REPORT_JSON_SPEC = r"""
{
  "company": {
    "name": "string",
    "sector": "string or null",
    "rating": "one of BUY | ACCUMULATE | HOLD | REDUCE | SELL, or null if not inferable",
    "rating_rationale": "one short sentence explaining the rating, or null",
    "target_price": "number or null (12-month target, in Rs)",
    "cmp": "number or null (current market price, in Rs)",
    "return_pct": "number or null (implied upside %, target vs CMP)",
    "stock_type": "Large Cap | Mid Cap | Small Cap or null",
    "bloomberg_code": "string or null",
    "nse_code": "string or null",
    "bse_code": "string or null",
    "time_frame": "string or null, e.g. '12 Months'",
    "report_period": "string, e.g. 'Q2FY26 Result Update'",
    "headline": "string — one punchy report title line (<= 60 chars)",
    "description": "2-3 sentence company description",
    "currency_unit": "string describing money unit used in tables, e.g. 'Rs. cr' or 'Rs. bn' or 'Rs. mn'"
  },
  "summary_bullets": ["4-6 strings — key result takeaways with numbers"],
  "outlook_valuation": "1 paragraph (4-6 sentences) — outlook and valuation view",
  "company_data": {
    "market_cap": "string or null", "week52_high_low": "string or null",
    "enterprise_value": "string or null", "outstanding_shares": "string or null",
    "free_float_pct": "string or null", "dividend_yield_pct": "string or null",
    "avg_volume": "string or null", "beta": "string or null", "face_value": "string or null"
  },
  "shareholding": {
    "period_labels": ["up to 3 strings, oldest first, e.g. 'Q4FY25'"],
    "rows": [{"category": "Promoters | FIIs | MFs/Institutions | Public | Others", "values": ["strings, one per period, null if unknown"]}]
  },
  "price_performance": {
    "periods": ["3 Month", "6 Month", "1 Year"],
    "absolute": ["3 strings or nulls"], "benchmark": ["3 strings or nulls"], "relative": ["3 strings or nulls"]
  },
  "quarterly_financials": {
    "title": "string, e.g. 'Quarterly Financials Consolidated'",
    "columns": ["e.g. 'Q2FY26', 'Q2FY25', 'YoY Growth (%)', 'Q1FY26', 'QoQ Growth (%)'"],
    "rows": [{"label": "metric name, e.g. Sales / EBITDA / Margin (%) / PAT / EPS", "values": ["strings, one per column"]}]
  },
  "annual_summary": {
    "columns": ["3-5 fiscal years, e.g. 'FY24A','FY25A','FY26E'"],
    "rows": [{"label": "e.g. Sales / Growth (%) / EBITDA / EBITDA Margin (%) / Adj. PAT / EPS / P/E / P/B / ROE (%)", "values": ["strings"]}]
  },
  "key_highlights": ["5-7 strings — detailed commentary bullets (operational drivers, segments, guidance)"],
  "investment_positives": ["3-5 strings — bull-case points / reasons to own the stock, or [] if none stated"],
  "investment_risks": ["3-5 strings — key risks to the thesis (macro, execution, regulatory), or [] if none stated"],
  "valuation_multiples": {
    "columns": ["2-5 fiscal years, e.g. 'FY24A','FY25E','FY26E'"],
    "rows": [{"label": "P/E (x) / P/B (x) / EV/EBITDA (x) / EV/Sales (x) / Dividend Yield (%) / ROE (%) / ROCE (%)", "values": ["strings, one per year, null if unknown"]}]
  },
  "peer_comparison": {
    "note": "Only fill if the document names comparable peers/competitors with metrics. Otherwise leave rows [].",
    "columns": ["Company", "M-Cap", "P/E (x)", "P/B (x)", "ROE (%)", "Div Yld (%)"],
    "rows": [{"values": ["strings, one per column; the FIRST value is the company/peer name"]}]
  },
  "estimate_changes": {
    "available": "boolean — true only if old vs new estimates exist in the document",
    "columns": ["e.g. 'FY26E old','FY26E new','Change (%)'"],
    "rows": [{"label": "Revenue / EBITDA / PAT / EPS", "values": ["strings"]}]
  },
  "charts": {
    "quarter_labels": ["4-8 recent quarter labels, oldest first, e.g. 'Q3FY25'"],
    "revenue": ["numbers, one per quarter, null where unknown"],
    "revenue_growth_pct": ["numbers or nulls — YoY or QoQ growth %"],
    "ebitda": ["numbers or nulls"],
    "ebitda_margin_pct": ["numbers or nulls"],
    "pat": ["numbers or nulls"],
    "pat_margin_pct": ["numbers or nulls"],
    "segment_labels": ["optional: 2-6 business segment/mix names for a breakdown chart"],
    "segment_values": ["numbers matching segment_labels (revenue or capacity mix)"],
    "segment_title": "string title for the segment chart, or null"
  },
  "financial_statements": {
    "note": "Use the statement structure natural to the company (bank vs industrial vs services).",
    "profit_loss": {"title": "Profit & Loss", "columns": ["years"], "rows": [{"label": "string", "values": ["strings"]}]},
    "balance_sheet": {"title": "Balance Sheet", "columns": ["years/dates"], "rows": [{"label": "string", "values": ["strings"]}]},
    "cashflow": {"title": "Cashflow", "columns": ["years"], "rows": [{"label": "string", "values": ["strings"]}]},
    "ratios": {"title": "Ratios", "columns": ["years"], "rows": [{"label": "string", "values": ["strings"]}]}
  }
}
"""

EXTRACTION_SYSTEM_PROMPT = """You are a sell-side equity research analyst. You turn raw company
documents (results presentations, filings, spreadsheets) into a structured research report.

Rules:
- Use ONLY facts from the provided document. Never invent numbers.
- If a field is not present and cannot be computed from the document, set it to null (or [] for lists).
- You MAY compute simple derived values (growth %, margins) from numbers in the document.
- If the document contains no broker rating/target price, you may propose a rating of null and leave
  target_price/cmp null — do NOT fabricate a price.
- Keep all table values as short strings exactly as a research report would print them (e.g. "7,167", "1.6", "-35.0").
- For financial_statements, pick 8-14 of the most important rows per statement using the company's own
  line items. For banks use NII/provisions/deposits/advances style items; for industrials use
  revenue/EBITDA/debt style items.
- Charts arrays must be plain numbers (not strings); use null for gaps. Give at least 4 quarters where available.
- Missing values must be JSON null — NEVER the string "null", "NA" or "-".
- Chart series: include only quarters whose figures actually appear in the document. Do NOT
  interpolate or estimate intermediate quarters. Two data points are enough.
- investment_positives / investment_risks: extract from the document's commentary; if the
  document states none, return []. Do NOT invent generic boilerplate risks.
- peer_comparison: ONLY populate rows if the document actually names peer companies with
  comparable metrics; otherwise return "rows": []. Never fabricate peers or their numbers.
- valuation_multiples: include only multiples present or directly computable from the document.
- Respond with a single JSON object matching the spec. No markdown, no commentary."""
