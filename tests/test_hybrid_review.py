"""Static findings are given to the LLM and always end up in the final review."""

import json
from pathlib import Path

import analyzers
import function_app
import llm
from helpers import VALID_REVIEW, FakeClient, make_request
from schemas import Review

DATA = Path(__file__).parent / "data"
BANDIT_OUT = (DATA / "bandit_sample.json").read_text()
BANDIT_FINDINGS = analyzers.normalise_bandit(json.loads(BANDIT_OUT))
BUGGY = (Path(__file__).parent.parent / "samples" / "buggy.py").read_text()


def use_bandit_sample(monkeypatch):
    outputs = {"ruff": "[]", "bandit": BANDIT_OUT}
    monkeypatch.setattr(analyzers, "_run", lambda module, args, path: outputs[module])


def test_prompt_contains_static_findings():
    content = llm.build_messages("buggy.py", BUGGY, BANDIT_FINDINGS)[1]["content"]
    assert "B605" in content and "B105" in content
    assert "keep its source" in content


def test_prompt_without_findings_has_no_section():
    assert "Static analysis" not in llm.build_messages("a.py", "x = 1", [])[1]["content"]


def test_dropped_finding_is_added_back_and_sorted():
    review = Review.model_validate({"summary": "s", "score": 50, "issues": [
        {**VALID_REVIEW["issues"][1]},  # Medium bug on line 5, from the LLM
    ]})
    merged = llm.merge_static_findings(review, BANDIT_FINDINGS)
    assert [(i.severity, i.line, i.source) for i in merged.issues] == [
        ("High", 10, "bandit"),
        ("Medium", 5, "llm"),
        ("Low", 8, "bandit"),
    ]


def test_finding_kept_by_llm_is_not_duplicated():
    kept = {**VALID_REVIEW["issues"][0], "line": 10, "source": "bandit"}
    review = Review.model_validate({"summary": "s", "score": 50, "issues": [kept]})
    merged = llm.merge_static_findings(review, BANDIT_FINDINGS)
    assert [i.line for i in merged.issues].count(10) == 1


def test_endpoint_report_includes_bandit_findings(monkeypatch):
    use_bandit_sample(monkeypatch)
    client = FakeClient(json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: client)

    resp = function_app.review_code(make_request({"filename": "buggy.py", "code_content": BUGGY}))
    data = json.loads(resp.get_body())

    assert data["static_analysis"] == {"ruff": "ok", "bandit": "ok"}
    assert "B105" in client.calls[0]["messages"][1]["content"]
    # The LLM covered line 10 (security) itself; bandit's line 8 finding is added back.
    sources = {(i["line"], i["source"]) for i in data["issues"]}
    assert (8, "bandit") in sources
    assert (10, "llm") in sources


def test_parse_error_still_returns_tool_findings(monkeypatch):
    use_bandit_sample(monkeypatch)
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient("nope", "still nope"))
    resp = function_app.review_code(make_request({"filename": "buggy.py", "code_content": BUGGY}))
    data = json.loads(resp.get_body())
    assert data["parse_error"] is True
    assert {i["source"] for i in data["issues"]} == {"bandit"}


def test_non_python_file_skips_tools(monkeypatch):
    monkeypatch.setattr(llm, "get_client", lambda: FakeClient(json.dumps(VALID_REVIEW)))
    resp = function_app.review_code(make_request({"filename": "a.js", "code_content": "x()"}))
    data = json.loads(resp.get_body())
    assert data["static_analysis"]["bandit"] == "skipped: not a Python file"
