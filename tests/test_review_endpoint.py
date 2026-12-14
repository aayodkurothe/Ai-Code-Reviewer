"""POST /api/review-code and GET /api/get-report with the LLM mocked."""

import json

import azure.functions as func

import function_app
import llm
from helpers import VALID_REVIEW, FakeClient, make_request

BODY = {"filename": "buggy.py", "code_content": "import os\nos.system(input())\n"}


def get_report(name: str) -> func.HttpResponse:
    req = func.HttpRequest(
        method="GET", url="/api/get-report", body=b"", params={"report_filename": name}
    )
    return function_app.get_report(req)


def test_structured_response(monkeypatch):
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient(json.dumps(VALID_REVIEW)))
    resp = function_app.review_code(make_request(BODY))
    assert resp.status_code == 200
    data = json.loads(resp.get_body())
    assert data["parse_error"] is False
    assert data["score"] == 30
    assert data["severity_counts"] == {"High": 1, "Medium": 1, "Low": 0}
    assert [i["title"] for i in data["issues"]] == ["Command injection", "Division by zero"]

    report = json.loads(get_report(data["report_filename"]).get_body())
    assert report["review"]["summary"] == VALID_REVIEW["summary"]
    assert "raw_review" not in report


def test_parse_error_keeps_raw_text(monkeypatch):
    client = FakeClient("I think it is fine.", "Still not JSON, sorry.")
    monkeypatch.setattr(llm, "get_client", lambda: client)
    resp = function_app.review_code(make_request(BODY))
    assert resp.status_code == 200
    data = json.loads(resp.get_body())
    assert data["parse_error"] is True
    assert data["issues"] == []
    assert data["summary"] == "Still not JSON, sorry."

    report = json.loads(get_report(data["report_filename"]).get_body())
    assert report["raw_review"] == "Still not JSON, sorry."
    assert report["review"] is None


def test_get_report_rejects_bad_names():
    assert get_report("../secrets.json").status_code == 400
    assert get_report("missing.json").status_code == 404
