"""scripts/pr_review.py (the GitHub Action bot). Offline: all HTTP is mocked."""

import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import pr_review  # noqa: E402


def response(issues, score=60):
    counts = {"High": 0, "Medium": 0, "Low": 0}
    for issue in issues:
        counts[issue["severity"]] += 1
    return {"score": score, "severity_counts": counts, "issues": issues}


HIGH = {"severity": "High", "category": "security", "line": 10, "source": "bandit",
        "title": "os.system with user input", "explanation": "Shell injection.",
        "suggestion": "Use subprocess.run([...])."}
LOW = {"severity": "Low", "category": "style", "line": None, "source": "llm",
       "title": "Naming", "explanation": "a | b is unclear", "suggestion": "Rename."}


# ---------- build_comment ----------

def test_comment_with_high_issue_fails_the_check():
    body, has_high = pr_review.build_comment(
        [{"path": "app/main.py", "response": response([LOW, HIGH], score=35)}],
        [], repo="me/repo", sha="abc123",
    )
    assert has_high
    assert body.startswith(pr_review.MARKER)
    assert "**1 High**, 0 Medium, 1 Low" in body
    assert "❌" in body
    assert "| `app/main.py` | 35 | 1 | 0 | 1 |" in body
    # High comes first, and its line links to the PR head.
    assert body.index("os.system") < body.index("Naming")
    assert "[10](https://github.com/me/repo/blob/abc123/app/main.py#L10)" in body


def test_comment_without_high_issue_passes():
    body, has_high = pr_review.build_comment([{"path": "a.py", "response": response([LOW])}], [])
    assert not has_high
    assert "✅ No High issues." in body


def test_table_cells_are_escaped():
    body, _ = pr_review.build_comment([{"path": "a.py", "response": response([LOW])}], [])
    assert "a \\| b is unclear" in body
    issue_rows = [line for line in body.splitlines() if line.startswith("| 🟢")]
    assert len(issue_rows) == 1 and issue_rows[0].count(" | ") == 6  # 7 columns


def test_failed_and_skipped_files_are_listed():
    body, has_high = pr_review.build_comment(
        [{"path": "x.go", "error": "HTTP 503 after 3 attempts"}],
        [("big.ts", "longer than 50,000 characters")],
    )
    assert not has_high
    assert "- `x.go`: review failed (HTTP 503 after 3 attempts)" in body
    assert "- `big.ts`: longer than 50,000 characters" in body


def test_parse_error_response_still_counts_tool_findings():
    # On parse_error the API has no severity_counts, only the ruff/bandit issues.
    resp = {"score": None, "severity_counts": None, "issues": [HIGH]}
    body, has_high = pr_review.build_comment([{"path": "a.py", "response": resp}], [])
    assert has_high
    assert "| `a.py` | n/a | - | - | - |" in body


# ---------- review_file ----------

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code):
    return urllib.error.HTTPError("http://x", code, "err", {}, None)


def fake_urlopen(*outcomes):
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(json.dumps(outcome).encode())

    return urlopen, calls


def test_review_file_sends_key_and_retries_503(monkeypatch):
    urlopen, calls = fake_urlopen(http_error(503), {"issues": []})
    monkeypatch.setattr(pr_review.urllib.request, "urlopen", urlopen)
    slept = []
    result = pr_review.review_file("https://app.example/", "k3y", "a.py", "x = 1", slept.append)
    assert result == {"issues": []}
    assert slept == [pr_review.RETRY_DELAYS[0]]
    assert calls[0].full_url == "https://app.example/api/review-code"
    assert calls[0].get_header("X-functions-key") == "k3y"
    assert json.loads(calls[0].data) == {"filename": "a.py", "code_content": "x = 1"}


