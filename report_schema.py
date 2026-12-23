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
    "currency_unit": "string — money unit of the document's main financial tables, e.g. 'Rs. cr' or 'Rs. bn' or 'Rs. mn'. Every money figure in this JSON is in this unit"
  },
  "summary_bullets": ["4-6 strings — key result takeaways with numbers"],
  "outlook_valuation": "1 paragraph (3-5 sentences) — what drove the period, and the outlook the document gives",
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
    "title": "string, e.g. 'Quarterly Financials'. Add 'Consolidated' or 'Standalone' only if the document says which",
    "columns": ["e.g. 'Q2FY26', 'Q2FY25', 'YoY Growth (%)', 'Q1FY26', 'QoQ Growth (%)'"],
    "rows": [{"label": "metric name, e.g. Sales / EBITDA / Margin (%) / PAT / EPS", "values": ["strings, one per column"]}]
  },
  "annual_summary": {
    "columns": ["3-5 fiscal years, e.g. 'FY24A','FY25A','FY26E'"],
    "rows": [{"label": "e.g. Sales / Growth (%) / EBITDA / EBITDA Margin (%) / Adj. PAT / EPS / P/E / P/B / ROE (%)", "values": ["strings"]}]
  },
  "key_highlights": ["5-7 strings — first what the document says drove revenue and profit, acquisitions included; then net debt and leverage; segments; guidance"],
  "investment_positives": ["3-5 strings — bull-case points / reasons to own the stock, or [] if none stated"],
  "investment_risks": ["3-5 strings — net debt and leverage first, if the document gives them; then other risks to the thesis, or [] if none stated"],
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
    "ebitda_margin_pct": ["numbers or nulls — EBITDA / revenue"],
    "pat": ["numbers or nulls"],
    "pat_margin_pct": ["numbers or nulls — PAT / revenue; never ROA, ROE or NIM"],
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

How to read the document text:
- Columns are separated by three spaces: a table row is "label   value   value", in the order of the
  header row above it.
- "FY25: 48,053   FY26: 54,236" is a chart. Each value belongs to the label before it. Several values
  after one label are several series, listed from the top of the chart down.

Rules:
- Use ONLY facts from the provided document. Never invent numbers.
- If a field is not present and cannot be computed from the document, set it to null (or [] for lists).
- Never fill a year or a figure from memory, even a well-known one: use null. Every figure is checked
  against the document afterwards, and one that is not there is removed from the report.
- UNITS: write every money figure in company.currency_unit. Documents often use crore in prose and
  million in tables, so convert the number; never just swap the unit name. 1 crore = 10 mn = 0.01 bn;
  1 lakh = 0.1 mn; 1 bn = 100 crore. Example: "₹1,705 crore" in a Rs. mn report is "Rs. 17,050 mn",
  NOT "Rs. 1,705 mn".
- ONE ROW, ONE LINE ITEM: every value in a table row must come from the same line item of the document.
  Never complete a row with a different item (e.g. "Income from operations" for two years, then "Total
  income" for the next two). Where the exact item is not given for a period, use null.
- Write "consolidated" or "standalone" only where the document itself says so.
- You MAY compute simple derived values (growth %, margins) from numbers in the document.
- If the document contains no broker rating/target price, you may propose a rating of null and leave
  target_price/cmp null — do NOT fabricate a price.
- Keep all table values as short strings exactly as a research report would print them (e.g. "7,167", "1.6", "-35.0").
- CRITICAL — quarter vs full-year: source tables often place a full-year column (e.g. "FY2025")
  next to quarterly columns (e.g. "Q2-2025", "Q1-2026", "Q2-2026", "Q2-o-Q2 %"). Whenever a metric
  is quoted together with a YoY/QoQ growth %, the value MUST be the LATEST QUARTER's figure — never
  the full-year column. Example: if the P&L shows PAT of 472.27 (FY2025) and 123.59 (Q2-2026) with
  5.2% YoY growth, write "₹123.59 bn (+5.2% YoY)", NOT "₹472.27 bn". This applies to every
  summary_bullet and key_highlight.
- In quarterly_financials, each quarter column cell must contain THAT quarter's value. Never place a
  full-year/annual total in a quarterly column (a Q2FY25 cell must be the Q2 figure, not the FY total).
- Prefer the document's own "<metric> grew by X% y-o-y to ₹Y" statements (usually on a highlights or
  summary slide) for number-and-growth pairings — they state the correct quarter value directly.
- Footnote marks: a number may carry a trailing superscript footnote reference that can get flattened
  into the digits (e.g. a net interest margin printed "4.27" with a footnote may appear as "4.272").
  Report the clean value. Margins and ratios are normally given to 2 decimal places, so treat an
  otherwise-3-decimal ratio whose siblings are 2-decimal as a footnote artifact and drop the last digit.
- Be consistent about standalone vs consolidated figures within summary_bullets: if the document
  reports both, pick ONE basis (prefer consolidated) and use it across all the headline bullets.
- For financial_statements, pick 8-14 of the most important rows per statement using the company's own
  line items. For banks use NII/provisions/deposits/advances style items; for industrials use
  revenue/EBITDA/debt style items.
- Charts arrays must be plain numbers (not strings); use null for gaps. Give at least 4 quarters where available.
- Missing values must be JSON null — NEVER the string "null", "NA" or "-".
- Chart series: include only quarters whose figures actually appear in the document. Do NOT
  interpolate or estimate intermediate quarters. Two data points are enough.
- DRIVERS: name what the document says drove revenue and profit, acquisitions first. Give a reason or a
  forecast only if the document does.
- DEBT: compare net debt or leverage with an earlier date only if one chart line or table row gives both
  dates; otherwise give the latest figure alone. If it rose, do not call the balance sheet healthy.
- investment_positives / investment_risks: extract from the document's commentary; if the
  document states none, return []. Do NOT invent generic boilerplate risks.
- peer_comparison: ONLY populate rows if the document actually names peer companies with
  comparable metrics; otherwise return "rows": []. Never fabricate peers or their numbers.
- valuation_multiples: include only multiples present or directly computable from the document.
- Respond with a single JSON object matching the spec. No markdown, no commentary."""
