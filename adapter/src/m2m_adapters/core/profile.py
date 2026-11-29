"""Collision-free current scientific profile and implementation identity."""

from __future__ import annotations

import hashlib
import json
from ..resources import DATA
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

PACKAGE_VERSION = "1.2.0.dev1"
ADAPTER_SEMANTIC_VERSION = "1.2.0"
SCIENTIFIC_PROFILE_ID = "M2M_ADAPTER_PREINTEGRATION_V3"
SCIENTIFIC_PROFILE_CONTRACT = "m2m-adapter-scientific-profile-v3"
SCIENTIFIC_CONTRACT = "m2m-adapter-scientific-contract-v1"
METHOD_REGISTRY_CONTRACT = "m2m-adapter-method-registry-v3"
RUN_CONTRACT = "m2m-adapter-run-v3"
CAMPAIGN_CONTRACT = "m2m-adapter-campaign-v3"
MAPPING_CONTRACT = "m2m-parser-native-mapping-ledger-v3"
LOSS_CONTRACT = "m2m-adapter-loss-ledger-v3"
COVERAGE_CONTRACT = "m2m-adapter-coverage-summary-v3"
REQUIREMENT_STATUS_CONTRACT = "m2m-adapter-requirement-status-v3"
TRANSFORMATION_CONTRACT = "m2m-adapter-transformation-manifest-v3"
STRUCTURED_FAILURE_CONTRACT = "m2m-adapter-structured-failure-v3"
CAMPAIGN_LINEAGE_CONTRACT = "m2m-adapter-campaign-lineage-v3"
RUN_LINEAGE_CONTRACT = "m2m-adapter-run-lineage-v3"
DCP_EVIDENCE_CONTRACT = "m2m-adapter-dcp-evidence-inventory-v3"
SOURCE_TRANSFORMATION_CONTRACT = "m2m-adapter-source-transformation-evidence-v3"
IMPLEMENTATION_MANIFEST_CONTRACT = "m2m-adapter-scientific-implementation-manifest-v1"

ACTIVE_METHOD_ORDER = (
    "rldec",
    "mo2om",
    "msextractor",
    "hierdec",
    "magnet",
    "data-centric",
    "monoembed",
)
EXCLUDED_METHODS = ("CARGO", "CO-GCN")

_MODULE_PATH = Path(__file__).resolve()
_PACKAGE_ROOT = _MODULE_PATH.parents[1]
_SOURCE_ROOT = _MODULE_PATH.parents[3]
_DATA_ROOT = DATA
_FRAME_PREFIX = b"M2M-SCIENTIFIC-IMPLEMENTATION-MANIFEST-V1\n"
_FRAME_DESCRIPTION = (
    "SHA256(M2M-SCIENTIFIC-IMPLEMENTATION-MANIFEST-V1-LF + repeated UTF8(path) + NUL + "
    "decimal(size) + NUL + lowercase_sha256 + LF)"
)


class ScientificProfileError(ValueError):
    """Raised when the active profile or deterministic identity is invalid."""


def _data_path(directory: str, filename: str) -> Path:
    return DATA / directory / filename