def test_review_file_gives_up_after_three_attempts(monkeypatch):
    urlopen, calls = fake_urlopen(http_error(503), TimeoutError(), http_error(503))
    monkeypatch.setattr(pr_review.urllib.request, "urlopen", urlopen)
    with pytest.raises(RuntimeError, match="HTTP 503 after 3 attempts"):
        pr_review.review_file("https://app", "k", "a.py", "x", lambda s: None)
    assert len(calls) == 3


def test_review_file_does_not_retry_a_bad_key(monkeypatch):
    urlopen, calls = fake_urlopen(http_error(401))
    monkeypatch.setattr(pr_review.urllib.request, "urlopen", urlopen)
    with pytest.raises(RuntimeError, match="REVIEWER_KEY"):
        pr_review.review_file("https://app", "bad", "a.py", "x", lambda s: None)
    assert len(calls) == 1


# ---------- GitHub side ----------

def test_changed_code_files_filters_and_paginates(monkeypatch):
    page1 = [{"filename": f"f{i}.md", "status": "added"} for i in range(98)] + [
        {"filename": "src/App.TS", "status": "modified"},
        {"filename": "old.py", "status": "removed"},
    ]
    page2 = [{"filename": "main.go", "status": "renamed"}]
    pages = {1: page1, 2: page2}
    seen = []

    def github(method, path, token, body=None):
        seen.append(path)
        return pages[int(path.rsplit("page=", 1)[1])]

    monkeypatch.setattr(pr_review, "github", github)
    assert pr_review.changed_code_files("me/repo", "7", "t") == ["src/App.TS", "main.go"]
    assert seen[0] == "/repos/me/repo/pulls/7/files?per_page=100&page=1"


def test_upsert_comment_edits_the_existing_one(monkeypatch):
    calls = []

    def github(method, path, token, body=None):
        calls.append((method, path))
        if method == "GET":
            return [{"id": 1, "body": "LGTM"}, {"id": 42, "body": pr_review.MARKER + " old"}]
        return {}

    monkeypatch.setattr(pr_review, "github", github)
    pr_review.upsert_comment("me/repo", "7", "t", "new body")
    assert calls[-1] == ("PATCH", "/repos/me/repo/issues/comments/42")


def test_upsert_comment_creates_one_when_missing(monkeypatch):
    calls = []
    monkeypatch.setattr(
        pr_review, "github",
        lambda method, path, token, body=None: calls.append((method, path)) or [],
    )
    pr_review.upsert_comment("me/repo", "7", "t", "body")
    assert calls[-1] == ("POST", "/repos/me/repo/issues/7/comments")


# ---------- main ----------

def test_main_skips_without_secrets(monkeypatch, capsys):
    monkeypatch.delenv("REVIEWER_URL", raising=False)
    monkeypatch.delenv("REVIEWER_KEY", raising=False)
    assert pr_review.main() == 0
    assert "Skipping" in capsys.readouterr().out


def test_main_end_to_end(monkeypatch, tmp_path):
    (tmp_path / "bad.py").write_text("import os\nos.system(input())\n", encoding="utf-8")
    (tmp_path / "blank.js").write_text("   \n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name, value in {"REVIEWER_URL": "https://app", "REVIEWER_KEY": "k",
                        "GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "me/repo",
                        "PR_NUMBER": "7", "HEAD_SHA": "abc"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(pr_review, "changed_code_files", lambda *a: ["bad.py", "blank.js"])
    reviewed = []
    monkeypatch.setattr(
        pr_review, "review_file",
        lambda url, key, path, code: reviewed.append(path) or response([HIGH]),
    )
    posted = []
    monkeypatch.setattr(pr_review, "upsert_comment", lambda r, p, t, body: posted.append(body))

    assert pr_review.main() == 1  # High issue -> failing check
    assert reviewed == ["bad.py"]
    assert "- `blank.js`: empty file" in posted[0]


def test_review_file_rejects_non_http_url():
    with pytest.raises(RuntimeError, match="https://"):
        pr_review.review_file("file:///etc/passwd", "k", "a.py", "x = 1")
