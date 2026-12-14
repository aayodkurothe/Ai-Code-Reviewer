"""
AI Code Review Assistant - Azure Functions (Python v2 model), free-tier version.

POST /api/review-code[?force=true]   {"filename": "x.py", "code_content": "..."}
GET  /api/get-report?report_filename=...
GET  /api/ui                               simple web page (ui.html)
"""

import json
import logging
import re
from pathlib import Path

import azure.functions as func

import llm
import pipeline
import storage
from schemas import SEVERITIES
from utils import safe_name

# ANONYMOUS locally. When you deploy to Azure, change to func.AuthLevel.FUNCTION
# so callers need a key.
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

MAX_CODE_CHARS = pipeline.MAX_CODE_CHARS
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
    # ?force=true skips the cache and always asks the LLM again.
    force = req.params.get("force", "").lower() in ("1", "true", "yes")

    try:
        report_filename, report, cached = pipeline.run_review(name, code_content, force)
    except llm.LLMUnavailable as exc:
        logging.warning("LLM unavailable after retries: %s", exc)
        return json_response({"error": "LLM temporarily unavailable, try again"}, 503)
    except Exception:
        logging.exception("Code review failed")
        return json_response({"error": "Review failed. Check the function logs."}, 500)

    return json_response(summarize(report, report_filename, cached))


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
