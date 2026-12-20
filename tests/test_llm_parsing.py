"""JSON parsing of the model's reply, including the retry and fallback paths."""

import json

import pytest

import llm
from helpers import VALID_REVIEW, FakeClient


def test_valid_json_parses():
    review = llm.parse_review(json.dumps(VALID_REVIEW))
    assert review.score == 30
    assert len(review.issues) == 2


@pytest.mark.parametrize("fence", ["```json\n{}\n```", "```\n{}\n```", "  ```JSON\n{}```  "])
def test_fenced_json_parses(fence):
    text = fence.replace("{}", json.dumps(VALID_REVIEW))
    assert llm.parse_review(text).issues[0].title == "Command injection"


def test_valid_reply_needs_one_call(monkeypatch):
    client = FakeClient(json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: client)
    result = llm.review("buggy.py", "x = 1")
    assert result["parse_error"] is False
    assert result["review"].score == 30
    assert len(client.calls) == 1
    assert client.calls[0]["response_format"] == {"type": "json_object"}


def test_invalid_then_valid_retries_once_with_error(monkeypatch):
    client = FakeClient("Sure! Here is my review: it is bad.", json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: client)
    result = llm.review("buggy.py", "x = 1")
    assert result["parse_error"] is False
    assert len(client.calls) == 2
    retry_prompt = client.calls[1]["messages"][-1]["content"]
    assert "not valid JSON" in retry_prompt
    # usage from both calls is added up
    assert result["usage"] == {"prompt_tokens": 20, "completion_tokens": 10}


def test_invalid_twice_falls_back_to_raw_text(monkeypatch):
    wrong_shape = json.dumps({"summary": "x", "score": 500})
    client = FakeClient("not json", wrong_shape)
    monkeypatch.setattr(llm, "get_client", lambda: client)
    result = llm.review("buggy.py", "x = 1")
    assert result["parse_error"] is True
    assert result["review"] is None
    assert result["raw"] == wrong_shape
    assert len(client.calls) == 2


def test_prompt_has_line_numbers():
    user_msg = llm.build_messages("a.py", "a = 1\nb = 2")[1]["content"]
    assert "   2| b = 2" in user_msg