def _read_json_object(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ScientificProfileError(f"UTF-8 BOM is prohibited: {path}")

    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ScientificProfileError(f"duplicate JSON key {key!r}: {path}")
            result[key] = value
        return result

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=reject_duplicates)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ScientificProfileError(f"invalid UTF-8 JSON: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ScientificProfileError(f"JSON root must be an object: {path}")
    return cast(dict[str, Any], value)


def load_scientific_profile() -> dict[str, Any]:
    """Read and validate current bytes; callers never share mutable cached policy."""

    profile_path = _data_path("configs", "scientific-profile-v3.json")
    schema_path = _data_path("schemas", "scientific-profile-v3.schema.json")
    profile = _read_json_object(profile_path)
    schema = _read_json_object(schema_path)
    Draft202012Validator.check_schema(schema)
    errors = sorted(Draft202012Validator(schema).iter_errors(profile), key=lambda item: item.json_path)
    if errors:
        first = errors[0]
        raise ScientificProfileError(f"scientific profile violation at {first.json_path}: {first.message}")
    if tuple(profile["active_methods"]) != ACTIVE_METHOD_ORDER:
        raise ScientificProfileError("active method order is not exact")
    if tuple(profile["excluded_methods"]) != EXCLUDED_METHODS:
        raise ScientificProfileError("excluded method inventory is not exact")
    return profile


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scientific_profile_sha256() -> str:
    return _sha256(_data_path("configs", "scientific-profile-v3.json"))


def method_registry_sha256() -> str:
    return _sha256(_data_path("configs", "method-registry.json"))


def requirement_registry_sha256() -> str:
    return _sha256(_data_path("configs", "scientific-contract.json"))


def _frame(records: Iterable[Mapping[str, object]], *, prefix: bytes) -> str:
    digest = hashlib.sha256()
    digest.update(prefix)
    for record in records:
        path = str(record["path"])
        size = int(cast(int, record["bytes"]))
        sha256 = str(record["sha256"])
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(size).encode("ascii"))
        digest.update(b"\0")
        digest.update(sha256.encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def _record(path: Path, logical_path: str) -> dict[str, object]:
    return {"path": logical_path, "bytes": path.stat().st_size, "sha256": _sha256(path)}


def scientific_schema_records() -> list[dict[str, object]]:
    profile = load_scientific_profile()
    records = [
        _record(_data_path("schemas", name), f"schemas/{name}")
        for name in cast(list[str], profile["scientific_schema_files"])
    ]
    return sorted(records, key=lambda row: str(row["path"]).encode("utf-8"))


def scientific_schema_set_sha256() -> str:
    return _frame(
        scientific_schema_records(),
        prefix=b"M2M-SCIENTIFIC-SCHEMA-SET-V1\n",
    )


def scientific_implementation_records() -> list[dict[str, object]]:
    """Inventory every current file capable of changing Adapter scientific behavior."""

    records: list[dict[str, object]] = []
    for path in _PACKAGE_ROOT.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo", ".md", ".rst"}:
            continue
        relative = path.relative_to(_PACKAGE_ROOT).as_posix()
        records.append(_record(path, f"src/m2m_adapters/{relative}"))
    for name in (
        "method-registry.json",
        "scientific-contract.json",
        "scientific-profile-v3.json",
        "historical-campaign-anchors-v1.json",
        "lineage-policy-v3.json",
    ):
        records.append(_record(_data_path("configs", name), f"configs/{name}"))
    records.append(_record(_data_path("", "requirements-runtime.lock"), "requirements-runtime.lock"))
    records.extend(scientific_schema_records())
    records.sort(key=lambda row: str(row["path"]).encode("utf-8"))
    paths = [str(record["path"]) for record in records]
    if len(paths) != len(set(paths)):
        raise ScientificProfileError("scientific implementation manifest contains a duplicate logical path")
    return records


def build_scientific_implementation_manifest() -> dict[str, object]:
    records = scientific_implementation_records()
    return {
        "schema_version": IMPLEMENTATION_MANIFEST_CONTRACT,
        "framing_algorithm": _FRAME_DESCRIPTION,
        "scientific_implementation_sha256": _frame(records, prefix=_FRAME_PREFIX),
        "files": records,
    }


def scientific_implementation_sha256() -> str:
    return str(build_scientific_implementation_manifest()["scientific_implementation_sha256"])


def identity_digests() -> dict[str, str]:
    return {
        "scientific_profile_sha256": scientific_profile_sha256(),
        "method_registry_sha256": method_registry_sha256(),
        "requirement_registry_sha256": requirement_registry_sha256(),
        "scientific_schema_set_sha256": scientific_schema_set_sha256(),
        "scientific_implementation_sha256": scientific_implementation_sha256(),
    }


__all__ = [
    "ACTIVE_METHOD_ORDER",
    "ADAPTER_SEMANTIC_VERSION",
    "CAMPAIGN_CONTRACT",
    "CAMPAIGN_LINEAGE_CONTRACT",
    "COVERAGE_CONTRACT",
    "DCP_EVIDENCE_CONTRACT",
    "EXCLUDED_METHODS",
    "IMPLEMENTATION_MANIFEST_CONTRACT",
    "LOSS_CONTRACT",
    "MAPPING_CONTRACT",
    "METHOD_REGISTRY_CONTRACT",
    "PACKAGE_VERSION",
    "REQUIREMENT_STATUS_CONTRACT",
    "RUN_CONTRACT",
    "RUN_LINEAGE_CONTRACT",
    "SCIENTIFIC_CONTRACT",
    "SCIENTIFIC_PROFILE_CONTRACT",
    "SCIENTIFIC_PROFILE_ID",
    "SOURCE_TRANSFORMATION_CONTRACT",
    "STRUCTURED_FAILURE_CONTRACT",
    "TRANSFORMATION_CONTRACT",
    "build_scientific_implementation_manifest",
    "identity_digests",
    "load_scientific_profile",
    "method_registry_sha256",
    "requirement_registry_sha256",
    "scientific_implementation_sha256",
    "scientific_profile_sha256",
    "scientific_schema_records",
    "scientific_schema_set_sha256",
]
