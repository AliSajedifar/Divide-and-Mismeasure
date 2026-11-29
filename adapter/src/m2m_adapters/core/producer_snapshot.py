"""Small exact-byte reference resolver and separately recorded verifier identity.

Historical paths are locators. A caller pins a mapping manifest by hash, and
each relocation retains the original length/hash. Nothing normalizes text.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import platform
import stat
import sys
from pathlib import Path
from typing import Any

from ..resources import DATA
from .serialization import canonical_json_bytes


def file_identity(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 0x400:
        raise ValueError("evidence must be a regular unlinked file")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("evidence changed during byte authentication")
    return {"bytes": after.st_size, "sha256": digest}


def reference(path: str | Path) -> dict[str, Any]:
    return {"path": str(Path(path).resolve()), **file_identity(path)}


def authenticate(reference_record: dict[str, Any], base: Path | None = None) -> Path:
    path = Path(reference_record["path"])
    if not path.is_absolute():
        if base is None:
            raise ValueError("relative evidence path needs an explicit mapping location")
        path = base / path
    if file_identity(path) != {k: reference_record[k] for k in ("bytes", "sha256")}:
        raise ValueError("exact evidence bytes differ: " + str(path))
    return path


class ExactByteMap:
    def __init__(self, manifest_reference: dict[str, Any]):
        from ..python_adapter.raw import read_json

        self.reference = manifest_reference
        self.path = authenticate(manifest_reference)
        manifest = read_json(self.path)
        if manifest["format"] != "ADAPTER_EXACT_BYTE_MAP_V1":
            raise ValueError("unsupported exact-byte mapping")
        self.rows: dict[tuple[str, int, str], dict[str, Any]] = {}
        for row in manifest["mappings"]:
            key = (row["original"]["path"], row["original"]["bytes"], row["original"]["sha256"])
            if key in self.rows:
                raise ValueError("duplicate exact-byte mapping")
            if any(row["retained"][k] != row["original"][k] for k in ("bytes", "sha256")):
                raise ValueError("mapping changes original byte identity")
            self.rows[key] = row["retained"]

    def resolve(self, original: dict[str, Any]) -> Path:
        key = (original["path"], original["bytes"], original["sha256"])
        if key not in self.rows:
            raise ValueError("original evidence missing from explicit mapping: " + str(original["path"]))
        return authenticate(self.rows[key], self.path.parent)


def runtime_identity() -> dict[str, Any]:
    """Actual numerical runtime bytes, independently of historical version labels."""
    packages = {}
    for name in ("numpy", "pyarrow", "pandas"):
        dist = importlib.metadata.distribution(name)
        files = {}
        for item in dist.files or ():
            path = Path(str(dist.locate_file(item)))
            if path.is_file() and path.suffix != ".pyc" and "__pycache__" not in path.parts:
                files[str(item).replace("\\", "/")] = file_identity(path)
        packages[name] = {
            "version": dist.version,
            "files_digest": hashlib.sha256(canonical_json_bytes(files)).hexdigest(),
            "file_count": len(files),
        }
    binaries = {
        str(p.resolve()): file_identity(p)
        for p in {
            Path(sys.executable),
            Path(sys.base_prefix) / "python.exe",
            Path(sys.base_prefix) / f"python{sys.version_info.major}{sys.version_info.minor}.dll",
        }
        if p.is_file()
    }
    return {
        "executable": sys.executable,
        "version": sys.version,
        "implementation": platform.python_implementation(),
        "binaries": binaries,
        "packages": packages,
    }


def verifier_identity() -> dict[str, Any]:
    import m2m_adapters
    import m2m_adapters.cli

    root = Path(m2m_adapters.__file__).resolve().parent
    files = {p.relative_to(root).as_posix(): file_identity(p) for p in sorted(root.rglob("*.py"))}
    files.update({p.relative_to(root).as_posix(): file_identity(p) for p in sorted((root / "assets").glob("*.txt"))})
    repo = DATA
    for directory in ("configs", "schemas"):
        for p in sorted((repo / directory).glob("*.json")):
            files[f"{directory}/{p.name}"] = file_identity(p)
    return {
        "module_origin": str(root / "__init__.py"),
        "cli_origin": str(Path(m2m_adapters.cli.__file__).resolve()),
        "source_override": str(root.parent),
        "files": files,
        "runtime": runtime_identity(),
    }
