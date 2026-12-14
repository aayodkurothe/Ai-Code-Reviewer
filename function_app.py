"""
AI Code Review Assistant - Azure Functions (Python v2 model), free-tier version.

POST /api/review-code   {"filename": "x.py", "code_content": "..."}
GET  /api/get-report?report_filename=...
"""

import datetime
import json
import logging
import os
import re
import uuid

import azure.functions as func

import llm
import storage

# ANONYMOUS locally. When you deploy to Azure, change to func.AuthLevel.FUNCTION
# so callers need a key.
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

MAX_CODE_CHARS = 50_000
REPORT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]+\.json$")


def safe_name(filename: str) -> str:
    """Keep only a safe base name so nobody can write to odd paths."""
    name = os.path.basename(filename.replace("\\", "/"))
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:100] or "file"


def json_response(body: dict, status: int = 200) -> func.HttpResponse:
    return func.HttpResponse(
        json.dumps(body, indent=2), status_code=status, mimetype="application/json"
    )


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
    now = datetime.datetime.now(datetime.timezone.utc)
    review_id = f"{now.strftime('%Y%m%d_%H%M%S')}-{uuid.uuid4().hex[:8]}"

    try:
        storage.save(storage.CODE_CONTAINER, f"{review_id}/{name}", code_content)

        review_text, usage = llm.review(name, code_content)

        report = {
            "review_id": review_id,
            "filename": name,
            "review_timestamp": now.isoformat(),
            "model": os.environ.get("LLM_MODEL"),
            "review_content": review_text,
            "metadata": {
                "code_length": len(code_content),
                "file_type": name.rsplit(".", 1)[-1] if "." in name else "unknown",
            },
            "usage": usage,
        }
        report_filename = f"{review_id}-{name}.json"
        storage.save(storage.REPORT_CONTAINER, report_filename, json.dumps(report, indent=2))
    except Exception:
        logging.exception("Code review failed")
        return json_response({"error": "Review failed. Check the function logs."}, 500)

    summary = review_text[:500] + ("..." if len(review_text) > 500 else "")
    return json_response(
        {
            "status": "success",
            "filename": name,
            "report_filename": report_filename,
            "review_summary": summary,
        }
    )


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
