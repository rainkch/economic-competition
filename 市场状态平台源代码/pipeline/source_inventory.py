"""Resolve one logical audit row to its physical input file."""
from __future__ import annotations

import re


def physical_source(source_file: str) -> str:
    """Keep the original relative path, dropping an Excel tab or ZIP member."""
    name = str(source_file or "").replace("\\", "/")
    match = re.search(r"\.xlsx(?=\[)|\.zip(?=/)", name, flags=re.IGNORECASE)
    return name[:match.end()] if match else name
