"""Tests for choosing between Gemini and Groq, and for what each one is sent.

Both SDK clients are replaced with fakes, so no test reaches either API.
"""
import httpx
import openai
import pytest

import extractor
from extractor import ExtractionError, extract_report_data

GOOD_JSON = '{"company": {"name": "FromModel"}}'


class _FakeClient:
    """Stands in for both SDK clients; records constructor and request arguments."""

    def __init__(self, behaviors, **init_kwargs):
        self.init_kwargs = init_kwargs
        self.behaviors = behaviors
        self.requests = []
        self.chat = type("chat", (), {"completions": self})()

    def create(self, **kwargs):
        self.requests.append(kwargs)
        b = self.behaviors[min(len(self.requests), len(self.behaviors)) - 1]
        if isinstance(b, Exception):
            raise b
        msg = type("M", (), {"content": b})()
        return type("R", (), {"choices": [type("C", (), {"message": msg})()]})()


@pytest.fixture(autouse=True)
def _no_keys_no_sleep(monkeypatch):
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(extractor.time, "sleep", lambda *_a, **_k: None)


def _patch_clients(monkeypatch, behaviors=(GOOD_JSON,)):
    made = {}

    def factory(provider):
        def _make(**kwargs):
            made[provider] = _FakeClient(list(behaviors), **kwargs)
            return made[provider]
        return _make

    monkeypatch.setattr(extractor, "OpenAI", factory("gemini"))
    monkeypatch.setattr(extractor, "Groq", factory("groq"))
    return made


def _gemini_error(cls, status):
    req = httpx.Request("POST", extractor.GEMINI_BASE_URL + "chat/completions")
    return cls("error", response=httpx.Response(status, request=req), body=None)


# --- which provider -----------------------------------------------------------

def test_server_gemini_key_wins_over_groq(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-server")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-server")
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME")
    assert list(made) == ["gemini"]
    assert made["gemini"].init_kwargs == {"api_key": "AIza-server",
                                          "base_url": extractor.GEMINI_BASE_URL}


