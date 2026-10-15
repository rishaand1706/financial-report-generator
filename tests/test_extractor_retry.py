"""Tests for extract_report_data's retry / error handling, with the Groq
client mocked (no network). These cover the hardening that can't otherwise be
exercised in an environment without Groq access.
"""
import httpx
import pytest

import extractor
from extractor import ExtractionError, extract_report_data
from groq import APIConnectionError, AuthenticationError, RateLimitError, InternalServerError


# --- fakes ------------------------------------------------------------------

class _Msg:
    content = '{"company": {"name": "FromModel"}, "summary_bullets": ["x"]}'


class _Choice:
    message = _Msg()


class _Resp:
    choices = [_Choice()]


class _FakeCompletions:
    def __init__(self, behaviors):
        self.behaviors = behaviors
        self.calls = 0

    def create(self, **kwargs):
        b = self.behaviors[min(self.calls, len(self.behaviors) - 1)]
        self.calls += 1
        if isinstance(b, Exception):
            raise b
        return b


class _FakeClient:
    def __init__(self, behaviors):
        self.chat = type("chat", (), {"completions": _FakeCompletions(behaviors)})()


def _req():
    return httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def _rate_limit(retry_after=None):
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    return RateLimitError("rate limited", response=httpx.Response(429, headers=headers, request=_req()), body=None)


def _conn_err():
    return APIConnectionError(request=_req())


def _server_err():
    return InternalServerError("boom", response=httpx.Response(500, request=_req()), body=None)


def _auth_err():
    return AuthenticationError("bad key", response=httpx.Response(401, request=_req()), body=None)


@pytest.fixture(autouse=True)
def _fast_and_keyed(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)  # a Gemini key would take precedence
    monkeypatch.setattr(extractor.time, "sleep", lambda *_a, **_k: None)  # no real backoff


def _patch_client(monkeypatch, behaviors):
    holder = {}

    def _factory(*_a, **_k):   # accepts api_key= like the real Groq client
        client = _FakeClient(behaviors)
        holder["client"] = client
        return client

    monkeypatch.setattr(extractor, "Groq", _factory)
    return holder


# --- tests ------------------------------------------------------------------

def test_success_first_try(monkeypatch):
    _patch_client(monkeypatch, [_Resp()])
    data = extract_report_data("some doc", "ACME")
    assert data["company"]["name"] == "FromModel"


def test_company_name_defaulted_when_model_omits(monkeypatch):
    class _Msg2:
        content = '{"summary_bullets": []}'
    resp = type("R", (), {"choices": [type("C", (), {"message": _Msg2()})()]})()
    _patch_client(monkeypatch, [resp])
    data = extract_report_data("doc", "Fallback Co")
    assert data["company"]["name"] == "Fallback Co"


def test_retries_on_connection_error(monkeypatch):
    holder = _patch_client(monkeypatch, [_conn_err(), _Resp()])
    data = extract_report_data("doc", "ACME")
    assert data["company"]["name"] == "FromModel"
    assert holder["client"].chat.completions.calls == 2


def test_retries_on_rate_limit(monkeypatch):
    holder = _patch_client(monkeypatch, [_rate_limit(retry_after=1), _Resp()])
    extract_report_data("doc", "ACME")
    assert holder["client"].chat.completions.calls == 2


def test_retries_on_server_error(monkeypatch):
    holder = _patch_client(monkeypatch, [_server_err(), _Resp()])
    extract_report_data("doc", "ACME")
    assert holder["client"].chat.completions.calls == 2


def test_auth_error_raises_immediately(monkeypatch):
    holder = _patch_client(monkeypatch, [_auth_err(), _Resp()])
    with pytest.raises(ExtractionError, match="key"):
        extract_report_data("doc", "ACME")
    assert holder["client"].chat.completions.calls == 1  # not retried


def test_gives_up_after_max_attempts(monkeypatch):
    monkeypatch.setattr(extractor, "MAX_ATTEMPTS", 3)
    holder = _patch_client(monkeypatch, [_conn_err()])  # always fails
    with pytest.raises(ExtractionError, match="attempts"):
        extract_report_data("doc", "ACME")
    assert holder["client"].chat.completions.calls == 3


def test_missing_key_raises(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(ExtractionError, match="GROQ_API_KEY"):
        extract_report_data("doc", "ACME")


def test_retry_after_header_is_honoured(monkeypatch):
    slept = []
    monkeypatch.setattr(extractor.time, "sleep", lambda s: slept.append(s))
    _patch_client(monkeypatch, [_rate_limit(retry_after=2), _Resp()])
    extract_report_data("doc", "ACME")
    assert 2 in slept  # server-provided Retry-After respected
