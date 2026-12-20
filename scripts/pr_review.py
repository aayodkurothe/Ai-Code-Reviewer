"""Review the code files changed in a pull request and post one PR comment.

Run by .github/workflows/pr-review.yml. Standard library only (no pip install).
Each changed .py/.js/.ts/.java/.go file is sent to the deployed reviewer
(POST {REVIEWER_URL}/api/review-code with the function key). The results go into a
single comment, which is updated (not duplicated) when the PR gets new commits.

Environment:
  REVIEWER_URL       https://<function-app>.azurewebsites.net   (repo secret)
  REVIEWER_KEY       function key of the app                     (repo secret)
  GITHUB_TOKEN       token allowed to comment on the PR
  GITHUB_REPOSITORY  owner/repo (set by GitHub Actions)
  PR_NUMBER          pull request number
  HEAD_SHA           optional: PR head commit, used for links to the reviewed lines

Exit code: 1 if any reviewed file has a High issue (fails the check), otherwise 0.
If the secrets are not set (e.g. before deployment, or a PR from a fork) it skips
with a notice and exits 0.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CODE_EXTENSIONS = (".py", ".js", ".ts", ".java", ".go")
MAX_FILES = 15  # the Gemini free tier is rate-limited; keep one run small
MAX_CODE_CHARS = 50_000  # same limit as the function (pipeline.MAX_CODE_CHARS)
REVIEW_TIMEOUT = 240  # seconds; Azure cuts HTTP requests at 230 s
RETRY_STATUSES = (429, 502, 503, 504)  # cold start / LLM busy: worth another try
RETRY_DELAYS = (15, 45)  # seconds before the 2nd and 3rd attempt
MARKER = "<!-- ai-code-reviewer -->"  # finds our earlier comment to update it
COMMENT_LIMIT = 60_000  # GitHub's limit is 65,536 characters
SEVERITY_ORDER = {"High": 0, "Medium": 1, "Low": 2}
SEVERITY_BADGE = {"High": "🔴 High", "Medium": "🟠 Medium", "Low": "🟢 Low"}


# ---------- GitHub API ----------

def github(method: str, path: str, token: str, body: dict | None = None):
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    request = urllib.request.Request(
        api + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ai-code-reviewer-action",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 (URL from the runner's GITHUB_API_URL)
        return json.loads(response.read() or b"null")


def github_pages(path: str, token: str):
    """All items of a paginated list endpoint (100 per page)."""
    page = 1
    while True:
        sep = "&" if "?" in path else "?"
        items = github("GET", f"{path}{sep}per_page=100&page={page}", token)
        yield from items
        if len(items) < 100:
            return
        page += 1


def changed_code_files(repo: str, pr: str, token: str) -> list[str]:
    """Paths of added/modified code files in the PR (deleted files are skipped)."""
    return [
        f["filename"]
        for f in github_pages(f"/repos/{repo}/pulls/{pr}/files", token)
        if f["status"] != "removed" and f["filename"].lower().endswith(CODE_EXTENSIONS)
    ]


def upsert_comment(repo: str, pr: str, token: str, body: str) -> None:
    """Edit our earlier comment on the PR if there is one, otherwise create it."""
    for comment in github_pages(f"/repos/{repo}/issues/{pr}/comments", token):
        if MARKER in (comment.get("body") or ""):
            github("PATCH", f"/repos/{repo}/issues/comments/{comment['id']}", token, {"body": body})
            return
    github("POST", f"/repos/{repo}/issues/{pr}/comments", token, {"body": body})


# ---------- Reviewer ----------

def review_file(base_url: str, key: str, path: str, code: str, sleep=time.sleep) -> dict:
    """POST one file to the reviewer. Retries on 429/5xx and network errors.

    Returns the reviewer's JSON response, or raises RuntimeError with a short reason.
    """
    if not base_url.lower().startswith(("https://", "http://")):
        raise RuntimeError("REVIEWER_URL must start with https:// (or http://)")
    request = urllib.request.Request(
        base_url.rstrip("/") + "/api/review-code",
        method="POST",
        data=json.dumps({"filename": path, "code_content": code}).encode(),
        headers={"Content-Type": "application/json", "x-functions-key": key},
    )
    reason = ""
    for attempt in range(len(RETRY_DELAYS) + 1):
        if attempt:
            sleep(RETRY_DELAYS[attempt - 1])
        try:
            with urllib.request.urlopen(request, timeout=REVIEW_TIMEOUT) as response:  # nosec B310 (scheme checked above)
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            reason = f"HTTP {exc.code}"
            if exc.code in (401, 403):
                raise RuntimeError(f"{reason}: check the REVIEWER_KEY secret") from None
            if exc.code not in RETRY_STATUSES:
                raise RuntimeError(reason) from None
        except (urllib.error.URLError, TimeoutError) as exc:
            reason = f"network error ({getattr(exc, 'reason', exc)})"
    raise RuntimeError(f"{reason} after {len(RETRY_DELAYS) + 1} attempts")


# ---------- Comment ----------

def cell(text, limit: int = 300) -> str:
    """Make text safe for one markdown table cell."""
    text = " ".join(str(text if text is not None else "").split())  # no newlines
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text.replace("|", "\\|")


def build_comment(
    results: list[dict], skipped: list[tuple[str, str]], repo: str = "", sha: str = ""
) -> tuple[str, bool]:
    """Markdown for the PR comment, and whether any High issue was found.

    results: [{"path": ..., "response": {...}}] or [{"path": ..., "error": "..."}]
    skipped: [(path, reason)] for files that were not sent to the reviewer.
    """
    totals = {"High": 0, "Medium": 0, "Low": 0}
    rows, issues, failed = [], [], []
    for result in results:
        path = result["path"]
        if "error" in result:
            failed.append((path, result["error"]))
            continue
        response = result["response"]
        counts = response.get("severity_counts") or {}
        for issue in response.get("issues") or []:
            severity = issue.get("severity", "Low")
            if not counts:  # parse_error: only tool findings, no counts from the API
                totals[severity] = totals.get(severity, 0) + 1
            issues.append((path, issue))
        for severity, n in counts.items():
            totals[severity] = totals.get(severity, 0) + n
        score = response.get("score")
        rows.append(
            f"| `{cell(path)}` | {score if score is not None else 'n/a'} | "
            f"{counts.get('High', '-')} | {counts.get('Medium', '-')} | {counts.get('Low', '-')} |"
        )

    has_high = totals.get("High", 0) > 0
    lines = [MARKER, "## 🤖 AI code review", ""]
    if not results and not skipped:
        lines.append("No changed code files (.py, .js, .ts, .java, .go) in this pull request.")
        return "\n".join(lines), False

    reviewed = len(results) - len(failed)
    lines.append(
        f"Reviewed **{reviewed}** file(s): **{totals.get('High', 0)} High**, "
        f"{totals.get('Medium', 0)} Medium, {totals.get('Low', 0)} Low."
    )
    lines.append("")
    lines.append(
        "❌ **This check fails because of High issues.**" if has_high
        else "✅ No High issues."
    )

    if rows:
        lines += ["", "| File | Score | High | Medium | Low |", "|---|---|---|---|---|", *rows]

    if issues:
        issues.sort(key=lambda pi: (SEVERITY_ORDER.get(pi[1].get("severity"), 9), pi[0],
                                    pi[1].get("line") or 0))
        lines += [
            "", "### Issues", "",
            "| Severity | File | Line | Category | Source | Issue | Suggestion |",
            "|---|---|---|---|---|---|---|",
        ]
        for path, issue in issues:
            line = issue.get("line")
            where = str(line) if line else "-"
            if line and repo and sha:
                where = f"[{line}](https://github.com/{repo}/blob/{sha}/{path}#L{line})"
            lines.append(
                f"| {SEVERITY_BADGE.get(issue.get('severity'), cell(issue.get('severity')))} "
                f"| `{cell(path)}` | {where} | {cell(issue.get('category'))} "
                f"| {cell(issue.get('source', 'llm'))} | **{cell(issue.get('title'), 120)}** "
                f"{cell(issue.get('explanation'))} | {cell(issue.get('suggestion'))} |"
            )

    if failed or skipped:
        lines += ["", "### Not reviewed", ""]
        lines += [f"- `{cell(p)}`: review failed ({cell(reason)})" for p, reason in failed]
        lines += [f"- `{cell(p)}`: {cell(reason)}" for p, reason in skipped]

    lines += [
        "",
        "<sub>Static analysis (ruff, bandit) + Gemini. LLM findings can be wrong: treat "
        "them as suggestions. Updated on every push.</sub>",
    ]
    body = "\n".join(lines)
    if len(body) > COMMENT_LIMIT:
        body = body[:COMMENT_LIMIT] + "\n\n…(truncated: too many issues for one comment)"
    return body, has_high


# ---------- Main ----------

def read_code(path: str) -> tuple[str | None, str]:
    """(code, "") or (None, reason to skip)."""
    file = Path(path)
    if not file.is_file():
        return None, "not found in the checkout"
    try:
        code = file.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return None, "not UTF-8 text"
    if not code.strip():
        return None, "empty file"
    if len(code) > MAX_CODE_CHARS:
        return None, f"longer than {MAX_CODE_CHARS:,} characters"
    return code, ""


def main() -> int:
    url = os.environ.get("REVIEWER_URL", "").strip()
    key = os.environ.get("REVIEWER_KEY", "").strip()
    if not url or not key:
        print("::notice::REVIEWER_URL / REVIEWER_KEY secrets are not set "
              "(not deployed yet, or a PR from a fork). Skipping the AI review.")
        return 0

    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    pr = os.environ["PR_NUMBER"]
    sha = os.environ.get("HEAD_SHA", "")

    paths = changed_code_files(repo, pr, token)
    print(f"{len(paths)} changed code file(s)")
    if not paths:
        return 0  # docs-only PR: no comment needed
    results, skipped = [], []
    for index, path in enumerate(paths):
        if index >= MAX_FILES:
            skipped.append((path, f"over the limit of {MAX_FILES} files per run"))
            continue
        code, reason = read_code(path)
        if code is None:
            skipped.append((path, reason))
            continue
        print(f"Reviewing {path} ...", flush=True)
        try:
            results.append({"path": path, "response": review_file(url, key, path, code)})
        except RuntimeError as exc:
            print(f"::warning::Review of {path} failed: {exc}")
            results.append({"path": path, "error": str(exc)})

    body, has_high = build_comment(results, skipped, repo, sha)
    upsert_comment(repo, pr, token, body)
    print("Posted the review comment.")
    if has_high:
        print("::error::High severity issues found. See the PR comment.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
