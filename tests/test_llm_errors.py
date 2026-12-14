"""LLM failures must become a clear 503, never a generic 500. No network used."""

import json
from types import SimpleNamespace

import azure.functions as func
import openai
import pytest

import function_app
import llm


class FakeClient:
    """Stands in for openai.OpenAI: .chat.completions.create() raises or returns."""

    def __init__(self, result):
        self.result = result
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_request(body: dict) -> func.HttpRequest:
    return func.HttpRequest(
        method="POST",
        url="/api/review-code",
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )


def timeout_error():
    import httpx2 as httpx  # the HTTP library the installed openai package uses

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


def test_endpoint_success_with_mocked_llm(monkeypatch):
    monkeypatch.setattr(llm, "review", lambda name, code: ("Looks fine.", None))
    resp = function_app.review_code(make_request({"filename": "x.py", "code_content": "x=1"}))
    assert resp.status_code == 200
    assert json.loads(resp.get_body())["status"] == "success"


def test_endpoint_rejects_missing_fields():
    resp = function_app.review_code(make_request({"filename": "x.py"}))
    assert resp.status_code == 400
