"""The Review/Issue models accept good data and reject bad data."""

import pytest
from pydantic import ValidationError

from schemas import Issue, Review

ISSUE = {
    "severity": "High",
    "category": "security",
    "line": 10,
    "title": "Command injection",
    "explanation": "User input goes straight into os.system.",
    "suggestion": "Use subprocess.run with a list of arguments.",
}


def test_valid_review():
    review = Review.model_validate(
        {"summary": "Risky.", "strengths": ["short"], "issues": [ISSUE], "score": 20}
    )
    assert review.issues[0].line == 10
    assert review.severity_counts() == {"High": 1, "Medium": 0, "Low": 0}


def test_line_may_be_null_and_case_is_normalised():
    issue = Issue.model_validate({**ISSUE, "line": None, "severity": "high", "category": "Security"})
    assert issue.line is None
    assert issue.severity == "High"
    assert issue.category == "security"


@pytest.mark.parametrize(
    "bad",
    [
        {**ISSUE, "severity": "Critical"},
        {**ISSUE, "category": "vibes"},
        {k: v for k, v in ISSUE.items() if k != "title"},
    ],
)
def test_invalid_issue_rejected(bad):
    with pytest.raises(ValidationError):
        Issue.model_validate(bad)


@pytest.mark.parametrize("score", [-1, 101])
def test_score_must_be_0_to_100(score):
    with pytest.raises(ValidationError):
        Review.model_validate({"summary": "x", "score": score})
