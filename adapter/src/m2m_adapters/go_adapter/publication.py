"""Byte-bound semantic receipts and atomic Go publication, no saved PASS authority."""

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import platform
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from ..core.serialization import canonical_json_bytes, write_json
from .contracts import COMMON, PROFILE, check, require
from .governance import DATA, PACKAGE, REPO, SOURCE_LAYOUT, implementation_file
from .intake import binding, read, validator_identity
from .verify import Expected, verify_package


def environment_record() -> dict[str, Any]:
    packages = {}
    for name in (
        "numpy",
        "pyarrow",
        "ijson",
        "jsonschema",
        "attrs",
        "referencing",
        "rpds-py",
        "jsonschema-specifications",
    ):
        dist = importlib.metadata.distribution(name)
        files = []
        for item in dist.files or ():
            p = Path(str(dist.locate_file(item)))
            if p.is_file() and p.suffix != ".pyc" and "__pycache__" not in p.parts:
                files.append({"path": str(item).replace("\\", "/"), **binding(p)})
        files.sort(key=lambda r: r["path"].encode())
        packages[name] = {
            "version": dist.version,
            "actual_files_digest": hashlib.sha256(canonical_json_bytes(files)).hexdigest(),
            "file_count": len(files),
        }
    binaries = {}
    for p in (Path(sys.executable), Path(sys.base_prefix) / "python311.dll", Path(sys.base_prefix) / "python.exe"):
        if p.is_file():
            binaries[str(p)] = binding(p)
    return {
        "python": sys.version,
        "platform": platform.platform(),
        "executable": sys.executable,
        "binaries": binaries,
        "packages": packages,
        "locked_runtime_reproduction": "NOT_CLAIMED",
        "locks_unchanged": {n: binding(DATA / n) for n in ("requirements.lock", "requirements-runtime.lock")},
    }


def implementation_identity(validator: dict[str, Any], runtime: dict[str, Any]) -> dict[str, Any]:
    names = [
        "src/m2m_adapters/" + p.relative_to(PACKAGE).as_posix()
        for p in [*(PACKAGE / "go_adapter").glob("*.py"), *(PACKAGE / "assets").glob("*.txt")]
    ]
    names.extend(
        (
            "src/m2m_adapters/run.py",
            "src/m2m_adapters/cli.py",
            "src/m2m_adapters/core/text.py",
            "src/m2m_adapters/core/relations.py",
            "src/m2m_adapters/core/serialization.py",
            "configs/go-adapter-v1.json",
            "schemas/go-adapter-envelope-v1.schema.json",
        )
    )
    files = [{"path": name, **binding(implementation_file(name))} for name in sorted(names, key=str.encode)]
    validator_identity(validator)
    native_validator = {"receipt_sha256": validator["receipt_sha256"], "binding": validator["binding"]}
    if "java_sha256" in validator:
        native_validator.update(java=validator["java"], java_sha256=validator["java_sha256"])
    scientific = {
        "profile": PROFILE,
        "files": files,
        "runtime": runtime,
        "validator": native_validator,
    }
    git_head = git_status = None
    if SOURCE_LAYOUT and (REPO / ".git").exists():
        git_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
        git_status = subprocess.check_output(["git", "status", "--porcelain=v1"], cwd=REPO, text=True)
    return {
        **scientific,
        "sha256": hashlib.sha256(canonical_json_bytes(scientific)).hexdigest(),
        "git_head": git_head,
        "git_status": git_status,
        "identity_rule": "ACTUAL_SCIENTIFIC_BYTES_AND_RUNTIME_NOT_HEAD_ALONE",
    }


def assert_implementation(identity: dict[str, Any]) -> None:
    for row in identity["files"]:
        check(
            binding(implementation_file(row["path"])) == {"bytes": row["bytes"], "sha256": row["sha256"]},
            "scientific code changed",
        )


