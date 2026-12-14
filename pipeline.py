"""The review pipeline, shared by the HTTP endpoint and the blob trigger.

cache check -> save code -> ruff/bandit -> LLM -> save report -> update cache.
No Azure Functions types here, so it is easy to test and to call from any trigger.
"""

import datetime
import json
import logging
import os
import uuid

import analyzers
import cache
import llm
import storage

MAX_CODE_CHARS = 50_000


def run_review(name: str, code: str, force: bool = False, extra: dict | None = None):
    """Review one file and return (report_filename, report, cached).

    `name` must already be sanitised (utils.safe_name). `force` skips the cache.
    `extra` adds fields to a new report (e.g. which trigger started it).
    Raises llm.LLMUnavailable if the LLM cannot be reached after retries.
    """
    model = os.environ.get("LLM_MODEL", "")
    key = cache.cache_key(code, model, name)

    if not force:
        hit = cache.lookup(key)
        if hit:
            report_filename, report = hit
            return report_filename, report, True

    now = datetime.datetime.now(datetime.timezone.utc)
    review_id = f"{now.strftime('%Y%m%d_%H%M%S')}-{uuid.uuid4().hex[:8]}"
    storage.save(storage.CODE_CONTAINER, f"{review_id}/{name}", code)

    static_findings, static_status = analyzers.analyze(name, code)
    result = llm.review(name, code, static_findings)
    review = result["review"]

    report = {
        "review_id": review_id,
        "filename": name,
        "review_timestamp": now.isoformat(),
        "model": model,
        "code_sha256": key,
        "trigger": "http",
        **(extra or {}),
        "parse_error": result["parse_error"],
        "review": review.model_dump() if review else None,
        "static_analysis": static_status,
        "static_findings": static_findings,
        "metadata": {
            "code_length": len(code),
            "file_type": name.rsplit(".", 1)[-1] if "." in name else "unknown",
        },
        "usage": result["usage"],
    }
    if result["parse_error"]:
        # Keep what the model said so nothing is lost; the client gets a flag.
        report["raw_review"] = result["raw"]
    report_filename = f"{review_id}-{name}.json"
    storage.save(storage.REPORT_CONTAINER, report_filename, json.dumps(report, indent=2))

    # Only cache good reviews: after a parse error the next request should retry.
    if not result["parse_error"]:
        try:
            cache.store(key, report_filename)
        except Exception:
            logging.warning("Could not write cache entry", exc_info=True)

    return report_filename, report, False
