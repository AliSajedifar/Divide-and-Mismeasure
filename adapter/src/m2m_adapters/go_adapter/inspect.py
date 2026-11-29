"""Reopen one current Go package against its explicitly supplied native input."""

from __future__ import annotations

import json
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

from .contracts import METHODS, VerificationError, check
from .intake import RawIndex, configured_validator, read, snapshot
from .publication import environment_record, implementation_identity, verify_seal
from .verify import Expected, verify_package


def inspect_package(root: Path, native: Path, config: dict[str, Any], source_path: str | None = None) -> dict[str, Any]:
    sealed = verify_seal(root)
    manifest = read(root / "run-manifest.json")["data"]
    method, subject = manifest["method"], manifest["subject_id"]
    check(method in METHODS, "unsupported Go method")
    validator = configured_validator(config)
    current = implementation_identity(validator, environment_record())
    recorded = manifest["implementation"]
    # Git annotations describe the producing checkout. The bound file inventory,
    # runtime, validator and their framed digest identify the scientific bytes.
    for key in current.keys() - {"git_head", "git_status"}:
        check(current[key] == recorded[key], f"current producer differs: {key}")
    entry = {"native_directory_absolute": str(native.resolve()), "files": manifest["inputs"]}
    with tempfile.TemporaryDirectory(prefix="m2m-go-readback-") as work:
        directory = snapshot(entry, Path(work), validator)
        with closing(RawIndex(directory, Path(work) / "raw.sqlite")) as raw:
            result = verify_package(Expected(raw), root, method, subject, recorded)
            summary = {
                "status": result["status"],
                "terminal": result["terminal"],
                "failed_gates": result["failed_gates"],
                "native_quality": raw.analysis["semantic_status"],
                "members": len(sealed),
                "method": method,
                "subject": subject,
                "documents": len(read(root / "entity-order-manifest.json")["data"]["emitted_unit_ids"])
                if method == "monoembed"
                else None,
            }
            if source_path is not None:
                check(
                    method == "monoembed" and summary["documents"],
                    "source inspection requires emitted MonoEmbed documents",
                )
                with (root / "unit-documents.jsonl").open(encoding="utf-8") as lines:
                    document = next((d for d in map(json.loads, lines) if d["source_path"] == source_path), None)
                if document is None:
                    raise VerificationError(f"source path absent from emitted documents: {source_path}")
                summary["source"] = {k: document[k] for k in ("ordinal", "source_path", "unit_id", "content_sha256")}
                summary["source"]["preview"] = document["content"].splitlines()[:6]
            raw.assert_bound()
    check(verify_seal(root) == sealed, "package changed during readback")
    return summary
