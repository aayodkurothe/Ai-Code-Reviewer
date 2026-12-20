"""LLM layer. Talks to any OpenAI-compatible API (Gemini free tier by default).

Change provider by changing three settings only: LLM_API_KEY, LLM_BASE_URL, LLM_MODEL.

The model is asked for JSON matching schemas.Review. If the reply is not valid,
we ask once more with the error message; if it is still invalid the raw text is
kept and the caller gets parse_error=True.
"""

import json
import os
import re

from pydantic import ValidationError

from schemas import SEVERITIES, Issue, Review

SYSTEM_PROMPT = """You are an expert code reviewer with deep knowledge of software
engineering best practices, security, performance and maintainability.

Review the code for bugs, security vulnerabilities, performance, style,
maintainability and design. Mention what the code does well.

Reply with ONLY one JSON object, no markdown, no text before or after it,
exactly in this shape:
{
  "summary": "2-4 sentence overall assessment",
  "strengths": ["what the code does well", "..."],
  "issues": [
    {
      "severity": "High" | "Medium" | "Low",
      "category": "bug" | "security" | "performance" | "style" | "maintainability" | "design",
      "line": <line number as an integer, or null if it applies to the whole file>,
      "title": "short name of the problem",
      "explanation": "why it is a problem",
      "suggestion": "specific, actionable fix, with a short code example if useful",
      "source": "ruff" | "bandit" | "llm"
    }
  ],
  "score": <integer 0-100, overall code quality>
}
Order issues from most to least severe. Use an empty list if there are none.

You may be given findings from static analysis tools (ruff, bandit). Include each
of them in "issues" with its original "source": confirm it, explain it in plain
words, give a concrete fix, and adjust the severity if the tool got it wrong.
Then add anything the tools missed with "source": "llm"."""

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

# The Gemini free tier sometimes answers 503/429 or is slow. The openai client
# retries these itself (with backoff) before giving up.
TIMEOUT_SECONDS = 60
MAX_RETRIES = 3

_FENCE = re.compile(r"^\s*```[A-Za-z]*\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)


class LLMUnavailable(Exception):
    """The LLM could not be reached after all retries (timeout, 429, 5xx...)."""


def build_messages(filename: str, code: str, static_findings: list | None = None) -> list:
    numbered = "\n".join(f"{i:>4}| {line}" for i, line in enumerate(code.splitlines(), 1))
    content = (
        f"Review this file: {filename}\n"
        f"Line numbers are shown before the | character.\n\n{numbered}"
    )
    if static_findings:
        content += (
            "\n\nStatic analysis findings (include each one, keep its source):\n"
            + json.dumps(static_findings, indent=1)
        )
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]


def get_client():
    from openai import OpenAI  # imported here so tests can run without the package

    return OpenAI(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL),
        timeout=TIMEOUT_SECONDS,
        max_retries=MAX_RETRIES,
    )


def parse_review(text: str) -> Review:
    """Turn the model's reply into a Review. Strips ``` fences if present.

    Raises ValueError (bad JSON) or pydantic.ValidationError (wrong shape).
    """
    match = _FENCE.match(text)
    if match:
        text = match.group(1)
    return Review.model_validate(json.loads(text))


def _chat(client, messages: list):
    """One API call in JSON mode. Returns (text, usage_dict_or_None)."""
    import openai

    try:
        response = client.chat.completions.create(
            model=os.environ["LLM_MODEL"],
            messages=messages,
            response_format={"type": "json_object"},
        )
    except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as exc:
        # APIConnectionError also covers timeouts. Log the type only, never the key.
        raise LLMUnavailable(type(exc).__name__) from exc
    text = response.choices[0].message.content or ""
    usage = None
    if response.usage:
        usage = {
            "prompt_tokens": response.usage.prompt_tokens,
            "completion_tokens": response.usage.completion_tokens,
        }
    return text, usage


def _add_usage(total, usage):
    if not usage:
        return total
    if not total:
        return dict(usage)
    return {k: total.get(k, 0) + usage.get(k, 0) for k in usage}


def merge_static_findings(review: Review, static_findings: list) -> Review:
    """Make sure every tool finding is in the review, then sort High -> Low.

    The prompt asks the LLM to keep them, but if it drops one we add the tool's
    own version back. A finding counts as covered when an issue on the same line
    has the same source or the same category.
    """
    issues = list(review.issues)
    for finding in static_findings:
        covered = any(
            i.line == finding["line"]
            and (i.source == finding["source"] or i.category == finding["category"])
            for i in issues
        )
        if not covered:
            issues.append(Issue.model_validate(finding))
    issues.sort(key=lambda i: SEVERITIES.index(i.severity))  # stable: keeps LLM order
    return review.model_copy(update={"issues": issues})


def review(filename: str, code: str, static_findings: list | None = None) -> dict:
    """Review one file, using static analysis findings as extra context.

    Returns {"review": Review or None, "raw": str, "parse_error": bool, "usage": dict or None}.
    Raises LLMUnavailable if the provider is down, rate limited or too slow.
    """
    static_findings = static_findings or []
    client = get_client()
    messages = build_messages(filename, code, static_findings)
    text, usage = _chat(client, messages)
    try:
        parsed = merge_static_findings(parse_review(text), static_findings)
        return {"review": parsed, "raw": text, "parse_error": False, "usage": usage}
    except (ValueError, ValidationError) as exc:
        error = str(exc)[:1000]

    # One retry, telling the model exactly what was wrong.
    messages += [
        {"role": "assistant", "content": text},
        {
            "role": "user",
            "content": "Your reply was not valid JSON for the required shape. Error:\n"
            f"{error}\nReply again with ONLY the corrected JSON object.",
        },
    ]
    text, more_usage = _chat(client, messages)
    usage = _add_usage(usage, more_usage)
    try:
        parsed = merge_static_findings(parse_review(text), static_findings)
        return {"review": parsed, "raw": text, "parse_error": False, "usage": usage}
    except (ValueError, ValidationError):
        return {"review": None, "raw": text, "parse_error": True, "usage": usage}
