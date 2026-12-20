"""HTTP auth levels: API endpoints need a function key on Azure, the UI page does not."""

import functools

import azure.functions as func
import pytest

import function_app


@functools.cache  # app.get_functions() raises "not unique" if called a second time
def auth_levels() -> dict:
    return {
        fn.get_function_name(): fn.get_bindings()[0].auth_level
        for fn in function_app.app.get_functions()
        if fn.get_function_name() in ("review_code", "get_report", "ui")
    }


def test_api_needs_a_function_key_by_default():
    levels = auth_levels()
    assert levels["review_code"] == func.AuthLevel.FUNCTION
    assert levels["get_report"] == func.AuthLevel.FUNCTION


def test_ui_page_is_always_anonymous():
    assert auth_levels()["ui"] == func.AuthLevel.ANONYMOUS


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, func.AuthLevel.FUNCTION),
        ("function", func.AuthLevel.FUNCTION),
        ("FUNCTION", func.AuthLevel.FUNCTION),
        ("anonymous", func.AuthLevel.ANONYMOUS),
        (" Anonymous ", func.AuthLevel.ANONYMOUS),
        ("admin-typo", func.AuthLevel.FUNCTION),  # unknown values fail closed
    ],
)
def test_auth_level_setting(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("AUTH_LEVEL", raising=False)
    else:
        monkeypatch.setenv("AUTH_LEVEL", value)
    assert function_app.http_auth_level() == expected
