"""
AI Code Review Assistant - Azure Functions (Python v2 model), free-tier version.

POST /api/review-code[?force=true]   {"filename": "x.py", "code_content": "..."}
GET  /api/get-report?report_filename=...
GET  /api/ui                               simple web page (ui.html)
Blob trigger: a file uploaded to the incoming-code container is reviewed and
its report is written to review-reports (event-driven, no HTTP call needed).
"""

import json
import logging
import os
import re
from pathlib import Path

import azure.functions as func

import llm
import pipeline
import storage
from schemas import SEVERITIES
from utils import safe_name


def http_auth_level() -> func.AuthLevel:
    """Auth level for the API endpoints, from the AUTH_LEVEL setting.

    Default "function": on Azure, callers must send a function key (header
    x-functions-key or ?code=). The local host (func start) never checks keys,
    so local use needs no key either way. AUTH_LEVEL=anonymous opens the API to
    anyone with the URL (and spends your LLM quota), so use it only on purpose.
    """
    value = os.environ.get("AUTH_LEVEL", "function").strip().lower()
    if value == "anonymous":
        return func.AuthLevel.ANONYMOUS
    if value not in ("", "function"):
        logging.warning("Unknown AUTH_LEVEL %r, using 'function'", value)
    return func.AuthLevel.FUNCTION


app = func.FunctionApp(http_auth_level=http_auth_level())

# The Azure SDK logs every HTTP response at INFO (including expected 404s from
# cache misses); keep the function logs readable.
logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(logging.WARNING)

MAX_CODE_CHARS = pipeline.MAX_CODE_CHARS
REPORT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]+\.json$")
UI_PAGE = Path(__file__).parent / "ui.html"
INCOMING_CONTAINER = "incoming-code"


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


# Always anonymous: the page itself holds no data. To review code, the user
# pastes a function key into the page, which sends it as x-functions-key.
@app.route(route="ui", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def ui(req: func.HttpRequest) -> func.HttpResponse:
    """Serve the single-page web UI. It calls /api/review-code from the browser."""
    return func.HttpResponse(
        UI_PAGE.read_text(encoding="utf-8"),
        mimetype="text/html",
        charset="utf-8",
        headers={"Cache-Control": "no-cache"},
    )


def review_uploaded_blob(blob: func.InputStream) -> None:
    """Event-driven review: upload a file to incoming-code, get a report in review-reports.

    Files that are not UTF-8 text, empty or too large are skipped with a log line.
    LLMUnavailable is NOT caught: the Functions runtime then retries the blob
    (5 attempts by default) before moving it to the poison queue.
    """
    blob_path = blob.name or ""  # e.g. "incoming-code/project/app.py"
    name = safe_name(blob_path)
    try:
        code = blob.read().decode("utf-8-sig")  # -sig drops a Windows BOM if present
    except UnicodeDecodeError:
        logging.warning("Skipping %s: not UTF-8 text", blob_path)
        return
    if not code.strip():
        logging.warning("Skipping %s: empty file", blob_path)
        return
    if len(code) > MAX_CODE_CHARS:
        logging.warning("Skipping %s: longer than %d characters", blob_path, MAX_CODE_CHARS)
        return

    report_filename, _, cached = pipeline.run_review(
        name, code, extra={"trigger": "blob", "source_blob": blob_path}
    )
    logging.info(
        "Reviewed %s -> %s/%s%s",
        blob_path,
        storage.REPORT_CONTAINER,
        report_filename,
        " (cached: identical code was reviewed before)" if cached else "",
    )


def blob_trigger_enabled() -> bool:
    """The blob trigger needs a storage account (Azurite locally, or Azure).

    With AzureWebJobsStorage empty the Functions host refuses to start if any
    non-HTTP trigger exists, so in that case we register only the HTTP endpoints.
    Identity-based settings (AzureWebJobsStorage__accountName etc.) also count.
    Case-insensitive because Windows upper-cases environment variable names.
    """
    return any(
        value
        for key, value in os.environ.items()
        if key.lower().startswith("azurewebjobsstorage")
    )


if blob_trigger_enabled():
    app.blob_trigger(
        arg_name="blob",
        path=INCOMING_CONTAINER + "/{name}",
        connection="AzureWebJobsStorage",
    )(review_uploaded_blob)
