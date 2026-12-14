"""Offline tests for storage, prompt building and filename sanitising."""

import json

import pytest

import llm
import storage
from utils import safe_name


def test_storage_roundtrip():
    storage.save("review-reports", "a.json", json.dumps({"ok": 1}))
    assert json.loads(storage.load("review-reports", "a.json")) == {"ok": 1}


def test_storage_missing():
    with pytest.raises(storage.NotFound):
        storage.load("review-reports", "nope.json")


def test_messages():
    msgs = llm.build_messages("x.py", "print(1)")
    assert msgs[0]["role"] == "system"
    assert "print(1)" in msgs[1]["content"]


@pytest.mark.parametrize(
    "given, expected",
    [
        ("../../etc/passwd", "passwd"),
        ("a b/c.py", "c.py"),
        ("..\\..\\windows\\evil.py", "evil.py"),
        ("my file (1).py", "my_file__1_.py"),
        ("", "file"),
        ("x" * 300 + ".py", "x" * 100),
    ],
)
def test_safe_name(given, expected):
    assert safe_name(given) == expected
