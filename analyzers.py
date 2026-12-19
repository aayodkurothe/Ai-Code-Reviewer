"""Static analysis with ruff (lint/bugs) and bandit (security), Python files only.

The code is written to a temp file outside the project folder (the Functions host
restarts when project files change), each tool runs with JSON output and a
timeout, and the temp file is deleted. Findings are normalised to the
schemas.Issue shape with source "ruff" or "bandit".

If a tool is not installed, times out or crashes, it is skipped with a note:
the LLM review still runs.
"""

import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
import tempfile

TOOL_TIMEOUT_SECONDS = 30

# Default ruff rules (E4, E7, E9, F) plus flake8-bugbear (B). Line-length/style
# noise is left out on purpose; the LLM comments on style.
RUFF_RULES = "E4,E7,E9,F,B"

# Ruff rule -> (category, severity). First matching prefix wins.
RUFF_MAP = [
    ("E9", "bug", "High"),  # syntax / IO errors: the file will not run
    ("F821", "bug", "High"),  # undefined name
    ("F401", "maintainability", "Low"),  # unused import
    ("F841", "maintainability", "Low"),  # unused variable
    ("F", "bug", "Medium"),
    ("B", "bug", "Medium"),
    ("E", "style", "Low"),
]

BANDIT_SEVERITY = {"HIGH": "High", "MEDIUM": "Medium", "LOW": "Low"}


def normalise_ruff(findings: list) -> list:
    issues = []
    for f in findings:
        code = f.get("code") or "ruff"
        category, severity = next(
            ((c, s) for prefix, c, s in RUFF_MAP if code.startswith(prefix)), ("style", "Low")
        )
        fix = (f.get("fix") or {}).get("message")
        suggestion = fix or "See the rule documentation"
        if f.get("url"):
            suggestion += f": {f['url']}"
        issues.append(
            {
                "severity": severity,
                "category": category,
                "line": (f.get("location") or {}).get("row"),
                "title": f"{code}: {f.get('message', '')}".strip(),
                "explanation": f.get("message", ""),
                "suggestion": suggestion,
                "source": "ruff",
            }
        )
    return issues


def normalise_bandit(report: dict) -> list:
    issues = []
    for r in report.get("results", []):
        test_id = r.get("test_id", "bandit")
        explanation = r.get("issue_text", "")
        if r.get("issue_confidence"):
            explanation += f" (bandit confidence: {r['issue_confidence'].lower()})"
        issues.append(
            {
                "severity": BANDIT_SEVERITY.get(r.get("issue_severity", ""), "Medium"),
                "category": "security",
                "line": r.get("line_number"),
                "title": f"{test_id}: {r.get('test_name', '').replace('_', ' ')}".strip(),
                "explanation": explanation,
                "suggestion": f"See {r['more_info']}" if r.get("more_info") else "",
                "source": "bandit",
            }
        )
    return issues


def _child_env() -> dict:
    """Environment for the tool process.

    The Functions host sets PYTHONPATH with ':' separators even on Windows, which
    breaks bandit locally. On Azure, PYTHONPATH is how the child finds the
    packages. So rebuild it from this worker's own sys.path with the right
    separator: that works in both places.
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p and os.path.isdir(p))
    return env


def _run(module: str, args: list, path: str) -> str:
    """Run `python -m <module> ...` on path and return stdout.

    Using sys.executable -m means it works in the venv and on Azure without the
    tool being on PATH. Both tools exit with 1 when they find something, so the
    exit code is not treated as an error; an empty stdout is.
    """
    proc = subprocess.run(
        [sys.executable, "-m", module, *args, path],
        capture_output=True,
        text=True,
        timeout=TOOL_TIMEOUT_SECONDS,
        env=_child_env(),
    )
    if not proc.stdout.strip():
        error = proc.stderr.strip()[-300:]
        raise RuntimeError(f"{module} produced no output (exit {proc.returncode}): {error}")
    return proc.stdout


# pytest tests use `assert` on purpose, so bandit's B101 is noise there.
TEST_FILE = re.compile(r"(^|[\\/_])tests?[\\/_]|(^|[\\/_])test_|_test\.py$|conftest\.py$", re.I)


def is_test_file(filename: str) -> bool:
    return bool(TEST_FILE.search(filename))


TOOLS = {
    "ruff": (
        ["check", "--isolated", "--no-cache", "--select", RUFF_RULES, "--output-format", "json"],
        lambda out: normalise_ruff(json.loads(out)),
    ),
    "bandit": (["-f", "json", "-q"], lambda out: normalise_bandit(json.loads(out))),
}


def analyze(filename: str, code: str) -> tuple:
    """Return (issues, status). status is {"ruff": "ok" | "skipped: why", ...}."""
    if not filename.lower().endswith(".py"):
        return [], {tool: "skipped: not a Python file" for tool in TOOLS}

    issues, status = [], {}
    fd, path = tempfile.mkstemp(suffix=".py", prefix="ai-review-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(code)
        for tool, (args, normalise) in TOOLS.items():
            if importlib.util.find_spec(tool) is None:
                status[tool] = "skipped: not installed"
                continue
            try:
                found = normalise(_run(tool, args, path))
                if tool == "bandit" and is_test_file(filename):
                    found = [i for i in found if not i["title"].startswith("B101")]
                issues += found
                status[tool] = "ok"
            except subprocess.TimeoutExpired:
                status[tool] = f"skipped: timed out after {TOOL_TIMEOUT_SECONDS}s"
            except Exception as exc:  # bad output, crash... never block the review
                logging.warning("%s failed: %s", tool, exc)
                status[tool] = "skipped: tool error"
    finally:
        os.remove(path)
    return issues, status
