"""Pydantic models for a structured code review.

The LLM must answer with JSON that matches `Review`. Validating it here means the
rest of the app (API response, saved report, UI) can rely on the shape.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

Severity = Literal["High", "Medium", "Low"]
Category = Literal["bug", "security", "performance", "style", "maintainability", "design"]
Source = Literal["ruff", "bandit", "llm"]  # who found the issue

SEVERITIES = ("High", "Medium", "Low")


class Issue(BaseModel):
    severity: Severity
    category: Category
    line: Optional[int] = None
    title: str
    explanation: str
    suggestion: str
    source: Source = "llm"

    # LLMs are not always consistent with case ("high", "Security"); accept that.
    @field_validator("severity", mode="before")
    @classmethod
    def _severity_case(cls, value):
        return value.strip().capitalize() if isinstance(value, str) else value

    @field_validator("category", "source", mode="before")
    @classmethod
    def _lower_case(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class Review(BaseModel):
    summary: str
    strengths: list[str] = Field(default_factory=list)
    issues: list[Issue] = Field(default_factory=list)
    score: int = Field(ge=0, le=100)

    def severity_counts(self) -> dict:
        counts = {s: 0 for s in SEVERITIES}
        for issue in self.issues:
            counts[issue.severity] += 1
        return counts
