"""Offline checks - no API key, no Azure, no extra packages needed.

Run:  python test_local.py
"""

import json
import os
import re
import sys
import tempfile
import types

# Make the Azure/OpenAI imports optional for this test only.
for mod in ("azure", "azure.functions"):
    sys.modules.setdefault(mod, types.ModuleType(mod))

os.environ.pop("AZURE_STORAGE_CONNECTION_STRING", None)
os.environ["LOCAL_DATA_DIR"] = tempfile.mkdtemp()

import llm  # noqa: E402
import storage  # noqa: E402


def test_storage_roundtrip():
    storage.save("review-reports", "a.json", json.dumps({"ok": 1}))
    assert json.loads(storage.load("review-reports", "a.json")) == {"ok": 1}


def test_storage_missing():
    try:
        storage.load("review-reports", "nope.json")
    except storage.NotFound:
        return
    raise AssertionError("expected NotFound")


def test_messages():
    msgs = llm.build_messages("x.py", "print(1)")
    assert msgs[0]["role"] == "system" and "print(1)" in msgs[1]["content"]


def test_safe_name_logic():
    # same logic as function_app.safe_name, copied so we don't import azure.functions
    def safe_name(f):
        n = os.path.basename(f.replace("\\", "/"))
        return re.sub(r"[^A-Za-z0-9._-]", "_", n)[:100] or "file"

    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("a b/c.py") == "c.py"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