def test_groq_used_when_only_its_key_is_set(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-server")
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME")
    assert list(made) == ["groq"]


@pytest.mark.parametrize("key, provider", [("AQ.UserKey", "gemini"), ("AIzaUserKey", "gemini"),
                                           ("gsk_user_key", "groq")])
def test_request_key_picks_provider_by_shape(monkeypatch, key, provider):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-server")
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME", api_key=key)
    assert list(made) == [provider]
    assert made[provider].init_kwargs["api_key"] == key


def test_placeholder_server_key_is_ignored(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "paste-your-key-here")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-server")
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME")
    assert list(made) == ["groq"]


@pytest.mark.parametrize("key", ["AQ.misnamed", "AIza-misnamed"])
def test_server_key_shape_beats_its_variable_name(monkeypatch, key):
    """A Gemini key saved under GROQ_API_KEY still goes to Gemini."""
    monkeypatch.setenv("GROQ_API_KEY", key)
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME")
    assert list(made) == ["gemini"]
    assert made["gemini"].init_kwargs["api_key"] == key
    assert extractor.configured_providers() == {"gemini"}


def test_auth_error_names_the_variable_the_key_came_from(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "AIza-misnamed")
    _patch_clients(monkeypatch, [_gemini_error(openai.AuthenticationError, 401)])
    with pytest.raises(ExtractionError, match="Gemini rejected the API key.*Check GROQ_API_KEY"):
        extract_report_data("doc", "ACME")


def test_auth_error_for_a_typed_key_points_at_the_app(monkeypatch):
    _patch_clients(monkeypatch, [_gemini_error(openai.AuthenticationError, 401)])
    with pytest.raises(ExtractionError, match="key entered in the app"):
        extract_report_data("doc", "ACME", api_key="AIzaTyped")


def test_missing_keys_message_names_both(monkeypatch):
    _patch_clients(monkeypatch)
    with pytest.raises(ExtractionError, match="GEMINI_API_KEY or GROQ_API_KEY"):
        extract_report_data("doc", "ACME")


# --- what each provider is sent -------------------------------------------------

def test_gemini_request_keeps_thinking_low_and_temperature_default(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-server")
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME")
    sent = made["gemini"].requests[0]
    assert sent["model"] == extractor.PROVIDERS["gemini"]["model"]
    assert sent["reasoning_effort"] == extractor.GEMINI_REASONING_EFFORT
    assert sent["max_tokens"] == extractor.PROVIDERS["gemini"]["completion_tokens"]
    assert sent["response_format"] == {"type": "json_object"}
    assert "temperature" not in sent and "max_completion_tokens" not in sent


def test_groq_request_is_unchanged(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk-server")
    made = _patch_clients(monkeypatch)
    extract_report_data("doc", "ACME")
    sent = made["groq"].requests[0]
    assert sent["model"] == extractor.PROVIDERS["groq"]["model"]
    assert sent["temperature"] == 0.2
    assert sent["max_completion_tokens"] == extractor.PROVIDERS["groq"]["completion_tokens"]
    assert "reasoning_effort" not in sent


def test_gemini_reads_a_larger_slice_of_the_document(monkeypatch):
    """Groq's 8k TPM forces a small slice; Gemini's budget fits a whole deck."""
    doc = "\n\n".join(f"Revenue {i} EBITDA {i} PAT {i} " * 40 for i in range(60))
    sizes = {}
    for provider, env, key in (("gemini", "GEMINI_API_KEY", "AIza-k"), ("groq", "GROQ_API_KEY", "gsk-k")):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.setenv(env, key)
        made = _patch_clients(monkeypatch)
        extract_report_data(doc, "ACME")
        sizes[provider] = len(made[provider].requests[0]["messages"][1]["content"])
        monkeypatch.delenv(env, raising=False)
    assert sizes["gemini"] > 2 * sizes["groq"]


def test_first_groq_request_fits_its_tokens_per_minute(monkeypatch):
    """Measured with gpt-oss's tokenizer: 3.6 characters a token for the prompt,
    2.2 for pages dense with numbers. A request over the limit is refused outright."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk-server")
    made = _patch_clients(monkeypatch)
    page = "Revenue from operations   5,361   3,459   55%\n" * 20
    extract_report_data("".join(f"\n--- page {i} ---\n{page}" for i in range(1, 60)), "ACME")
    sent, limits = made["groq"].requests[0], extractor.PROVIDERS["groq"]
    text = "".join(m["content"] for m in sent["messages"])
    document = text.split("SOURCE DOCUMENT START ===")[1]
    assert document.count("Revenue from operations") >= 20
    tokens = (len(text) - len(document)) / 3.6 + len(document) / 2.2 + limits["completion_tokens"]
    assert tokens <= limits["tpm_limit"]


# --- Gemini errors go through the same retry rules ------------------------------

def test_gemini_rate_limit_is_retried(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-server")
    made = _patch_clients(monkeypatch, [_gemini_error(openai.RateLimitError, 429), GOOD_JSON])
    assert extract_report_data("doc", "ACME")["company"]["name"] == "FromModel"
    assert len(made["gemini"].requests) == 2


def test_gemini_auth_error_names_its_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-server")
    made = _patch_clients(monkeypatch, [_gemini_error(openai.AuthenticationError, 401)])
    with pytest.raises(ExtractionError, match="Gemini rejected the API key.*GEMINI_API_KEY"):
        extract_report_data("doc", "ACME")
    assert len(made["gemini"].requests) == 1


def test_gemini_bad_request_is_not_retried(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-server")
    made = _patch_clients(monkeypatch, [_gemini_error(openai.BadRequestError, 400)])
    with pytest.raises(ExtractionError, match="Gemini API error 400"):
        extract_report_data("doc", "ACME")
    assert len(made["gemini"].requests) == 1
