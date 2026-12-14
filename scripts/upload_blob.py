"""Upload a file to the incoming-code container and wait for its review report.

Works with Azurite locally (default) or a real storage account:

    python scripts/upload_blob.py samples/buggy.py
    AZURE_STORAGE_CONNECTION_STRING="..." python scripts/upload_blob.py app.py

The Functions host must be running with the blob trigger enabled
(AzureWebJobsStorage set, see README). The connection string is never printed.
"""

import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path

from azure.storage.blob import BlobServiceClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils import safe_name  # noqa: E402

INCOMING = "incoming-code"
REPORTS = "review-reports"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", help="source file to upload")
    parser.add_argument("--timeout", type=int, default=180, help="seconds to wait for the report")
    args = parser.parse_args()

    conn = (
        os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
        or os.environ.get("AzureWebJobsStorage")
        or "UseDevelopmentStorage=true"  # Azurite
    )
    service = BlobServiceClient.from_connection_string(conn)
    incoming = service.get_container_client(INCOMING)
    if not incoming.exists():
        incoming.create_container()

    path = Path(args.file)
    name = safe_name(path.name)
    started = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=5)
    incoming.upload_blob(name, path.read_bytes(), overwrite=True)
    print(f"Uploaded {path} -> {INCOMING}/{name}; waiting for the report...")

    reports = service.get_container_client(REPORTS)
    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        if reports.exists():
            for blob in reports.list_blobs():
                if blob.name.endswith(f"-{name}.json") and blob.last_modified >= started:
                    report = json.loads(reports.download_blob(blob.name).readall())
                    review = report.get("review") or {}
                    print(f"Report: {REPORTS}/{blob.name}")
                    print(f"Score: {review.get('score')}  parse_error: {report['parse_error']}")
                    for issue in review.get("issues", []):
                        print(
                            f"  {issue['severity']:<6} line {issue['line']} "
                            f"[{issue['source']}] {issue['title']}"
                        )
                    return 0
        time.sleep(3)

    print(
        "No new report yet. Check the function logs. If this exact code was reviewed "
        "before, the cached report is reused and no new one is written."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