def members(root: Path) -> dict[str, dict[str, Any]]:
    output = {}
    for p in root.rglob("*"):
        check(
            not p.is_symlink()
            and not (getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            "linked package member",
        )
        if p.is_file():
            output[p.relative_to(root).as_posix()] = binding(p)
    return dict(sorted(output.items(), key=lambda item: item[0].encode()))


def seal(root: Path) -> None:
    data = members(root)
    scientific = {
        k: v
        for k, v in data.items()
        if k not in {"execution-record.json", "checksums.sha256", "package-checksums.sha256"}
    }
    (root / "checksums.sha256").write_text(
        "".join(f"{v['sha256']}  {k}\n" for k, v in scientific.items()), encoding="utf-8", newline="\n"
    )
    # Reuse payload digests only within this seal; verification always reads afresh.
    data["checksums.sha256"] = binding(root / "checksums.sha256")
    data = dict(sorted(data.items(), key=lambda item: item[0].encode()))
    (root / "package-checksums.sha256").write_text(
        "".join(f"{v['sha256']}  {k}\n" for k, v in data.items() if k != "package-checksums.sha256"),
        encoding="utf-8",
        newline="\n",
    )


def verify_seal(root: Path) -> dict[str, dict[str, Any]]:
    data = members(root)
    check(set(COMMON) <= set(data), "missing common package members")
    for filename, excluded in (
        ("checksums.sha256", {"execution-record.json", "checksums.sha256", "package-checksums.sha256"}),
        ("package-checksums.sha256", {"package-checksums.sha256"}),
    ):
        expected = "".join(f"{row['sha256']}  {key}\n" for key, row in data.items() if key not in excluded)
        check((root / filename).read_text(encoding="utf-8") == expected, "checksum/membership mismatch")
    schema = read(DATA / "schemas/go-adapter-envelope-v1.schema.json")
    validator = Draft202012Validator(schema)
    for name in data:
        if name.endswith(".json") and not name.endswith("file_names.json"):
            validator.validate(read(root / name))
    return data


class PublicationSession:
    def __init__(self, expected: Expected, identity: dict[str, Any], subject: str):
        self.expected = expected
        self.identity = identity
        self.subject = subject
        self.receipts: dict[str, dict[str, Any]] = {}

    def publish(self, staging: Path, destination: Path, method: str, observation_path: Path) -> dict[str, Any]:
        require(not destination.exists(), "refuse overwrite of published Go result")
        before = verify_seal(staging)
        start = time.perf_counter()
        observation = verify_package(self.expected, staging, method, self.subject, self.identity)
        observation["verification_seconds"] = time.perf_counter() - start
        # Bind original bytes, neutral index input and current scientific code again
        # immediately before the irreversible publication step.
        self.expected.raw.assert_bound()
        assert_implementation(self.identity)
        check(members(staging) == before, "package changed during semantic verification")
        receipt = {
            "version": "m2m-go-live-verification-receipt-v1",
            "subject": self.subject,
            "method": method,
            "implementation_sha256": self.identity["sha256"],
            "input_bindings": self.expected.raw.inputs,
            "members": before,
            "observation_sha256": hashlib.sha256(canonical_json_bytes(observation)).hexdigest(),
        }
        receipt["receipt_id"] = hashlib.sha256(canonical_json_bytes(receipt)).hexdigest()
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, destination)
        observation_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(
            observation_path,
            {"receipt": receipt, "observation": observation, "published_path": str(destination.resolve())},
        )
        self.receipts[method] = receipt
        return {
            "method": method,
            "subject": self.subject,
            "state": "VERIFIED",
            "terminal": observation["terminal"],
            "path": str(destination.resolve()),
            "implementation_sha256": self.identity["sha256"],
            "input_sha256": self.expected.raw.inputs["native.json"]["sha256"],
            "receipt_id": receipt["receipt_id"],
            "observation": {"path": str(observation_path.resolve()), **binding(observation_path)},
            "counts": observation["observations"],
            "consumer_readiness": "NOT_IMPLEMENTED",
            "method_execution": "NOT_RUN",
        }


def disk_preflight(root: Path, native_bytes: int) -> dict[str, int]:
    # Space estimate only; no retired artificial RAM/GPU prerequisite.
    free = shutil.disk_usage(root).free
    needed = native_bytes * 5 + 16 * 1024 * 1024
    require(free >= needed, f"insufficient staging disk: need {needed}, available {free}")
    return {"free_bytes": free, "estimated_staging_bytes": needed}
