"""
AI Code Review Assistant - Azure Functions (Python v2 model), free-tier version.

POST /api/review-code[?force=true]   {"filename": "x.py", "code_content": "..."}
GET  /api/get-report?report_filename=...
GET  /api/ui                               simple web page (ui.html)
"""

import datetime
import json
import logging
import os
import re
import uuid
from pathlib import Path

import azure.functions as func

import analyzers
import cache
import llm
import storage
from schemas import SEVERITIES
from utils import safe_name

# ANONYMOUS locally. When you deploy to Azure, change to func.AuthLevel.FUNCTION
# so callers need a key.
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

MAX_CODE_CHARS = 50_000
REPORT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]+\.json$")
UI_PAGE = Path(__file__).parent / "ui.html"


def json_response(body: dict, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(body, indent=2), status_code=status, mimetype="application/json"
    )


def summarize(report: dict, report_filename: str, cached: bool) -> dict:
    """Build the API response from a saved report (fresh or from the cache)."""
    response = {
        "status": "success",
        "filename": report["filename"],
        "report_filename": report_filename,
        "cached": cached,
        "parse_error": report["parse_error"],
        "static_analysis": report.get("static_analysis"),
    }
    review = report.get("review")
    if review:
        counts = {s: 0 for s in SEVERITIES}
        for issue in review["issues"]:
            counts[issue["severity"]] += 1
        response.update(
            summary=review["summary"],
            strengths=review.get("strengths", []),
            score=review["score"],
            severity_counts=counts,
            issues=review["issues"],
        )
    else:
        raw = report.get("raw_review", "")
        response.update(
            summary=raw[:500] + ("..." if len(raw) > 500 else ""),
            strengths=[],
            score=None,
            severity_counts=None,
            # The LLM reply was unusable, but the tool findings are still real.
            issues=report.get("static_findings", []),
        )
    return response


@app.route(route="review-code", methods=["POST"])
def review_code(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
    except ValueError:
        return json_response({"error": "Request body must be JSON"}, 400)

    filename = body.get("filename")
    code_content = body.get("code_content")
    if not filename or not code_content:
        return json_response({"error": "Missing filename or code_content"}, 400)
    if len(code_content) > MAX_CODE_CHARS:
        return json_response(
            {"error": f"code_content is longer than {MAX_CODE_CHARS} characters"}, 413
        )

    name = safe_name(filename)
    model = os.environ.get("LLM_MODEL", "")
    key = cache.cache_key(code_content, model, name)

    # ?force=true skips the cache and always asks the LLM again.
    force = req.params.get("force", "").lower() in ("1", "true", "yes")
    if not force:
        hit = cache.lookup(key)
        if hit:
            report_filename, report = hit
            return json_response(summarize(report, report_filename, cached=True))

    now = datetime.datetime.now(datetime.timezone.utc)
    review_id = f"{now.strftime('%Y%m%d_%H%M%S')}-{uuid.uuid4().hex[:8]}"

    try:
        storage.save(storage.CODE_CONTAINER, f"{review_id}/{name}", code_content)

        static_findings, static_status = analyzers.analyze(name, code_content)
        result = llm.review(name, code_content, static_findings)
        review = result["review"]

        report = {
            "review_id": review_id,
            "filename": name,
            "review_timestamp": now.isoformat(),
            "model": model,
            "code_sha256": key,
            "parse_error": result["parse_error"],
            "review": review.model_dump() if review else None,
            "static_analysis": static_status,
            "static_findings": static_findings,
            "metadata": {
                "code_length": len(code_content),
                "file_type": name.rsplit(".", 1)[-1] if "." in name else "unknown",
            },
            "usage": result["usage"],
        }
        if result["parse_error"]:
            # Keep what the model said so nothing is lost; the client gets a flag.
            report["raw_review"] = result["raw"]
        report_filename = f"{review_id}-{name}.json"
        storage.save(storage.REPORT_CONTAINER, report_filename, json.dumps(report, indent=2))
    except llm.LLMUnavailable as exc:
        logging.warning("LLM unavailable after retries: %s", exc)
        return json_response({"error": "LLM temporarily unavailable, try again"}, 503)
    except Exception:
        logging.exception("Code review failed")
        return json_response({"error": "Review failed. Check the function logs."}, 500)

    # Only cache good reviews: after a parse error the next request should retry.
    if not result["parse_error"]:
        try:
            cache.store(key, report_filename)
        except Exception:
            logging.warning("Could not write cache entry", exc_info=True)

    return json_response(summarize(report, report_filename, cached=False))


@app.route(route="get-report", methods=["GET"])
def get_report(req: func.HttpRequest) -> func.HttpResponse:
    report_filename = req.params.get("report_filename", "")
    if not REPORT_NAME_PATTERN.match(report_filename):
        return json_response({"error": "Missing or invalid report_filename"}, 400)
    try:
        data = storage.load(storage.REPORT_CONTAINER, report_filename)
    except storage.NotFound:
        return json_response({"error": "Report not found"}, 404)
    except Exception:
        logging.exception("Report retrieval failed")
        return json_response({"error": "Could not read report. Check the function logs."}, 500)
    return json_response(json.loads(data))


@app.route(route="ui", methods=["GET"])
def ui(req: func.HttpRequest) -> func.HttpResponse:
    """Serve the single-page web UI. It calls /api/review-code from the browser."""
    return func.HttpResponse(
        UI_PAGE.read_text(encoding="utf-8"),
        mimetype="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-cache"},
    )
