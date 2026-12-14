"""Review cache: identical code + model + file type -> reuse the saved report.

The key is a SHA-256 hash, so the index never contains the code itself. Each
index entry is a tiny JSON file `<hash>.json` in the review-cache container that
points to a report in review-reports. Free-tier LLM calls are slow and rate
limited, so skipping repeat reviews matters.
"""

import datetime
import hashlib
import json
import logging

import storage


def cache_key(code: str, model: str, filename: str) -> str:
    """Hash of everything that changes the review result.

    The file extension is included because it decides whether ruff/bandit run.
    """
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    data = "\0".join([model or "", extension, code])
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def lookup(key: str):
    """Return (report_filename, report_dict) for a cache hit, else None.

    Any problem (missing index, report deleted, bad JSON) counts as a miss.
    """
    try:
        entry = json.loads(storage.load(storage.CACHE_CONTAINER, f"{key}.json"))
        name = entry["report_filename"]
        return name, json.loads(storage.load(storage.REPORT_CONTAINER, name))
    except storage.NotFound:
        return None
    except Exception:
        logging.warning("Ignoring unreadable cache entry %s", key, exc_info=True)
        return None


def store(key: str, report_filename: str) -> None:
    entry = {
        "report_filename": report_filename,
        "cached_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }
    storage.save(storage.CACHE_CONTAINER, f"{key}.json", json.dumps(entry))
