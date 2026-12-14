"""LLM failures must become a clear 503, never a generic 500. No network used."""

import json

import openai
import pytest

import function_app
import llm
from helpers import FakeClient, make_request


def timeout_error():
    # The HTTP library under openai: httpx2 in newer releases, httpx in older ones.
    try:
        import httpx2 as httpx
    except ImportError:
        import httpx

    return openai.APITimeoutError(request=httpx.Request("POST", "https://example.invalid"))


def test_client_has_timeout_and_retries():
    client = llm.get_client()
    assert client.timeout == llm.TIMEOUT_SECONDS == 60
    assert client.max_retries == llm.MAX_RETRIES == 3


def test_timeout_becomes_llm_unavailable(monkeypatch):
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient(timeout_error()))
    with pytest.raises(llm.LLMUnavailable):
        llm.review("x.py", "print(1)")


def test_endpoint_returns_503_when_llm_down(monkeypatch):
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient(timeout_error()))
    resp = function_app.review_code(make_request({"filename": "x.py", "code_content": "x=1"}))
    assert resp.status_code == 503
    assert json.loads(resp.get_body())["error"] == "LLM temporarily unavailable, try again"


def test_endpoint_rejects_missing_fields():
    resp = function_app.review_code(make_request({"filename": "x.py"}))
    assert resp.status_code == 400
