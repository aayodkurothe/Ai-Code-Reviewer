"""Small helpers with no Azure dependency, so they are easy to unit test."""

import os
import re


def safe_name(filename: str) -> str:
    """Keep only a safe base name so nobody can write to odd paths."""
    name = os.path.basename(filename.replace("\\", "/"))
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:100] or "file"
