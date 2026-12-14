"""LLM layer. Talks to any OpenAI-compatible API (Gemini free tier by default).

Change provider by changing three settings only: LLM_API_KEY, LLM_BASE_URL, LLM_MODEL.
"""

import os

SYSTEM_PROMPT = """You are an expert code reviewer with deep knowledge of software
engineering best practices, security, performance and maintainability.

Review the code systematically and cover:
1. Code quality and style
2. Bugs and logical errors
3. Security vulnerabilities
4. Performance
5. Maintainability and readability
6. Architecture and design

For every issue give a severity (High, Medium or Low), the line number if you can,
and a specific, actionable fix with a short code example where useful.
Also mention what the code does well."""

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

# The Gemini free tier sometimes answers 503/429 or is slow. The openai client
# retries these itself (with backoff) before giving up.
TIMEOUT_SECONDS = 60
MAX_RETRIES = 3


class LLMUnavailable(Exception):
    """The LLM could not be reached after all retries (timeout, 429, 5xx...)."""


def build_messages(filename: str, code: str) -> list:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Please review this file: {filename}\n\n```\n{code}\n```"},
    ]


def get_client():
    from openai import OpenAI  # imported here so tests can run without the package

    return OpenAI(
        api_key=os.environ["LLM_API_KEY"],
        base_url=os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL),
        timeout=TIMEOUT_SECONDS,
        max_retries=MAX_RETRIES,
    )


def review(filename: str, code: str):
    """Return (review_text, usage_dict_or_None).

    Raises LLMUnavailable if the provider is down, rate limited or too slow.
    """
    import openai

    try:
        response = get_client().chat.completions.create(
            model=os.environ["LLM_MODEL"],
            messages=build_messages(filename, code),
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
