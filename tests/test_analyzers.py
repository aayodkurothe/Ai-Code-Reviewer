"""Normalising ruff/bandit output. Uses saved JSON; never runs the real tools."""

import json
from pathlib import Path

import analyzers
from schemas import Issue

DATA = Path(__file__).parent / "data"
RUFF_OUT = (DATA / "ruff_sample.json").read_text()
BANDIT_OUT = (DATA / "bandit_sample.json").read_text()


def test_bandit_findings_for_buggy_py():
    issues = analyzers.normalise_bandit(json.loads(BANDIT_OUT))
    by_line = {i["line"]: i for i in issues}
    assert by_line[8]["title"].startswith("B105")  # hardcoded password
    assert by_line[8]["severity"] == "Low"
    assert by_line[10]["title"].startswith("B605")  # os.system with a shell
    assert by_line[10]["severity"] == "High"
    assert all(i["source"] == "bandit" and i["category"] == "security" for i in issues)


def test_ruff_findings_mapped():
    issues = analyzers.normalise_ruff(json.loads(RUFF_OUT))
    by_code = {i["title"].split(":")[0]: i for i in issues}
    assert by_code["F401"]["category"] == "maintainability"
    assert by_code["F401"]["severity"] == "Low"
    assert by_code["F821"]["severity"] == "High"
    assert by_code["B006"]["line"] == 4
    assert "docs.astral.sh" in by_code["F821"]["suggestion"]
    assert all(i["source"] == "ruff" for i in issues)


def test_normalised_findings_match_issue_schema():
    raw = analyzers.normalise_ruff(json.loads(RUFF_OUT))
    raw += analyzers.normalise_bandit(json.loads(BANDIT_OUT))
    for item in raw:
        Issue.model_validate(item)


def test_non_python_file_is_skipped(monkeypatch):
    monkeypatch.setattr(analyzers, "_run", lambda *a: (_ for _ in ()).throw(AssertionError))
    issues, status = analyzers.analyze("app.js", "console.log(1)")
    assert issues == []
    assert status == {"ruff": "skipped: not a Python file", "bandit": "skipped: not a Python file"}


def test_missing_tool_is_skipped(monkeypatch):
    monkeypatch.setattr(analyzers.importlib.util, "find_spec", lambda name: None)
    issues, status = analyzers.analyze("a.py", "x = 1")
    assert issues == []
    assert status["ruff"] == status["bandit"] == "skipped: not installed"


def test_analyze_combines_tools_and_cleans_up(monkeypatch):
    seen_paths = []

    def fake_run(module, args, path):
        seen_paths.append(Path(path))
        assert Path(path).read_text(encoding="utf-8") == "x = 1"
        return {"ruff": RUFF_OUT, "bandit": BANDIT_OUT}[module]

    monkeypatch.setattr(analyzers, "_run", fake_run)
    issues, status = analyzers.analyze("a.py", "x = 1")
    assert status == {"ruff": "ok", "bandit": "ok"}
    assert {i["source"] for i in issues} == {"ruff", "bandit"}
    project = Path(__file__).resolve().parent.parent
    for path in seen_paths:
        assert not path.exists()  # temp file deleted
        assert project not in path.resolve().parents  # and it was outside the repo


def test_tool_error_does_not_break_review(monkeypatch):
    monkeypatch.setattr(analyzers, "_run", lambda *a: "not json")
    issues, status = analyzers.analyze("a.py", "x = 1")
    assert issues == []
    assert status == {"ruff": "skipped: tool error", "bandit": "skipped: tool error"}


def test_child_pythonpath_uses_os_separator(monkeypatch, tmp_path):
    monkeypatch.setenv("PYTHONPATH", "C:\\a\\b:C:\\c\\d")  # what the local host sets
    monkeypatch.setattr(analyzers.sys, "path", [str(tmp_path), "", str(tmp_path / "missing")])
    assert analyzers._child_env()["PYTHONPATH"] == str(tmp_path)


def test_assert_warning_dropped_only_for_test_files(monkeypatch):
    bandit_out = json.dumps({"results": [{
        "test_id": "B101", "test_name": "assert_used", "issue_text": "assert used",
        "issue_severity": "LOW", "issue_confidence": "HIGH", "line_number": 3,
    }, {
        "test_id": "B605", "test_name": "start_process_with_a_shell", "issue_text": "shell",
        "issue_severity": "HIGH", "issue_confidence": "HIGH", "line_number": 5,
    }]})
    monkeypatch.setattr(
        analyzers, "_run", lambda module, args, path: bandit_out if module == "bandit" else "[]"
    )
    app_issues, _ = analyzers.analyze("app.py", "x = 1")
    test_issues, _ = analyzers.analyze("tests/test_app.py", "x = 1")
    assert [i["title"][:4] for i in app_issues] == ["B101", "B605"]
    assert [i["title"][:4] for i in test_issues] == ["B605"]  # real findings are kept
    assert analyzers.is_test_file("tests_test_auth.py")  # a path flattened by safe_name
    assert not analyzers.is_test_file("latest_report.py")
