"""Recover report mirrors by the content key recorded at ingestion, independent of the host."""
import hashlib
import re
from pathlib import Path
from zipfile import ZipFile

from pipeline.database import MINIO_MIRROR_DIR, RAW_DIR


def report_digest(key):
    match = re.fullmatch(r"\d{4}-\d\d-\d\d_([0-9a-f]{10})\.md", key)
    if not match:
        raise ValueError("Unexpected research report object name")
    return match[1]


def report_bytes(keys, mirror: Path = MINIO_MIRROR_DIR, archive: Path | None = None):
    """Yield verified (object_key, bytes) from the mirror or the original ZIP in one pass."""
    missing = {}
    for key in sorted(set(keys)):
        digest = report_digest(key)
        file = mirror / key
        if file.is_file():
            data = file.read_bytes()
            if hashlib.sha256(data).hexdigest()[:10] == digest:
                yield key, data
                continue
        missing.setdefault(digest, []).append(key)
    archive = archive or RAW_DIR / "全球资金信息摘要.zip"
    if missing and archive.is_file():
        with ZipFile(archive) as z:
            for info in z.infolist():
                if not missing:
                    break
                if info.is_dir() or not info.filename.lower().endswith(".md"):
                    continue
                data = z.read(info)
                digest = hashlib.sha256(data).hexdigest()[:10]
                for key in missing.pop(digest, []):
                    yield key, data
    if missing:
        count = sum(map(len, missing.values()))
        raise RuntimeError(f"{count} research reports missing or damaged. Restore the original ZIP or local mirror.")
