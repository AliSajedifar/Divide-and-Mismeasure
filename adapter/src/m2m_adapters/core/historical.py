"""Authenticate the two immutable historical campaigns before using their claims."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from .governance import relative_artifact_path, validate_document
from .profile import _data_path, _read_json_object
from .publication import _is_reparse_point, parse_checksum_manifest, sha256_file, verify_run_checksums

_HISTORICAL_ANCHOR_CONFIG_SHA256 = "5f7c796cfd924de82ce3e4cb820afd4b7c7c7bd03c6729334fbfd745e7822f0d"


def _regular_under(root: Path, relative: str) -> Path:
    normalized = relative_artifact_path(relative)
    if not root.is_dir() or any(_is_reparse_point(part) for part in (root, *root.parents)):
        raise ValueError("historical root must have no link/reparse-point components")
    candidate = root
    parts = PurePosixPath(normalized).parts
    for ordinal, part in enumerate(parts):
        candidate = candidate / part
        if _is_reparse_point(candidate):
            raise ValueError(f"historical anchor path contains a link/reparse point: {relative}")
        if ordinal < len(parts) - 1 and not candidate.is_dir():
            raise ValueError(f"historical anchor directory is missing: {relative}")
    if not candidate.is_file():
        raise ValueError(f"historical anchor file is missing: {relative}")
    candidate.resolve().relative_to(root.resolve())
    return candidate


def _assert_fingerprint(root: Path, record: Mapping[str, Any]) -> Path:
    path = _regular_under(root, str(record["path"]))
    if path.stat().st_size != record["bytes"] or sha256_file(path) != record["sha256"]:
        raise ValueError(f"historical authenticated bytes changed: {record['path']}")
    return path


def load_historical_anchors() -> dict[str, Any]:
    """Load fresh policy bytes without applying the current method registry to history."""

    path = _data_path("configs", "historical-campaign-anchors-v1.json")
    if sha256_file(path) != _HISTORICAL_ANCHOR_CONFIG_SHA256:
        raise ValueError("immutable historical anchor configuration bytes changed")
    document = _read_json_object(path)
    validate_document(document, "historical-campaign-anchors-v1.schema.json", scientific=True)
    return document


def authenticate_historical_campaign(
    historical_root: Path,
    campaign_id: str,
    *,
    supplied_summary: Mapping[str, Any] | None = None,
    summary_path: Path | None = None,
) -> dict[str, Any]:
    """Authenticate summary, exact cells and every package member against frozen seals.

    A historical campaign ID or a newly resealed checksum file is insufficient.
    This check binds raw summaries and both checksum manifests to known historical
    bytes, then independently hashes the actual members named by those manifests.
    Archival schema/cross-document verification remains the caller's next step.
    """

    anchors = load_historical_anchors()
    matches = [row for row in anchors["campaigns"] if row["campaign_id"] == campaign_id]
    if len(matches) != 1:
        raise ValueError(f"campaign is not an authenticated historical anchor: {campaign_id}")
    anchor = matches[0]
    root = Path(historical_root).absolute()
    anchored_path = _assert_fingerprint(root, anchor["summary"])
    if summary_path is not None:
        supplied_path = Path(summary_path)
        if (
            any(_is_reparse_point(part) for part in (supplied_path, *supplied_path.parents))
            or not supplied_path.is_file()
        ):
            raise ValueError("supplied historical summary is not a regular file")
        if supplied_path.read_bytes() != anchored_path.read_bytes():
            raise ValueError("supplied historical campaign summary differs from the authenticated anchor")
    summary = _read_json_object(anchored_path)
    if supplied_summary is not None and dict(supplied_summary) != summary:
        raise ValueError("caller-provided parent summary differs from the authenticated historical summary")
    if (summary.get("schema_version"), summary.get("campaign_id")) != (
        anchor["campaign_contract"],
        campaign_id,
    ):
        raise ValueError("historical campaign profile/identity differs from its anchor")
    cells = summary.get("cells")
    if not isinstance(cells, list) or len(cells) != len(anchor["cells"]):
        raise ValueError("historical campaign cell inventory differs from its anchor")
    fields = ("method", "subject_id", "run_id", "terminal", "scientific_checksum", "adapter_id", "treatment_id")
    for cell, frozen in zip(cells, anchor["cells"], strict=True):
        if not isinstance(cell, Mapping) or any(cell.get(field) != frozen[field] for field in fields):
            raise ValueError("historical ordered cell identity/terminal/checksum differs from its anchor")
        run_relative = f"runs/{frozen['method']}/{frozen['subject_id']}/{frozen['run_id']}"
        package_record = frozen["package_checksum_manifest"]
        scientific_record = frozen["scientific_checksum_manifest"]
        for record, filename in (
            (package_record, "package-checksums.sha256"),
            (scientific_record, "checksums.sha256"),
        ):
            if record["path"] != f"{run_relative}/{filename}":
                raise ValueError("historical checksum anchor is detached from its run")
            manifest_path = _assert_fingerprint(root, record)
            if len(parse_checksum_manifest(manifest_path)) != record["listed_member_count"]:
                raise ValueError("historical anchored checksum member count differs")
        if scientific_record["sha256"] != frozen["scientific_checksum"]:
            raise ValueError("historical scientific checksum anchor is inconsistent")
        run_root = root / run_relative
        verify_run_checksums(run_root)
        manifest = _read_json_object(_regular_under(root, f"{run_relative}/run-manifest.json"))
        expected = {
            "schema_version": frozen["run_contract"],
            "adapter_id": frozen["adapter_id"],
            "adapter_version": frozen["adapter_version"],
            "treatment_id": frozen["treatment_id"],
            "run_id": frozen["run_id"],
            "terminal": frozen["terminal"],
        }
        if any(manifest.get(field) != value for field, value in expected.items()):
            raise ValueError("historical run identity/profile differs from the anchored historical contract")
        if manifest.get("subject", {}).get("subject_id") != frozen["subject_id"]:
            raise ValueError("historical run subject differs from its anchored cell")
    return summary
