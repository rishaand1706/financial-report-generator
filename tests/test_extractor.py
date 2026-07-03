"""Unit tests for extractor.py helpers that don't require the LLM/network."""
import pytest

from extractor import (
    _parse_json,
    _strip_trailing_commas,
    condense_to_budget,
    _digit_score,
    read_document,
)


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
