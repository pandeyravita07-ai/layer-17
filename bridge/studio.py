"""Safe HTML and ZIP import engine for Live Building Studio (Part 4)."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import zipfile
from pathlib import Path
from typing import Any


MAX_ZIP_FILES = 200
MAX_ZIP_BYTES = 20 * 1024 * 1024  # 20 MB uncompressed cap


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_safe_member(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return False
    norm = os.path.normpath(name)
    if norm.startswith("..") or "/../" in f"/{norm}/" or norm == ".":
        return False
    return True


def import_html(
    studio_root: Path,
    product_id: str,
    version: str,
    filename: str,
    content_bytes: bytes,
) -> dict[str, Any]:
    """Save an imported HTML file into an isolated version directory."""
    safe_name = os.path.basename(filename or "index.html")
    if not safe_name.lower().endswith((".html", ".htm")):
        safe_name += ".html"
    dest_dir = studio_root / product_id / version
    dest_dir.mkdir(parents=True, exist_ok=True)
    entry = dest_dir / safe_name
    entry.write_bytes(content_bytes)
    return {
        "entry_path": str(entry),
        "size_bytes": len(content_bytes),
        "sha256": _sha256_bytes(content_bytes),
        "files": [safe_name],
    }


def import_zip(
    studio_root: Path,
    product_id: str,
    version: str,
    zip_bytes: bytes,
) -> dict[str, Any]:
    """Safely extract a ZIP project with zip-slip and size/count protections."""
    if len(zip_bytes) > MAX_ZIP_BYTES:
        raise ValueError("zip_exceeds_size_limit")
    dest_dir = (studio_root / product_id / version).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    # Save original zip for download
    archive_path = dest_dir / "_original.zip"
    archive_path.write_bytes(zip_bytes)

    extracted: list[str] = []
    total_size = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError("zip_too_many_files")
        for info in infos:
            if info.is_dir():
                continue
            if not _is_safe_member(info.filename):
                raise ValueError(f"unsafe_zip_path:{info.filename}")
            # Reject symlinks
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"symlink_not_allowed:{info.filename}")
            total_size += info.file_size
            if total_size > MAX_ZIP_BYTES:
                raise ValueError("zip_uncompressed_exceeds_limit")
            target = (dest_dir / info.filename).resolve()
            if not str(target).startswith(str(dest_dir) + os.sep):
                raise ValueError(f"zip_slip_detected:{info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read(info.filename)
            target.write_bytes(data)
            extracted.append(info.filename)

    if not extracted:
        raise ValueError("zip_empty")

    # Pick entry HTML if present, else first file
    entry_rel = next((f for f in extracted if f.lower().endswith("index.html")), None)
    if not entry_rel:
        entry_rel = next((f for f in extracted if f.lower().endswith((".html", ".htm"))), extracted[0])
    entry_file = dest_dir / entry_rel
    entry_bytes = entry_file.read_bytes()
    return {
        "entry_path": str(entry_file),
        "archive_path": str(archive_path),
        "size_bytes": total_size,
        "sha256": _sha256_bytes(entry_bytes),
        "files": extracted,
    }


def decode_upload_content(body: dict[str, Any]) -> bytes:
    if body.get("content_base64"):
        return base64.b64decode(body["content_base64"])
    if isinstance(body.get("content"), str):
        return body["content"].encode("utf-8")
    raise ValueError("content_or_content_base64_required")
