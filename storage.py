"""Storage layer.

- If AZURE_STORAGE_CONNECTION_STRING is set  -> Azure Blob Storage (or the free
  local emulator Azurite with "UseDevelopmentStorage=true").
- If it is NOT set                           -> plain files in ./data (zero setup, free).

The rest of the app does not care which one is used.
"""

import os
from pathlib import Path

CODE_CONTAINER = "code-files"
REPORT_CONTAINER = "review-reports"
CACHE_CONTAINER = "review-cache"  # small index files: <sha256>.json -> report name
LOCAL_ROOT = Path(os.environ.get("LOCAL_DATA_DIR", str(Path.home() / "ai-reviewer-data")))


class NotFound(Exception):
    pass


def _use_blob() -> bool:
    return bool(os.environ.get("AZURE_STORAGE_CONNECTION_STRING"))


def _blob_client(container: str, name: str):
    from azure.storage.blob import BlobServiceClient

    service = BlobServiceClient.from_connection_string(
        os.environ["AZURE_STORAGE_CONNECTION_STRING"]
    )
    container_client = service.get_container_client(container)
    if not container_client.exists():
        container_client.create_container()
    return container_client.get_blob_client(name)


def save(container: str, name: str, content: str) -> None:
    if _use_blob():
        _blob_client(container, name).upload_blob(content, overwrite=True)
        return
    path = LOCAL_ROOT / container / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def load(container: str, name: str) -> str:
    if _use_blob():
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return _blob_client(container, name).download_blob().readall().decode("utf-8")
        except ResourceNotFoundError as exc:
            raise NotFound(name) from exc
    path = LOCAL_ROOT / container / name
    if not path.is_file():
        raise NotFound(name)
    return path.read_text(encoding="utf-8")
