from __future__ import annotations

import base64
import hashlib
import os
import stat
from collections.abc import Iterable
from pathlib import Path, PurePosixPath
from typing import Any

from .contracts import ParserPackageError


def _is_reparse_point(path: Path) -> bool:
    try:
        attrs = path.stat(follow_symlinks=False).st_file_attributes
    except (AttributeError, FileNotFoundError):
        return path.is_symlink()
    return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_materialized_path(root: Path, relative: str) -> Path:
    posix = PurePosixPath(relative.replace("\\", "/"))
    if posix.is_absolute() or not posix.parts or any(part in {"", ".", ".."} for part in posix.parts):
        raise ParserPackageError(f"unsafe materialized path: {relative}")
    if ":" in posix.parts[0]:
        raise ParserPackageError(f"drive-qualified materialized path: {relative}")
    root_abs = root.resolve()
    target = root_abs.joinpath(*posix.parts)
    if os.path.commonpath(
        (os.path.normcase(str(root_abs)), os.path.normcase(str(target.resolve(strict=False))))
    ) != os.path.normcase(str(root_abs)):
        raise ParserPackageError(f"materialized path escapes root: {relative}")
    current = root_abs
    for part in posix.parts[:-1]:
        current /= part
        if current.exists() and _is_reparse_point(current):
            raise ParserPackageError(f"reparse point in materialized path: {relative}")
    return target


def materialize_source_view(
    files: Iterable[dict[str, Any]],
    destination: Path,
    source_root_build_units: dict[str, str | None] | None = None,
    scope_terminals: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    destination.mkdir(parents=True, exist_ok=True)
    source_root_build_units = source_root_build_units or {}
    scope_terminals = scope_terminals or {}
    seen: set[str] = set()
    records: list[dict[str, Any]] = []
    for row in sorted(files, key=lambda item: str(item["path"]).encode("utf-8")):
        relative = str(row["path"]).replace("\\", "/")
        folded = relative.casefold()
        if folded in seen:
            raise ParserPackageError(f"duplicate materialized path: {relative}")
        seen.add(folded)
        if row.get("inclusion_state") != "INCLUDED" or row.get("source_set_role") != "PRODUCTION":
            raise ParserPackageError(f"excluded source requested for materialization: {relative}")
        raw = base64.b64decode(row["original_content_base64"], validate=True)
        digest = hashlib.sha256(raw).hexdigest()
        if len(raw) != int(row["original_byte_length"]) or digest != row["original_hash"]:
            raise ParserPackageError(f"original source custody mismatch: {relative}")
        target = safe_materialized_path(destination, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        materialized = target.read_bytes()
        materialized_digest = hashlib.sha256(materialized).hexdigest()
        if materialized_digest != digest:
            raise ParserPackageError(f"materialized source hash mismatch: {relative}")
        source_root_id = str(row["source_root_id"])
        records.append(
            {
                "canonical_file_id": str(row["id"]),
                "source_path": relative,
                "materialized_path": f"governed-source-view/{relative}",
                "original_sha256": digest,
                "materialized_sha256": materialized_digest,
                "encoding": str(row["encoding"]),
                "original_byte_length": len(raw),
                "source_root_id": source_root_id,
                "build_unit_id": source_root_build_units.get(source_root_id),
                "source_set_role": str(row["source_set_role"]),
                "inclusion_state": str(row["inclusion_state"]),
                "scope_terminal": scope_terminals.get(relative, "INCLUDED"),
                "byte_preserving": True,
            }
        )
    return records
