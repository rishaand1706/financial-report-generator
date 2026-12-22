"""Unit tests for extractor.py helpers that don't require the LLM/network."""
import re

import pytest

from extractor import (
    CHARS_PER_TOKEN,
    PROMPT_OVERHEAD_TOKENS,
    PROVIDERS,
    _parse_json,
    _strip_trailing_commas,
    condense_to_budget,
    _digit_score,
    read_document,
)
from report_schema import EXTRACTION_SYSTEM_PROMPT, REPORT_JSON_SPEC


def test_parse_json_plain():
    assert _parse_json('{"a": 1}') == {"a": 1}


def test_parse_json_code_fence():
    assert _parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_bare_fence():
    assert _parse_json('```\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_with_prose_wrapper():
    raw = 'Here is the JSON you asked for:\n{"a": 1, "b": [2,3]}\nHope that helps!'
    assert _parse_json(raw) == {"a": 1, "b": [2, 3]}


def test_parse_json_trailing_comma():
    assert _parse_json('{"a": 1, "b": [2, 3,],}') == {"a": 1, "b": [2, 3]}


def test_parse_json_fenced_with_trailing_comma():
    assert _parse_json('```json\n{"a": 1,}\n```') == {"a": 1}


def test_parse_json_raises_on_garbage():
    with pytest.raises(ValueError):
        _parse_json("not json at all")


def test_parse_json_raises_on_empty():
    with pytest.raises(ValueError):
        _parse_json("   ")


def test_parse_json_rejects_non_object():
    with pytest.raises(ValueError):
        _parse_json("[1, 2, 3]")


def test_strip_trailing_commas():
    assert _strip_trailing_commas('{"a":1,}') == '{"a":1}'
    assert _strip_trailing_commas('[1,2,]') == '[1,2]'
    assert _strip_trailing_commas('{"a":1}') == '{"a":1}'  # no-op when clean


def test_condense_plain_text_truncates():
    text = "x" * 5000
    out = condense_to_budget(text, 1000)
    assert len(out) <= 1000


def test_condense_drops_boilerplate_pages():
    text = (
        "\n--- page 1 ---\nThis is a safe harbor disclaimer with forward-looking statements.\n"
        "\n--- page 2 ---\nRevenue 1234 EBITDA 567 PAT 89 margins 12.3 growth 45.6\n"
    )
    out = condense_to_budget(text, 100_000)
    assert "1234" in out          # numeric page kept
    assert "safe harbor" not in out  # boilerplate page dropped


def test_digit_score():
    assert _digit_score("abc123") == 3
    assert _digit_score("no digits here") == 0


def test_read_document_txt(tmp_path):
    p = tmp_path / "doc.txt"
    p.write_text("Hello 123 world")
    assert read_document(str(p)) == "Hello 123 world"


def test_read_document_rejects_unknown_ext(tmp_path):
    p = tmp_path / "doc.xyz"
    p.write_text("data")
    with pytest.raises(ValueError):
        read_document(str(p))


def test_read_document_rejects_empty(tmp_path):
    p = tmp_path / "empty.txt"
    p.write_text("   \n  ")
    with pytest.raises(ValueError):
        read_document(str(p))


# ------------------------------------------------------------ character budget

def _deck(*pages):
    return "\n" + "\n".join(f"--- page {i + 1} ---\n{body}" for i, body in enumerate(pages))


def test_budget_keeps_statement_pages_over_denser_ones():
    """A map or a peer table can hold more digits than the income statement."""
    dense = "Branch codes " + "123456789 " * 60
    statement = "Profit and Loss Statement\nTotal income   5,670.4   5,398.4\nProfit after tax   1,701.9   1,598.5\n" \
                "Net interest income   2,460.8   2,315.4"
    out = condense_to_budget(_deck(dense, dense, statement), len(dense) + len(statement) + 10)
    assert "1,701.9" in out
    assert out.count("Branch codes") == 1


def test_budget_logs_the_pages_it_leaves_out(caplog):
    page = "Balance Sheet " + "1,234 " * 50
    with caplog.at_level("WARNING", logger="extractor"):
        condense_to_budget(_deck(page, "Our history. Founded in 1994.", page), 2 * len(page) + 4)
    assert "left out 1 of 3 pages: [2]" in caplog.text


def test_budget_fits_a_49_page_deck_in_layout_text():
    """Home First is 68.6K characters in layout text; the old budget was 66.5K."""
    gemini = PROVIDERS["gemini"]
    tokens = gemini["tpm_limit"] - gemini["completion_tokens"] - PROMPT_OVERHEAD_TOKENS - 400
    assert tokens * CHARS_PER_TOKEN > 100_000


def test_condensed_pages_keep_their_columns():
    out = condense_to_budget(_deck("PAT   1,701.9   1,598.5  1,318.5", "ROE\t14.9%"), 10_000)
    assert "PAT   1,701.9   1,598.5 1,318.5" in out
    assert "ROE   14.9%" in out


# ---------------------------------------------------------------- CSV and TSV

@pytest.mark.parametrize("name,text", [
    ("t.csv", 'Particulars,Q2FY26,Q2FY25\nRevenue,5361,3459\n"EBITDA, reported","3,180","1,907"\nOne-offs,,20\n'),
    ("t.csv", 'Particulars;Q2FY26;Q2FY25\nRevenue;5361;3459\n"EBITDA, reported";3,180;1,907\nOne-offs;;20\n'),
    ("t.tsv", "Particulars\tQ2FY26\tQ2FY25\nRevenue\t5361\t3459\nEBITDA, reported\t3,180\t1,907\nOne-offs\t\t20\n"),
])
def test_tables_are_read_as_rows_and_columns(tmp_path, name, text):
    """"Revenue,5361,3459" would otherwise read as one odd number."""
    (tmp_path / name).write_text(text)
    assert read_document(str(tmp_path / name)).split("\n") == [
        "Particulars   Q2FY26   Q2FY25", "Revenue   5361   3459",
        "EBITDA, reported   3,180   1,907", "One-offs   -   20"]


# ---------------------------------------------------------------- prompt rules

def test_prompt_states_correct_unit_conversions():
    value = {"crore": 1e7, "mn": 1e6, "bn": 1e9, "lakh": 1e5}
    chains = re.findall(r"1 (?:crore|lakh|bn) = [^;.]*?\d+(?:\.\d+)? \w+(?: = [\d.]+ \w+)*", EXTRACTION_SYSTEM_PROMPT)
    assert len(chains) == 3
    for chain in chains:
        amounts = {round(float(n) * value[unit]) for n, unit in re.findall(r"([\d.]+) (\w+)", chain)}
        assert len(amounts) == 1, chain


@pytest.mark.parametrize("rule", [
    "company.currency_unit", "ONE ROW, ONE LINE ITEM", "from memory", 'Write "consolidated" or "standalone" only',
    "Columns are separated by three spaces"])
def test_prompt_covers_each_rule(rule):
    assert rule in EXTRACTION_SYSTEM_PROMPT


def test_prompt_example_converts_the_number_not_just_the_unit():
    assert '"Rs. 17,050 mn"' in EXTRACTION_SYSTEM_PROMPT


def test_prompt_still_fits_its_token_allowance():
    # about 3.7 characters a token (o200k tokenizer, on this text)
    assert len(EXTRACTION_SYSTEM_PROMPT + REPORT_JSON_SPEC) / 3.6 < PROMPT_OVERHEAD_TOKENS
