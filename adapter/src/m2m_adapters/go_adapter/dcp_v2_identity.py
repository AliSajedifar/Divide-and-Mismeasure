"""Explicit old-producer evidence for supplemental checks, never publication."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dcp_check import need
from .intake import binding, read


def authenticate_reference(reference: dict[str, Any]) -> None:
    need(
        binding(Path(reference["path"])) == {key: reference[key] for key in ("bytes", "sha256")},
        "original producer evidence bytes differ",
    )


@dataclass(frozen=True)
class OriginalProducerEvidence:
    """A caller-supplied, hash-bound mapping of old manifest paths to old bytes.

    No fallback search, mtime trust, new-code substitution or identity bypass.
    Runtime binaries retain strict original live-path authentication. The current
    verifier identity belongs in a separate supplemental record.
    """

    mapping_manifest: dict[str, Any]

    def authenticate(self, producer: dict[str, Any]) -> None:
        authenticate_reference(self.mapping_manifest)
        manifest = read(Path(self.mapping_manifest["path"]))
        need(manifest["format"] == "DCP_ORIGINAL_PRODUCER_SOURCE_MAP_V1", "unrecognized historical source mapping")
        authenticate_reference(manifest["producer_manifest"])
        need(read(Path(manifest["producer_manifest"]["path"])) == producer, "historical producer manifest differs")
        rows = manifest["mappings"]
        expected = {row["path"]: row for row in producer["files"]}
        need(len(expected) == len(producer["files"]), "duplicate producer source path")
        need(
            len(rows) == len(expected) and {row["original"]["path"] for row in rows} == set(expected),
            "historical source mapping incomplete or duplicated",
        )
        for row in rows:
            original = expected[row["original"]["path"]]
            need(row["original"] == original, "historical source mapping changes original identity")
            need(
                all(row["retained"][key] == original[key] for key in ("bytes", "sha256")),
                "historical source binding does not match original",
            )
            authenticate_reference(row["retained"])
        for row in producer["runtime"]["binaries"].values():
            authenticate_reference(row)
