"""Blob trigger: an uploaded file gets a report. LLM mocked, local storage, no Azurite."""

import json

import azure.functions as func
import pytest

import function_app
import llm
import storage
from helpers import VALID_REVIEW, FakeClient


def upload(data: bytes, name: str = "incoming-code/app.py") -> None:
    function_app.review_uploaded_blob(func.blob.InputStream(data=data, name=name))


def saved_reports() -> list:
    folder = storage.LOCAL_ROOT / storage.REPORT_CONTAINER
    return [json.loads(p.read_text()) for p in folder.glob("*.json")] if folder.exists() else []


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient(json.dumps(VALID_REVIEW), json.dumps(VALID_REVIEW))
    monkeypatch.setattr(llm, "get_client", lambda: fake)
    return fake


def test_upload_produces_report(client):
    upload(b"import os\nos.system(input())\n", "incoming-code/team/app.py")
    [report] = saved_reports()
    assert report["trigger"] == "blob"
    assert report["source_blob"] == "incoming-code/team/app.py"
    assert report["filename"] == "app.py"
    assert report["review"]["score"] == 30
    assert len(client.calls) == 1


def test_bom_is_stripped(client):
    upload("﻿x = 1\n".encode("utf-8"))
    assert "﻿" not in client.calls[0]["messages"][1]["content"]


def test_same_file_twice_uses_cache(client):
    upload(b"x = 1\n")
    upload(b"x = 1\n", "incoming-code/copy.py")
    assert len(client.calls) == 1
    assert len(saved_reports()) == 1


@pytest.mark.parametrize(
    "data",
    [
        b"\xff\xfe\x00binary",  # not UTF-8
        b"   \n\n",  # empty
        b"x" * (function_app.MAX_CODE_CHARS + 1),  # too large
    ],
)
def test_unusable_files_are_skipped(client, data):
    upload(data)
    assert client.calls == []
    assert saved_reports() == []


def test_llm_outage_raises_so_runtime_retries(monkeypatch):
    def down():
        raise llm.LLMUnavailable("APITimeoutError")

    monkeypatch.setattr(llm, "review", lambda *a, **k: down())
    with pytest.raises(llm.LLMUnavailable):
        upload(b"x = 1\n")
    assert saved_reports() == []


def test_http_reports_are_marked_http(client):
    from helpers import make_request

    function_app.review_code(make_request({"filename": "a.py", "code_content": "y = 2"}))
    assert saved_reports()[0]["trigger"] == "http"


@pytest.mark.parametrize(
    "env, expected",
    [
        ({}, False),
        ({"AzureWebJobsStorage": ""}, False),
        ({"AzureWebJobsStorage": "UseDevelopmentStorage=true"}, True),
        ({"AzureWebJobsStorage__accountName": "mystorage"}, True),
    ],
)
def test_blob_trigger_only_with_storage(monkeypatch, env, expected):
    for key in [k for k in function_app.os.environ if k.lower().startswith("azurewebjobsstorage")]:
        monkeypatch.delenv(key)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert function_app.blob_trigger_enabled() is expected
