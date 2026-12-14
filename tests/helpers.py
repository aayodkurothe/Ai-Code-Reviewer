"""Test doubles shared by several test files."""

import json
from types import SimpleNamespace

import azure.functions as func


def chat_response(text: str, prompt_tokens: int = 10, completion_tokens: int = 5):
    """Something shaped like an openai ChatCompletion."""
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )


class FakeClient:
    """Stands in for openai.OpenAI. Each create() call returns (or raises) the next item."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, str):
            return chat_response(result)
        return result


def make_request(body: dict, params: dict | None = None) -> func.HttpRequest:
    return func.HttpRequest(
        method="POST",
        url="/api/review-code",
        body=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        params=params or {},
    )


VALID_REVIEW = {
    "summary": "Small script with serious security problems.",
    "strengths": ["Short and readable"],
    "issues": [
        {
            "severity": "High",
            "category": "security",
            "line": 10,
            "title": "Command injection",
            "explanation": "input() is passed to os.system.",
            "suggestion": "Use subprocess.run([...]) and validate input.",
        },
        {
            "severity": "Medium",
            "category": "bug",
            "line": 5,
            "title": "Division by zero",
            "explanation": "avg([]) raises ZeroDivisionError.",
            "suggestion": "Return 0 or raise ValueError for an empty list.",
        },
    ],
    "score": 30,
}
