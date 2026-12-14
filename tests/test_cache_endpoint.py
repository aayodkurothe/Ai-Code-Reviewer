"""Second identical request is served from the cache without calling the LLM."""

import json

import function_app
import llm
from helpers import VALID_REVIEW, FakeClient, make_request

BODY = {"filename": "buggy.py", "code_content": "import os\nos.system(input())\n"}


def post(params=None, body=BODY):
    resp = function_app.review_code(make_request(body, params))
    assert resp.status_code == 200
    return json.loads(resp.get_body())


def test_second_request_is_cached(monkeypatch):
    client = FakeClient(json.dumps(VALID_REVIEW))  # only ONE reply available
    monkeypatch.setattr(llm, "get_client", lambda: client)

    first = post()
    second = post()

    assert len(client.calls) == 1
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["report_filename"] == first["report_filename"]
    assert second["issues"] == first["issues"]
    assert second["severity_counts"] == first["severity_counts"]


def test_force_true_bypasses_cache(monkeypatch):
    client = FakeClient(json.dumps(VALID_REVIEW), json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: client)

    first = post()
    forced = post({"force": "true"})

    assert len(client.calls) == 2
    assert forced["cached"] is False
    assert forced["report_filename"] != first["report_filename"]
    assert post()["report_filename"] == forced["report_filename"]  # cache now points here


def test_different_code_is_not_cached(monkeypatch):
    client = FakeClient(json.dumps(VALID_REVIEW), json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: client)
    post()
    post(body={**BODY, "code_content": BODY["code_content"] + "# changed\n"})
    assert len(client.calls) == 2


def test_parse_errors_are_not_cached(monkeypatch):
    client = FakeClient("bad", "still bad", json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: client)
    assert post()["parse_error"] is True
    again = post()
    assert again["cached"] is False and again["parse_error"] is False
    assert len(client.calls) == 3
