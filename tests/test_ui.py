"""GET /api/ui serves the self-contained page."""

import json
import re

import azure.functions as func

import function_app
import llm
from helpers import VALID_REVIEW, FakeClient, make_request


def get_ui() -> func.HttpResponse:
    return function_app.ui(func.HttpRequest(method="GET", url="/api/ui", body=b""))


def test_ui_is_html():
    resp = get_ui()
    assert resp.status_code == 200
    assert resp.mimetype == "text/html"
    html = resp.get_body().decode("utf-8")
    assert html.lstrip().startswith("<!DOCTYPE html>")
    assert "/api/review-code" in html


def test_ui_is_self_contained():
    html = get_ui().get_body().decode("utf-8")
    # No external scripts, stylesheets or fonts: works offline, no build step.
    assert not re.search(r"<script[^>]+src=", html)
    assert not re.search(r"<link[^>]+stylesheet", html)
    assert "innerHTML" not in html  # results are rendered with textContent only


def test_response_has_strengths_for_the_ui(monkeypatch):
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient(json.dumps(VALID_REVIEW)))
    resp = function_app.review_code(make_request({"filename": "a.py", "code_content": "x = 1"}))
    assert json.loads(resp.get_body())["strengths"] == ["Short and readable"]
