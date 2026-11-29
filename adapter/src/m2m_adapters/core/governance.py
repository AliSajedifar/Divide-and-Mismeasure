"""Builders and validators for loss-aware Adapter governance artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import socket
import sys
from ..resources import DATA
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache
from itertools import pairwise
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker  # type: ignore[import-untyped]

from .contracts import (
    BASE_SCHEMA_SHA256,
    CATALOG_CONTRACT,
    EXPORT_GATE,
    EXTENSION_SCHEMA_SHA256,
    PARSER_GATE,
    PROFILE_ID,
    SUBJECT_CONTRACT,
    EntityRecord,
    MethodSpec,
    SubjectContract,
    Terminal,
)
from .profile import (
    CAMPAIGN_CONTRACT,
    CAMPAIGN_LINEAGE_CONTRACT,
    COVERAGE_CONTRACT,
    DCP_EVIDENCE_CONTRACT,
    LOSS_CONTRACT,
    MAPPING_CONTRACT,
    METHOD_REGISTRY_CONTRACT,
    PACKAGE_VERSION,
    REQUIREMENT_STATUS_CONTRACT,
    RUN_CONTRACT,
    RUN_LINEAGE_CONTRACT,
    SCIENTIFIC_PROFILE_ID,
    SOURCE_TRANSFORMATION_CONTRACT,
    STRUCTURED_FAILURE_CONTRACT,
    TRANSFORMATION_CONTRACT,
)
from .profile import (
    identity_digests as current_identity_digests,
)
from .serialization import canonical_json_bytes, read_jsonl, utf8_sort_key, write_json

_CURRENT_IDENTITY_DIGEST_FIELDS = (
    "scientific_profile_sha256",
    "method_registry_sha256",
    "requirement_registry_sha256",
    "scientific_schema_set_sha256",
    "scientific_implementation_sha256",
)
_CURRENT_PARSER_IDENTITY_FIELDS = (
    "export_id",
    "catalog_contract",
    "subject_contract",
    "profile_id",
    "parser_gate",
    "export_gate",
    "primary_repetition",
    "canonical_sha256",
    "extension_sha256",
    "base_schema_sha256",
    "extension_schema_sha256",
)

UNVERSIONED_SCHEMA_BY_ARTIFACT: dict[str, str] = {
    "data.json": "data-centric-data.schema.json",
    "hierdec-input.json": "hierdec-input.schema.json",
    "typeData.json": "monoembed-type-data.schema.json",
}
VERSIONED_SCHEMA_BY_ARTIFACT: dict[tuple[str, str], str] = {
    (
        "adapted-runner-contract.json",
        "magnet-parser-frdg-runner-contract-v3",
    ): "adapted-runner-contract-v3.schema.json",
    (
        "adapted-runner-contract.json",
        "magnet-parser-frdg-runner-contract-v1",
    ): "adapted-runner-contract.schema.json",
    ("adapter-loss-ledger.json", "m2m-adapter-loss-ledger-v1"): "adapter-loss-ledger.schema.json",
    ("adapter-loss-ledger.json", "m2m-adapter-loss-ledger-v2"): "adapter-loss-ledger-v2.schema.json",
    ("adapter-loss-ledger.json", LOSS_CONTRACT): "adapter-loss-ledger-v3.schema.json",
    ("campaign-lineage.json", "m2m-campaign-lineage-v1"): "campaign-lineage.schema.json",
    ("campaign-lineage.json", CAMPAIGN_LINEAGE_CONTRACT): "campaign-lineage-v3.schema.json",
    ("campaign-summary.json", "m2m-campaign-summary-v1"): "campaign-summary.schema.json",
    ("campaign-summary.json", "m2m-campaign-summary-v2"): "campaign-summary-v2.schema.json",
    ("campaign-summary.json", CAMPAIGN_CONTRACT): "campaign-summary-v3.schema.json",
    ("coverage-summary.json", "m2m-coverage-summary-v1"): "coverage-summary.schema.json",
    ("coverage-summary.json", "m2m-coverage-summary-v2"): "coverage-summary-v2.schema.json",
    ("coverage-summary.json", COVERAGE_CONTRACT): "coverage-summary-v3.schema.json",
    ("entity-order-manifest.json", "m2m-entity-order-manifest-v1"): "entity-order-manifest.schema.json",
    ("execution-record.json", "m2m-execution-record-v1"): "execution-record.schema.json",
    ("dcp-evidence-inventory.json", "m2m-dcp-evidence-inventory-v1"): "dcp-evidence-inventory.schema.json",
    ("dcp-evidence-inventory.json", DCP_EVIDENCE_CONTRACT): "dcp-evidence-inventory-v3.schema.json",
    ("method-registry.json", "m2m-seven-method-registry-v1"): "method-registry.schema.json",
    ("method-registry.json", "m2m-seven-method-registry-v2"): "method-registry-v2.schema.json",
    ("method-registry.json", METHOD_REGISTRY_CONTRACT): "method-registry-v3.schema.json",
    (
        "native-alias-collision-ledger.json",
        "m2m-native-alias-collision-ledger-v1",
    ): "native-alias-collision-ledger.schema.json",
    (
        "parser-native-mapping-ledger.json",
        "m2m-parser-native-mapping-ledger-v1",
    ): "parser-native-mapping-ledger.schema.json",
    (
        "parser-native-mapping-ledger.json",
        "m2m-parser-native-mapping-ledger-v2",
    ): "parser-native-mapping-ledger-v2.schema.json",
    ("parser-native-mapping-ledger.json", MAPPING_CONTRACT): "parser-native-mapping-ledger-v3.schema.json",
    ("requirement-status.json", REQUIREMENT_STATUS_CONTRACT): "requirement-status-v3.schema.json",
    ("run-lineage.json", "m2m-run-lineage-v1"): "run-lineage.schema.json",
    ("run-lineage.json", RUN_LINEAGE_CONTRACT): "run-lineage-v3.schema.json",
    ("run-manifest.json", "m2m-run-manifest-v1"): "run-manifest.schema.json",
    ("run-manifest.json", "m2m-run-manifest-v2"): "run-manifest-v2.schema.json",
    ("run-manifest.json", RUN_CONTRACT): "run-manifest-v3.schema.json",
    ("source-view-manifest.json", "m2m-source-view-manifest-v1"): "source-view-manifest.schema.json",
    (
        "source-transformation-evidence.json",
        "m2m-source-transformation-evidence-v1",
    ): "source-transformation-evidence.schema.json",
    (
        "source-transformation-evidence.json",
        "m2m-source-transformation-evidence-v2",
    ): "source-transformation-evidence-v2.schema.json",
    (
        "source-transformation-evidence.json",
        SOURCE_TRANSFORMATION_CONTRACT,
    ): "source-transformation-evidence-v3.schema.json",
    ("structured-failure.json", "m2m-structured-failure-v1"): "structured-failure.schema.json",
    ("structured-failure.json", STRUCTURED_FAILURE_CONTRACT): "structured-failure-v3.schema.json",
    ("transformation-manifest.json", "m2m-transformation-manifest-v1"): "transformation-manifest.schema.json",
    ("transformation-manifest.json", TRANSFORMATION_CONTRACT): "transformation-manifest-v3.schema.json",
    ("lexical-provenance.json", "m2m-matrix-lexical-provenance-v1"): "matrix-lexical-provenance.schema.json",
    ("vocabulary-manifest.json", "m2m-vocabulary-manifest-v1"): "vocabulary-manifest.schema.json",
}
VERSIONED_ARTIFACT_NAMES = frozenset(filename for filename, _ in VERSIONED_SCHEMA_BY_ARTIFACT)
JSONL_SCHEMA_BY_ARTIFACT: dict[str, str] = {
    "method-documents.jsonl": "method-document.schema.json",
}
COMMON_GOVERNANCE_FILES = (
    "run-manifest.json",
    "execution-record.json",
    "entity-order-manifest.json",
    "parser-native-mapping-ledger.json",
    "adapter-loss-ledger.json",
    "coverage-summary.json",
    "transformation-manifest.json",
)
SCIENTIFIC_GOVERNANCE_FILES = tuple(name for name in COMMON_GOVERNANCE_FILES if name != "execution-record.json")
EMITTED_TERMINALS = {
    Terminal.EMITTED_VALIDATED_INPUT.value,
    Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT.value,
}
SEVERITY_ORDER = {
    "S0_NONE": 0,
    "S1_LOW": 1,
    "S2_MEDIUM": 2,
    "S3_HIGH": 3,
    "S4_CRITICAL": 4,
}
LOSS_SCOPES = {
    "PARSER_TO_TREATMENT_PROJECTION",
    "NATIVE_CONDITION_FIDELITY_GAP",
}
SCIENTIFIC_CLAIM_FIELDS = (
    "claim_level",
    "claim_evidence_basis",
    "claim_reason",
    "projection_loss_max",
    "projection_loss_evidence_basis",
    "projection_loss_reason",
    "native_condition_gap_max",
    "native_condition_gap_evidence_basis",
    "native_condition_gap_reason",
    "native_parity_status",
    "native_parity_evidence_basis",
    "native_parity_reason",
    "adapter_entity_coverage",
    "adapter_entity_coverage_numerator",
    "adapter_entity_coverage_denominator",
    "adapter_entity_coverage_evidence_basis",
    "adapter_entity_coverage_reason",
    "adapter_entity_coverage_null_reason",
    "native_entity_parity",
    "native_entity_parity_evidence_basis",
    "native_entity_parity_reason",
)
_CURRENT_V2_TREATMENT_POLICIES: dict[tuple[str, str], dict[str, str]] = {
    ("RLDEC-ADAPTER-V1", "RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1"): {
        "method": "rldec",
        "claim_level": "PARSER_ADAPTED",
        "native_gap": "S3_HIGH",
        "native_gap_basis": "NATIVE_PARITY_UNVERIFIED",
    },
    ("MO2OM-ADAPTER-V1", "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2"): {
        "method": "mo2om",
        "claim_level": "PARSER_ADAPTED",
        "native_gap": "S3_HIGH",
        "native_gap_basis": "NATIVE_PARITY_UNVERIFIED",
    },
    ("MSEXTRACTOR-ADAPTER-V1", "MSEX_CURR_CLASS_PARSER_ADAPTED_V1"): {
        "method": "msextractor",
        "claim_level": "PARSER_ADAPTED",
        "native_gap": "S3_HIGH",
        "native_gap_basis": "NATIVE_PARITY_UNVERIFIED",
    },
    ("HIERDEC-ADAPTER-V1", "HIERDEC_CURR_STATIC_CLASS_PARSER_ADAPTED_V1"): {
        "method": "hierdec",
        "claim_level": "PARSER_ADAPTED",
        "native_gap": "S3_HIGH",
        "native_gap_basis": "NATIVE_PARITY_UNVERIFIED",
    },
    ("MAGNET-FRDG-ADAPTER-V1", "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1"): {
        "method": "magnet",
        "claim_level": "PARSER_ADAPTED_ABLATION",
        "native_gap": "S4_CRITICAL",
        "native_gap_basis": "STRUCTURALLY_IMPLIED",
    },
    (
        "DCP-EXPLICIT-ORM-ADAPTER-V1",
        "DCP_PARSER_EXPLICIT_ORM_TABLE_DOCUMENT_RELATIONSHIP_LOSS_FEASIBILITY_V1",
    ): {
        "method": "data-centric",
        "claim_level": "PARSER_ADAPTED_FEASIBILITY",
        "native_gap": "S4_CRITICAL",
        "native_gap_basis": "STRUCTURALLY_IMPLIED",
    },
    ("MONOEMBED-ADAPTER-V1", "MONOEMBED_340K_AP_PARSERDOC_ADAPTED_V1"): {
        "method": "monoembed",
        "claim_level": "PARSER_ADAPTED",
        "native_gap": "S3_HIGH",
        "native_gap_basis": "NATIVE_PARITY_UNVERIFIED",
    },
}
_ARCHIVAL_V1_TREATMENT_POLICIES: dict[tuple[str, str], tuple[str, str]] = {
    ("RLDEC-ADAPTER-V1", "RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1"): ("rldec", "1.0.0"),
    ("MO2OM-ADAPTER-V1", "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V1"): ("mo2om", "1.0.2"),
    ("MSEXTRACTOR-ADAPTER-V1", "MSEX_CURR_CLASS_PARSER_ADAPTED_V1"): ("msextractor", "1.0.0"),
    ("HIERDEC-ADAPTER-V1", "HIERDEC_CURR_STATIC_CLASS_PARSER_ADAPTED_V1"): ("hierdec", "1.0.0"),
    ("MAGNET-FRDG-ADAPTER-V1", "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1"): ("magnet", "1.0.0"),
    (
        "DCP-EXPLICIT-ORM-ADAPTER-V1",
        "DCP_PARSER_EXPLICIT_ORM_TABLE_DOCUMENT_RELATIONSHIP_LOSS_FEASIBILITY_V1",
    ): ("data-centric", "1.0.0"),
    ("MONOEMBED-ADAPTER-V1", "MONOEMBED_340K_AP_PARSERDOC_ADAPTED_V1"): ("monoembed", "1.0.0"),
}
_ARCHIVAL_V2_ADAPTER_VERSION = "1.1.0"
_CURRENT_ADAPTER_VERSION = "1.2.0"
_REQUIRED_EMITTED_LOSS_PAIRS: dict[str, frozenset[tuple[str, str]]] = {
    "rldec": frozenset(
        {
            ("RL-C02", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-C03", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-C05", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-P06", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-C16-INVOCATION-CARRIER", "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED"),
            ("RL-C16-STRUCTURAL-CARRIER", "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED"),
            ("RL-C18", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-C20", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-C22", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("RL-C23", "HIGH_DOCUMENT_FREQUENCY_FEATURE_FILTER"),
            ("RL-P24", "CONTROLLED_REQUIREMENT_PRESERVED"),
        }
    ),
    "mo2om": frozenset(
        {
            ("MO2OM-OMITTED-DECLARATION-KINDS", "NATIVE_DECLARATION_KIND_EXCLUDED"),
            ("MO2OM-GOVERNED-COMBINED-SOURCE", "PACKAGE_DECLARATION_REMOVAL"),
            ("MO2OM-NATIVE-ALIAS-BIJECTION", "DUPLICATE_COLLISION"),
        }
    ),
    "msextractor": frozenset(
        {
            ("MSE-C02", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-C03", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-C05", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-P07", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-C13", "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED"),
            ("MSE-C16", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-C18", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-C19", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("MSE-CURRENT-PUBLIC-INTERFACE", "CURRENT_VERSUS_PAPER_PUBLIC_INTERFACE_BEHAVIOR"),
        }
    ),
    "hierdec": frozenset(
        {
            ("HD-01", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("HD-02", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("HD-06", "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED"),
            ("HD-09", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("HD-12", "CONTROLLED_REQUIREMENT_PRESERVED"),
            ("HD-16", "DYNAMIC_MODALITY_ABSENT"),
        }
    ),
    "magnet": frozenset(
        {
            ("MAGNET-ENDPOINT-REJECTION-WEAK", "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED"),
            ("MAGNET-ENDPOINT-REJECTION-UNIVERSE", "TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE"),
            ("MAGNET-INITIALIZER-EXCLUSION", "IMPLICIT_METHOD_INITIALIZER_EXCLUDED"),
            ("MAGNET-DIRECTION-MULTIPLICITY-COLLAPSE", "DIRECTION_AND_MULTIPLICITY_COLLAPSE"),
            ("MAGNET-IMPLICIT-CHAIN-ABSENCE", "IMPLICIT_CONSTRUCTOR_CHAIN_EVIDENCE_ABSENT"),
            ("MAGNET-SELF-OCCURRENCE-POLICY", "SELF_OCCURRENCE_COLLAPSE"),
            ("MAGNET-DOCUMENT-NATIVE-EMBEDDING-PARITY", "DOCUMENT_NATIVE_EMBEDDING_PARITY_UNVERIFIED"),
        }
    ),
    "data-centric": frozenset(
        {
            ("DCP-ORM-DEFAULTS", "ORM_DEFAULTS_SUPPRESSED"),
            ("DCP-DATABASE-RELATIONSHIPS", "DATABASE_RELATIONSHIP_SEMANTICS_LOSS"),
            ("DCP-UNMAPPED-DATABASE-OBJECTS", "UNMAPPED_DATABASE_OBJECTS_UNKNOWN"),
            ("DCP-DATABASE-AUTHORITY", "DATABASE_AUTHORITY_AND_COMPLETENESS_UNVERIFIED"),
        }
    ),
    "monoembed": frozenset(
        {
            ("ME-R01", "ANONYMOUS_OR_QUALIFIED_NAME_NULL_TYPE_EXCLUDED"),
            ("ME-R02", "COMPOSITE_IDENTITY_COLLISION"),
            ("ME-R03", "TYPE_DOCUMENT_SLICE_LOSS"),
            ("ME-R08", "TYPE_DOCUMENT_ORDER_LOSS"),
            ("ME-R10", "SENTINEL_SERVICE_NAME_CONVENTION"),
            ("ME-R11", "TOKENIZER_AND_EMBEDDING_PARITY_UNVERIFIED"),
        }
    ),
}
_CHECKSUM_CONTROL_FILES = frozenset({"checksums.sha256", "package-checksums.sha256"})
_EVIDENCE_BASIS_PRIORITY = {
    "MEASURED": 0,
    "STRUCTURALLY_IMPLIED": 1,
    "NATIVE_PARITY_UNVERIFIED": 2,
    "SAMPLE_NOT_EXERCISED": 3,
    "UNKNOWN": 4,
}
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_OPAQUE_SCIENTIFIC_TEXT_FIELDS = {
    "canonical_utf8_text",
    "content",
    "document",
    "exact_source_slice",
    "native_location",
    "native_pointer",
    "entity_source_pointer",
    "annotation_source_pointer",
    "member_source_pointer",
    "target_source_pointer",
    "native_target",
    "native_targets",
    "raw_text",
    "source_slice",
    "source_pointer",
    "text",
}


def repository_root() -> Path:
    """Return the source-checkout root used for schema resolution."""

    return DATA


def schema_directory(schema_dir: str | os.PathLike[str] | None = None) -> Path:
    if schema_dir is not None:
        directory = Path(schema_dir).resolve()
        if not directory.is_dir():
            raise FileNotFoundError(f"schema directory does not exist: {directory}")
        return directory
    return DATA / "schemas"


@lru_cache(maxsize=64)
def _load_schema_cached(path_text: str, raw: bytes) -> dict[str, Any]:
    path = Path(path_text)
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"schema must not contain a UTF-8 BOM: {path}")
    schema = json.loads(raw.decode("utf-8"))
    if not isinstance(schema, dict):
        raise ValueError(f"JSON Schema root must be an object: {path}")
    Draft202012Validator.check_schema(schema)
    return schema


def load_schema(
    schema_name: str,
    *,
    schema_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Load and meta-validate a repository schema by basename."""

    if Path(schema_name).name != schema_name:
        raise ValueError(f"schema_name must be a basename, got {schema_name!r}")
    path = schema_directory(schema_dir) / schema_name
    if not path.is_file():
        raise FileNotFoundError(f"schema does not exist: {path}")
    return deepcopy(_load_schema_cached(str(path), path.read_bytes()))


def validate_all_schemas(
    *,
    schema_dir: str | os.PathLike[str] | None = None,
) -> tuple[str, ...]:
    """Meta-validate every repository ``*.schema.json`` against Draft 2020-12."""

    directory = schema_directory(schema_dir)
    validated: list[str] = []
    for path in sorted(directory.glob("*.schema.json"), key=lambda item: utf8_sort_key(item.name)):
        _load_schema_cached(str(path), path.read_bytes())
        validated.append(path.name)
    return tuple(validated)


def validate_document(
    document: Any,
    schema_name: str,
    *,
    schema_dir: str | os.PathLike[str] | None = None,
    scientific: bool = False,
) -> None:
    """Validate a Python value against a Draft 2020-12 schema."""

    schema = load_schema(schema_name, schema_dir=schema_dir)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(document), key=lambda error: tuple(str(part) for part in error.path))
    if errors:
        details = "; ".join(f"/{'/'.join(str(part) for part in error.path)}: {error.message}" for error in errors[:10])
        raise ValueError(f"{schema_name} validation failed: {details}")
    if scientific:
        assert_no_absolute_paths(document)


validate_schema_document = validate_document


def _load_json_bytes(path: Path) -> tuple[Any, bytes]:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"JSON must not contain a UTF-8 BOM: {path}")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid UTF-8 JSON: {path}") from error
    return document, raw


def _schema_for_artifact(
    filename: str,
    document: Any,
    *,
    explicit_schema_name: str | None = None,
) -> str:
    """Resolve an artifact schema without guessing across contract versions."""

    if filename in VERSIONED_ARTIFACT_NAMES:
        if not isinstance(document, Mapping):
            raise ValueError(f"versioned artifact {filename} must contain a JSON object")
        version_field = "registry_version" if filename == "method-registry.json" else "schema_version"
        schema_version = document.get(version_field)
        if not isinstance(schema_version, str) or not schema_version:
            raise ValueError(f"versioned artifact {filename} requires a non-empty string {version_field}")
        resolved = VERSIONED_SCHEMA_BY_ARTIFACT.get((filename, schema_version))
        if resolved is None:
            raise ValueError(f"unknown {version_field} {schema_version!r} for {filename}")
        if explicit_schema_name is not None and explicit_schema_name != resolved:
            raise ValueError(
                f"explicit schema {explicit_schema_name!r} does not match "
                f"schema_version {schema_version!r} for {filename}"
            )
        return resolved

    resolved = UNVERSIONED_SCHEMA_BY_ARTIFACT.get(filename)
    if resolved is not None:
        if explicit_schema_name is not None and explicit_schema_name != resolved:
            raise ValueError(f"explicit schema {explicit_schema_name!r} does not match fixed schema for {filename}")
        return resolved
    if explicit_schema_name is not None:
        return explicit_schema_name
    raise ValueError(f"no schema is registered for {filename}")


def validate_json_file(
    path: str | os.PathLike[str],
    schema_name: str | None = None,
    *,
    schema_dir: str | os.PathLike[str] | None = None,
    scientific: bool = False,
    require_canonical: bool = True,
) -> Any:
    """Load, optionally canonical-byte-check, and schema-validate one JSON file."""

    file_path = Path(path)
    document, raw = _load_json_bytes(file_path)
    resolved_schema = _schema_for_artifact(file_path.name, document, explicit_schema_name=schema_name)
    validate_document(document, resolved_schema, schema_dir=schema_dir, scientific=scientific)
    if require_canonical and raw != canonical_json_bytes(document):
        raise ValueError(f"JSON is not in the canonical serialization profile: {file_path}")
    return document


def validate_jsonl_file(
    path: str | os.PathLike[str],
    schema_name: str,
    *,
    schema_dir: str | os.PathLike[str] | None = None,
    scientific: bool = True,
) -> int:
    """Validate each nonblank record in a canonical JSONL file."""

    file_path = Path(path)
    raw = file_path.read_bytes()
    if not raw.endswith(b"\n") or raw.endswith(b"\n\n"):
        raise ValueError(f"JSONL must have exactly one final LF: {file_path}")
    count = 0
    for record in read_jsonl(file_path):
        validate_document(record, schema_name, schema_dir=schema_dir, scientific=scientific)
        count += 1
    canonical_lines = [canonical_json_bytes(record) for record in read_jsonl(file_path)]
    expected = b"".join(canonical_lines) if canonical_lines else b"\n"
    if raw != expected:
        raise ValueError(f"JSONL is not in the canonical serialization profile: {file_path}")
    return count


def _looks_absolute_local_path(value: str) -> bool:
    if value.lower().startswith("file://"):
        return True
    return PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute()


def assert_no_absolute_paths(
    value: Any,
    *,
    location: str = "$",
    field_name: str | None = None,
) -> None:
    """Reject absolute local path strings recursively in scientific metadata."""

    if isinstance(value, str):
        # Exact source/document text is scientific payload, not local package
        # metadata.  A hard-coded path inside preserved Java text must remain
        # byte-faithful and must not be mistaken for an invocation-path leak.
        if field_name in _OPAQUE_SCIENTIFIC_TEXT_FIELDS:
            return
        if _looks_absolute_local_path(value):
            raise ValueError(f"absolute local path is prohibited in scientific artifact at {location}: {value}")
        return
    if isinstance(value, Mapping):
        for key, child in value.items():
            assert_no_absolute_paths(child, location=f"{location}.{key}", field_name=str(key))
        return
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray, str)):
        for index, child in enumerate(value):
            assert_no_absolute_paths(child, location=f"{location}[{index}]", field_name=field_name)


def relative_artifact_path(value: str | os.PathLike[str]) -> str:
    """Normalize and validate a package-relative forward-slash path."""

    raw = os.fspath(value)
    if not raw or _looks_absolute_local_path(raw):
        raise ValueError(f"artifact path must be relative: {raw!r}")
    normalized = raw.replace("\\", "/")
    path = PurePosixPath(normalized)
    if normalized.startswith("/") or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError(f"unsafe artifact path: {raw!r}")
    return path.as_posix()


def _terminal_value(terminal: Terminal | str) -> str:
    return terminal.value if isinstance(terminal, Terminal) else str(terminal)


def _require_sha256(value: str, field: str) -> str:
    if not _SHA256_PATTERN.fullmatch(value):
        raise ValueError(f"{field} must be a lower-case SHA-256 digest")
    return value


def deterministic_run_id(
    *,
    adapter_id: str,
    adapter_version: str,
    treatment_id: str,
    subject_id: str,
    repository_identity: str,
    repository_revision: str,
    repository_tree: str,
    canonical_sha256: str,
    extension_sha256: str,
    configuration: Mapping[str, Any],
    contract_version: str = "m2m-run-manifest-v1",
    scientific_profile_id: str | None = None,
    scientific_profile_sha256: str | None = None,
    method: str | None = None,
    treatment_version: str | None = None,
    parser_identity: Mapping[str, Any] | None = None,
    identity_digests: Mapping[str, str] | None = None,
) -> str:
    """Derive a run ID only from frozen scientific identity and configuration."""

    assert_no_absolute_paths(configuration, location="$.configuration")
    payload = {
        "adapter_id": adapter_id,
        "adapter_version": adapter_version,
        "canonical_sha256": _require_sha256(canonical_sha256, "canonical_sha256"),
        "configuration": dict(configuration),
        "extension_sha256": _require_sha256(extension_sha256, "extension_sha256"),
        "repository_identity": repository_identity,
        "repository_revision": repository_revision,
        "repository_tree": repository_tree,
        "subject_id": subject_id,
        "treatment_id": treatment_id,
    }
    if contract_version in {"m2m-run-manifest-v2", RUN_CONTRACT}:
        payload["contract_version"] = contract_version
    elif contract_version != "m2m-run-manifest-v1":
        raise ValueError(f"unknown run contract version: {contract_version}")
    if contract_version == RUN_CONTRACT:
        if not scientific_profile_id or scientific_profile_sha256 is None:
            raise ValueError("current run identity requires scientific profile ID and digest")
        if not method or not treatment_version or parser_identity is None or identity_digests is None:
            raise ValueError("current run identity requires method, treatment version, Parser identity, and digests")
        parser_fields = tuple(parser_identity)
        from .selected import PROVENANCE_CONTRACT

        selected = parser_identity.get("provenance_contract") == PROVENANCE_CONTRACT
        if not selected and set(parser_fields) != set(_CURRENT_PARSER_IDENTITY_FIELDS):
            raise ValueError("current run Parser identity fields are not exact")
        if selected:
            validate_document(dict(parser_identity), "r10-selected-parser-provenance-v2.schema.json", scientific=True)
        digest_fields = tuple(identity_digests)
        if set(digest_fields) != set(_CURRENT_IDENTITY_DIGEST_FIELDS):
            raise ValueError("current run identity digest fields are not exact")
        assert_no_absolute_paths(parser_identity, location="$.parser_identity")
        payload["scientific_profile_id"] = scientific_profile_id
        payload["scientific_profile_sha256"] = _require_sha256(
            scientific_profile_sha256,
            "scientific_profile_sha256",
        )
        if identity_digests["scientific_profile_sha256"] != scientific_profile_sha256:
            raise ValueError("scientific profile digest disagrees with the identity bundle")
        payload["method"] = method
        payload["treatment_version"] = treatment_version
        payload["parser_identity"] = deepcopy(dict(parser_identity))
        for field in _CURRENT_IDENTITY_DIGEST_FIELDS[1:]:
            payload[field] = _require_sha256(str(identity_digests[field]), field)
    elif scientific_profile_id is not None or scientific_profile_sha256 is not None:
        raise ValueError("scientific profile identity is valid only for a v3 run")
    elif any(value is not None for value in (method, treatment_version, parser_identity, identity_digests)):
        raise ValueError("current-only identity fields are valid only for a v3 run")
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def deterministic_run_id_from_manifest(manifest: Mapping[str, Any]) -> str:
    contract_version = manifest.get("schema_version")
    if contract_version not in {"m2m-run-manifest-v1", "m2m-run-manifest-v2", RUN_CONTRACT}:
        raise ValueError(f"unknown run contract version: {contract_version!r}")
    subject = manifest["subject"]
    parser = manifest["parser"]
    return deterministic_run_id(
        adapter_id=str(manifest["adapter_id"]),
        adapter_version=str(manifest["adapter_version"]),
        treatment_id=str(manifest["treatment_id"]),
        subject_id=str(subject["subject_id"]),
        repository_identity=str(subject["repository_identity"]),
        repository_revision=str(subject["repository_revision"]),
        repository_tree=str(subject["repository_tree"]),
        canonical_sha256=str(parser["canonical_sha256"]),
        extension_sha256=str(parser["extension_sha256"]),
        configuration=manifest["configuration"],
        contract_version=str(contract_version),
        scientific_profile_id=(str(manifest["scientific_profile_id"]) if contract_version == RUN_CONTRACT else None),
        scientific_profile_sha256=(
            str(manifest["scientific_profile_sha256"]) if contract_version == RUN_CONTRACT else None
        ),
        method=str(manifest["method"]) if contract_version == RUN_CONTRACT else None,
        treatment_version=(str(manifest["treatment_version"]) if contract_version == RUN_CONTRACT else None),
        parser_identity=(parser if contract_version == RUN_CONTRACT else None),
        identity_digests=(
            {field: str(manifest[field]) for field in _CURRENT_IDENTITY_DIGEST_FIELDS}
            if contract_version == RUN_CONTRACT
            else None
        ),
    )


def _subject_mapping(subject: SubjectContract | Mapping[str, Any]) -> Mapping[str, Any]:
    return subject.manifest if isinstance(subject, SubjectContract) else subject


def parser_identity_from_subject(subject: SubjectContract | Mapping[str, Any]) -> dict[str, Any]:
    """Return the exact frozen Parser export/profile identity for one subject."""

    manifest = _subject_mapping(subject)
    if "selected_parser_identity" in manifest:
        selected_identity = deepcopy(dict(manifest["selected_parser_identity"]))
        validate_document(selected_identity, "r10-selected-parser-provenance-v2.schema.json", scientific=True)
        return selected_identity
    semantic = manifest["semantic"]
    return {
        "base_schema_sha256": BASE_SCHEMA_SHA256,
        "canonical_sha256": _require_sha256(str(semantic["canonical_sha256"]), "canonical_sha256"),
        "catalog_contract": CATALOG_CONTRACT,
        "export_gate": EXPORT_GATE,
        "export_id": "java-ten-subject-validated-parser-v1",
        "extension_schema_sha256": EXTENSION_SCHEMA_SHA256,
        "extension_sha256": _require_sha256(str(semantic["extension_sha256"]), "extension_sha256"),
        "parser_gate": PARSER_GATE,
        "primary_repetition": int(semantic["primary_repetition"]),
        "profile_id": PROFILE_ID,
        "subject_contract": SUBJECT_CONTRACT,
    }


def _method_values(
    spec: MethodSpec | None,
    adapter_id: str | None,
    adapter_version: str | None,
    treatment_id: str | None,
) -> tuple[str, str, str]:
    if spec is not None:
        adapter_id = spec.adapter_id
        adapter_version = spec.adapter_version
        treatment_id = spec.treatment_id
    if not adapter_id or not adapter_version or not treatment_id:
        raise ValueError("adapter_id, adapter_version, and treatment_id are required")
    return adapter_id, adapter_version, treatment_id


def _normalize_scientific_claim(scientific_claim: Mapping[str, Any]) -> dict[str, Any]:
    claim = deepcopy(dict(scientific_claim))
    required = set(SCIENTIFIC_CLAIM_FIELDS)
    missing = sorted(required - set(claim), key=utf8_sort_key)
    extra = sorted(set(claim) - required, key=utf8_sort_key)
    if missing:
        raise ValueError(f"scientific_claim is missing required fields: {', '.join(missing)}")
    if extra:
        raise ValueError(f"scientific_claim contains unknown fields: {', '.join(extra)}")

    numerator = claim["adapter_entity_coverage_numerator"]
    denominator = claim["adapter_entity_coverage_denominator"]
    null_reason = claim["adapter_entity_coverage_null_reason"]
    status = claim["adapter_entity_coverage"]
    if status not in {"FULL", "PARTIAL", "ABSENT"}:
        raise ValueError(f"unknown adapter_entity_coverage: {status!r}")
    if numerator is not None and (not isinstance(numerator, int) or isinstance(numerator, bool) or numerator < 0):
        raise ValueError("adapter_entity_coverage_numerator must be a non-negative integer or null")
    if denominator is not None and (
        not isinstance(denominator, int) or isinstance(denominator, bool) or denominator < 0
    ):
        raise ValueError("adapter_entity_coverage_denominator must be a non-negative integer or null")
    if numerator is None and not (status == "ABSENT" and denominator is None):
        raise ValueError("null Adapter coverage counts require ABSENT coverage with a null denominator")
    if denominator is None:
        if not isinstance(null_reason, str) or not null_reason:
            raise ValueError("adapter_entity_coverage_null_reason is required when the coverage denominator is null")
    else:
        if numerator is None:
            raise ValueError("a known Adapter coverage denominator requires a known numerator")
        if numerator > denominator:
            raise ValueError("adapter entity coverage numerator exceeds denominator")
        if null_reason is not None:
            raise ValueError("adapter_entity_coverage_null_reason must be null when coverage counts are known")
    if status == "FULL" and (denominator is None or numerator == 0 or numerator != denominator):
        raise ValueError("FULL adapter entity coverage requires equal positive known counts")
    if status == "PARTIAL" and (denominator is None or numerator is None or not 0 < numerator <= denominator):
        raise ValueError("PARTIAL adapter entity coverage requires 0 < numerator <= denominator")
    if status == "ABSENT" and numerator not in {0, None}:
        raise ValueError("ABSENT adapter entity coverage requires a zero or not-established numerator")

    if claim["claim_level"] == "NATIVE_EQUIVALENT" and (
        claim["native_parity_status"] != "DEMONSTRATED" or claim["native_entity_parity"] != "DEMONSTRATED"
    ):
        raise ValueError("NATIVE_EQUIVALENT requires demonstrated native condition and entity parity")
    return claim


def build_run_manifest(
    *,
    subject: SubjectContract | Mapping[str, Any],
    configuration: Mapping[str, Any],
    terminal: Terminal | str,
    scientific_artifacts: Iterable[str | os.PathLike[str]],
    limitations: Iterable[str] = (),
    spec: MethodSpec | None = None,
    adapter_id: str | None = None,
    adapter_version: str | None = None,
    treatment_id: str | None = None,
    run_id: str | None = None,
    scientific_claim: Mapping[str, Any] | None = None,
    scientific_profile_id: str | None = None,
    scientific_profile_sha256: str | None = None,
    method: str | None = None,
    treatment_version: str | None = None,
    identity_digests: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Build the schema-valid deterministic run manifest."""

    resolved_adapter_id, resolved_version, resolved_treatment = _method_values(
        spec, adapter_id, adapter_version, treatment_id
    )
    if spec is not None:
        method = spec.key
        treatment_version = spec.treatment_version
    manifest = _subject_mapping(subject)
    subject_block: dict[str, Any] = {
        "display_name": str(manifest["display_name"]),
        "repository_identity": str(manifest["repository_identity"]),
        "repository_revision": str(manifest["repository_revision"]),
        "repository_tree": str(manifest["repository_tree"]),
        "subject_id": str(manifest["subject_id"]),
        "system_kind": str(manifest["system_kind"]),
    }
    parser_block = parser_identity_from_subject(subject)
    configuration_block = deepcopy(dict(configuration))
    if (scientific_profile_id is None) != (scientific_profile_sha256 is None):
        raise ValueError("scientific profile ID and digest must be supplied together")
    contract_version = (
        RUN_CONTRACT
        if scientific_profile_id is not None
        else "m2m-run-manifest-v2"
        if scientific_claim is not None
        else "m2m-run-manifest-v1"
    )
    manifest_parser_block = (
        parser_block
        if contract_version == RUN_CONTRACT
        else {key: value for key, value in parser_block.items() if key != "export_id"}
    )
    expected_run_id = deterministic_run_id(
        adapter_id=resolved_adapter_id,
        adapter_version=resolved_version,
        treatment_id=resolved_treatment,
        subject_id=subject_block["subject_id"],
        repository_identity=subject_block["repository_identity"],
        repository_revision=subject_block["repository_revision"],
        repository_tree=subject_block["repository_tree"],
        canonical_sha256=parser_block["canonical_sha256"],
        extension_sha256=parser_block["extension_sha256"],
        configuration=configuration_block,
        contract_version=contract_version,
        scientific_profile_id=scientific_profile_id,
        scientific_profile_sha256=scientific_profile_sha256,
        method=method,
        treatment_version=treatment_version,
        parser_identity=parser_block if contract_version == RUN_CONTRACT else None,
        identity_digests=identity_digests,
    )
    if run_id is not None and run_id != expected_run_id:
        raise ValueError("supplied run_id does not match the deterministic scientific identity")
    artifact_paths = sorted(
        {relative_artifact_path(path) for path in scientific_artifacts},
        key=utf8_sort_key,
    )
    document: dict[str, Any] = {
        "adapter_id": resolved_adapter_id,
        "adapter_version": resolved_version,
        "configuration": configuration_block,
        "limitations": sorted(set(limitations), key=utf8_sort_key),
        "parser": manifest_parser_block,
        "run_id": expected_run_id,
        "schema_version": contract_version,
        "scientific_artifacts": artifact_paths,
        "subject": subject_block,
        "terminal": _terminal_value(terminal),
        "treatment_id": resolved_treatment,
    }
    if scientific_claim is not None:
        document.update(_normalize_scientific_claim(scientific_claim))
    if contract_version == RUN_CONTRACT:
        if identity_digests is None or method is None or treatment_version is None:
            raise ValueError("current run manifest requires complete method and identity fields")
        document["scientific_profile_id"] = scientific_profile_id
        document["scientific_profile_sha256"] = scientific_profile_sha256
        document["method"] = method
        document["package_version"] = PACKAGE_VERSION
        document["treatment_version"] = treatment_version
        for field in _CURRENT_IDENTITY_DIGEST_FIELDS[1:]:
            document[field] = identity_digests[field]
    schema_name = VERSIONED_SCHEMA_BY_ARTIFACT[("run-manifest.json", contract_version)]
    validate_document(document, schema_name, scientific=True)
    return document


make_run_manifest = build_run_manifest


def _iso_utc(value: datetime | str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        raise ValueError("operational timestamps must be timezone-aware")
    normalized = parsed.astimezone(UTC)
    return normalized.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def build_execution_record(
    *,
    start_utc: datetime | str,
    end_utc: datetime | str,
    input_root: str | os.PathLike[str],
    output_root: str | os.PathLike[str],
    command: Sequence[str],
    process_exit_code: int,
    peak_memory_bytes: int | None = None,
    pid: int | None = None,
    host: str | None = None,
    python_version: str | None = None,
    platform_description: str | None = None,
    notes: Iterable[str] = (),
) -> dict[str, Any]:
    """Build operational metadata; absolute invocation paths are intentional."""

    start_text = _iso_utc(start_utc)
    end_text = _iso_utc(end_utc)
    start = datetime.fromisoformat(start_text.replace("Z", "+00:00"))
    end = datetime.fromisoformat(end_text.replace("Z", "+00:00"))
    duration_millis = int((end - start).total_seconds() * 1000)
    if duration_millis < 0:
        raise ValueError("execution end precedes start")
    if peak_memory_bytes is not None and peak_memory_bytes < 0:
        raise ValueError("peak_memory_bytes must be non-negative or null")
    document: dict[str, Any] = {
        "command": list(command),
        "duration_millis": duration_millis,
        "end_utc": end_text,
        "host": host or socket.gethostname(),
        "input_root": str(Path(input_root).resolve()),
        "output_root": str(Path(output_root).resolve()),
        "peak_memory_bytes": peak_memory_bytes,
        "pid": pid or os.getpid(),
        "platform": platform_description or platform.platform(),
        "process_exit_code": int(process_exit_code),
        "python": python_version or sys.version,
        "schema_version": "m2m-execution-record-v1",
        "start_utc": start_text,
    }
    normalized_notes = sorted(set(notes), key=utf8_sort_key)
    if normalized_notes:
        document["notes"] = normalized_notes
    validate_document(document, "execution-record.schema.json")
    return document


make_execution_record = build_execution_record


def _entity_value(entity: EntityRecord | Mapping[str, Any], name: str) -> Any:
    return getattr(entity, name) if isinstance(entity, EntityRecord) else entity[name]


def build_entity_order_manifest(
    *,
    subject_id: str,
    entity_kind: str,
    entities: Iterable[EntityRecord | Mapping[str, Any]],
    isolated_ids: Iterable[str] = (),
    collision_affected_ids: Iterable[str] = (),
    ordering_rule: Sequence[str] = (
        "path:utf8-bytewise",
        "start_utf8_byte:numeric",
        "semantic_key:utf8-bytewise",
        "canonical_id:utf8-bytewise",
    ),
    preserve_input_order: bool = False,
) -> dict[str, Any]:
    """Create the authoritative entity-axis manifest and contiguous ordinals."""

    isolated = set(isolated_ids)
    collisions = set(collision_affected_ids)
    supplied = list(entities)
    ordered = (
        supplied
        if preserve_input_order
        else sorted(
            supplied,
            key=lambda entity: (
                utf8_sort_key(str(_entity_value(entity, "path"))),
                int(_entity_value(entity, "start_utf8_byte")),
                utf8_sort_key(str(_entity_value(entity, "semantic_key"))),
                utf8_sort_key(str(_entity_value(entity, "canonical_id"))),
            ),
        )
    )
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ordinal, entity in enumerate(ordered):
        canonical_id = str(_entity_value(entity, "canonical_id"))
        if canonical_id in seen:
            raise ValueError(f"duplicate canonical entity ID: {canonical_id}")
        seen.add(canonical_id)
        entries.append(
            {
                "canonical_id": canonical_id,
                "collision_affected": canonical_id in collisions,
                "isolated": canonical_id in isolated,
                "native_alias": str(_entity_value(entity, "native_alias")),
                "ordinal": ordinal,
                "path": relative_artifact_path(str(_entity_value(entity, "path"))),
                "semantic_key": str(_entity_value(entity, "semantic_key")),
                "start_utf8_byte": int(_entity_value(entity, "start_utf8_byte")),
            }
        )
    document = {
        "entity_kind": entity_kind,
        "entries": entries,
        "ordering_rule": list(ordering_rule),
        "schema_version": "m2m-entity-order-manifest-v1",
        "subject_id": subject_id,
    }
    validate_document(document, "entity-order-manifest.schema.json", scientific=True)
    return document


make_entity_order_manifest = build_entity_order_manifest


def build_mapping_entry(
    *,
    mapping_id: str,
    canonical_ids: Sequence[str],
    parser_fact_ids: Iterable[str],
    native_artifact: str,
    native_location: str,
    mapping_status: str,
    evidence_refs: Iterable[str] = (),
    source_spans: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    return {
        "canonical_ids": list(canonical_ids),
        "evidence_refs": sorted(set(evidence_refs), key=utf8_sort_key),
        "mapping_id": mapping_id,
        "mapping_status": mapping_status,
        "native_artifact": relative_artifact_path(native_artifact),
        "native_location": native_location,
        "parser_fact_ids": sorted(set(parser_fact_ids), key=utf8_sort_key),
        "source_spans": [deepcopy(dict(span)) for span in source_spans],
    }


make_mapping_entry = build_mapping_entry


def build_mapping_ledger(
    *,
    adapter_id: str,
    treatment_id: str,
    subject_id: str,
    entries: Iterable[Mapping[str, Any]],
    schema_version: str = "m2m-parser-native-mapping-ledger-v1",
) -> dict[str, Any]:
    normalized = [deepcopy(dict(entry)) for entry in entries]
    if schema_version == MAPPING_CONTRACT:
        for entry in normalized:
            payload = {key: value for key, value in entry.items() if key != "mapping_id"}
            entry["mapping_id"] = f"mapping:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"
    normalized.sort(key=lambda entry: utf8_sort_key(str(entry["mapping_id"])))
    identifiers = [str(entry["mapping_id"]) for entry in normalized]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("mapping_id values must be unique")
    for entry in normalized:
        canonical_ids = entry.get("canonical_ids", [])
        canonical_kinds = entry.get("canonical_kinds")
        if canonical_kinds is not None and len(canonical_kinds) != len(canonical_ids):
            raise ValueError("mapping canonical_kinds must align one-to-one with canonical_ids")
    key = ("parser-native-mapping-ledger.json", schema_version)
    schema_name = VERSIONED_SCHEMA_BY_ARTIFACT.get(key)
    if schema_name is None:
        raise ValueError(f"unknown parser-native mapping ledger schema version: {schema_version}")
    document = {
        "adapter_id": adapter_id,
        "entries": normalized,
        "schema_version": schema_version,
        "subject_id": subject_id,
        "treatment_id": treatment_id,
    }
    if schema_version == MAPPING_CONTRACT:
        document["scientific_profile_id"] = SCIENTIFIC_PROFILE_ID
    validate_document(document, schema_name, scientific=True)
    return document


make_mapping_ledger = build_mapping_ledger


def build_loss_entry(
    *,
    loss_id: str,
    adapter_id: str,
    treatment_id: str,
    subject_id: str,
    native_requirement_id: str,
    scientific_mandatoryity: str,
    operational_mandatoryity: str,
    parser_source_family: str,
    parser_fact_ids: Iterable[str],
    native_target: str,
    mapping_status: str,
    loss_type: str,
    loss_scope: str | None = None,
    severity: str,
    evidence_basis: str,
    affected_count: int | None,
    denominator: int | None,
    null_reason: str | None,
    information_preserved: str,
    information_missing: str,
    method_consequence: str,
    study_consequence: str,
    terminal_decision: Terminal | str,
) -> dict[str, Any]:
    """Build one loss row while preserving unknown values as null, never zero."""

    if affected_count is None or denominator is None:
        if not null_reason:
            raise ValueError("null_reason is required when a loss count or denominator is null")
    elif null_reason is not None:
        raise ValueError("null_reason must be null when affected_count and denominator are known")
    if affected_count is not None and affected_count < 0:
        raise ValueError("affected_count must be non-negative or null")
    if denominator is not None and denominator < 0:
        raise ValueError("denominator must be non-negative or null")
    if severity not in SEVERITY_ORDER:
        raise ValueError(f"unknown severity: {severity}")
    if loss_scope is not None and loss_scope not in LOSS_SCOPES:
        raise ValueError(f"unknown loss_scope: {loss_scope}")
    entry = {
        "adapter_id": adapter_id,
        "affected_count": affected_count,
        "denominator": denominator,
        "evidence_basis": evidence_basis,
        "information_missing": information_missing,
        "information_preserved": information_preserved,
        "loss_id": loss_id,
        "loss_type": loss_type,
        "mapping_status": mapping_status,
        "method_consequence": method_consequence,
        "native_requirement_id": native_requirement_id,
        "native_target": native_target,
        "null_reason": null_reason,
        "operational_mandatoryity": operational_mandatoryity,
        "parser_fact_ids": sorted(set(parser_fact_ids), key=utf8_sort_key),
        "parser_source_family": parser_source_family,
        "scientific_mandatoryity": scientific_mandatoryity,
        "severity": severity,
        "study_consequence": study_consequence,
        "subject_id": subject_id,
        "terminal_decision": _terminal_value(terminal_decision),
        "treatment_id": treatment_id,
    }
    if loss_scope is not None:
        entry["loss_scope"] = loss_scope
    return entry


make_loss_entry = build_loss_entry


def build_loss_ledger(
    entries: Iterable[Mapping[str, Any]],
    *,
    schema_version: str = "m2m-adapter-loss-ledger-v1",
) -> dict[str, Any]:
    normalized = [deepcopy(dict(entry)) for entry in entries]
    if schema_version == LOSS_CONTRACT:
        for entry in normalized:
            payload = {key: value for key, value in entry.items() if key != "loss_id"}
            entry["loss_id"] = f"loss:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"
    normalized.sort(key=lambda entry: utf8_sort_key(str(entry["loss_id"])))
    identifiers = [str(entry["loss_id"]) for entry in normalized]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("loss_id values must be unique")
    for entry in normalized:
        affected = entry.get("affected_count")
        denominator = entry.get("denominator")
        null_reason = entry.get("null_reason")
        if affected is None or denominator is None:
            if not null_reason:
                raise ValueError(f"loss {entry['loss_id']} requires null_reason when a count or denominator is null")
        elif null_reason is not None:
            raise ValueError(f"loss {entry['loss_id']} must use null null_reason when counts are known")
        if (
            schema_version in {"m2m-adapter-loss-ledger-v2", LOSS_CONTRACT}
            and entry.get("loss_scope") not in LOSS_SCOPES
        ):
            raise ValueError(f"loss {entry['loss_id']} requires a recognized loss_scope")
    key = ("adapter-loss-ledger.json", schema_version)
    schema_name = VERSIONED_SCHEMA_BY_ARTIFACT.get(key)
    if schema_name is None:
        raise ValueError(f"unknown adapter loss ledger schema version: {schema_version}")
    document = {"entries": normalized, "schema_version": schema_version}
    if schema_version == LOSS_CONTRACT:
        document["scientific_profile_id"] = SCIENTIFIC_PROFILE_ID
    validate_document(document, schema_name, scientific=True)
    return document


make_loss_ledger = build_loss_ledger


def highest_mandatory_loss_severity(entries: Iterable[Mapping[str, Any]]) -> str:
    severities = [str(entry["severity"]) for entry in entries if entry.get("scientific_mandatoryity") == "MANDATORY"]
    return max(severities, key=lambda severity: SEVERITY_ORDER[severity], default="S0_NONE")


def highest_loss_severity(entries: Iterable[Mapping[str, Any]], *, loss_scope: str) -> str:
    """Return the highest mandatory v2 loss severity within one scientific scope."""

    if loss_scope not in LOSS_SCOPES:
        raise ValueError(f"unknown loss_scope: {loss_scope}")
    severities = [
        str(entry["severity"])
        for entry in entries
        if entry.get("loss_scope") == loss_scope and entry.get("scientific_mandatoryity") == "MANDATORY"
    ]
    return max(severities, key=lambda severity: SEVERITY_ORDER[severity], default="S0_NONE")


def _scoped_loss_maximum(entries: Iterable[Mapping[str, Any]], *, loss_scope: str) -> tuple[str, str]:
    if loss_scope not in LOSS_SCOPES:
        raise ValueError(f"unknown loss_scope: {loss_scope}")
    mandatory = [
        entry
        for entry in entries
        if entry.get("loss_scope") == loss_scope and entry.get("scientific_mandatoryity") == "MANDATORY"
    ]
    if not mandatory:
        return "S0_NONE", "MEASURED"
    severity = max((str(entry["severity"]) for entry in mandatory), key=lambda value: SEVERITY_ORDER[value])
    basis = max(
        (str(entry["evidence_basis"]) for entry in mandatory if entry["severity"] == severity),
        key=lambda value: _EVIDENCE_BASIS_PRIORITY[value],
    )
    return severity, basis


def _validate_coverage_claim_counts(coverage: Mapping[str, Any], claim: Mapping[str, Any]) -> None:
    candidate = int(coverage["parser_candidate_entities"])
    admitted = int(coverage["adapter_admitted_entities"])
    excluded = int(coverage["adapter_excluded_entities"])
    collision_affected = int(coverage["collision_affected_entities"])
    isolated = int(coverage["isolated_entities"])
    if admitted > candidate:
        raise ValueError("coverage adapter_admitted_entities exceeds parser_candidate_entities")
    if excluded != candidate - admitted:
        raise ValueError("coverage adapter_excluded_entities does not reconcile candidate and admitted counts")
    if collision_affected > admitted:
        raise ValueError("coverage collision_affected_entities exceeds adapter_admitted_entities")
    if isolated > admitted:
        raise ValueError("coverage isolated_entities exceeds adapter_admitted_entities")

    numerator = claim["adapter_entity_coverage_numerator"]
    denominator = claim["adapter_entity_coverage_denominator"]
    if numerator is None:
        if denominator is not None or admitted != 0:
            raise ValueError("null Adapter coverage counts require no admitted entities and a null denominator")
    elif numerator != admitted:
        raise ValueError("adapter_entity_coverage_numerator does not match adapter_admitted_entities")
    if denominator is not None and denominator != candidate:
        raise ValueError("adapter_entity_coverage_denominator does not match parser_candidate_entities")

    native_rows = coverage["native_row_expectations"]
    if native_rows is not None and int(native_rows) > admitted:
        raise ValueError("coverage native_row_expectations exceeds adapter_admitted_entities")


def build_coverage_summary(
    *,
    subject_id: str,
    parser_candidate_entities: int,
    adapter_admitted_entities: int,
    collision_affected_entities: int = 0,
    native_row_expectations: int | None = None,
    native_row_expectations_null_reason: str | None = None,
    isolated_entities: int = 0,
    resolution_terminal_counts: Mapping[str, int] | None = None,
    mandatory_requirements: Mapping[str, int] | None = None,
    coverage: Mapping[str, Mapping[str, int]] | None = None,
    partial_coverage_status: str | None = None,
    loss_entries: Iterable[Mapping[str, Any]] = (),
    adapter_excluded_entities: int | None = None,
    scientific_claim: Mapping[str, Any] | None = None,
    requirement_summary: Mapping[str, Any] | None = None,
    terminal: Terminal | str | None = None,
    upstream_scope: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build integer-count coverage without percentage-only or false-zero fields."""

    counts = {
        "parser_candidate_entities": parser_candidate_entities,
        "adapter_admitted_entities": adapter_admitted_entities,
        "collision_affected_entities": collision_affected_entities,
        "isolated_entities": isolated_entities,
    }
    if any(value < 0 for value in counts.values()):
        raise ValueError("coverage counts must be non-negative")
    excluded = (
        parser_candidate_entities - adapter_admitted_entities
        if adapter_excluded_entities is None
        else adapter_excluded_entities
    )
    if excluded < 0:
        raise ValueError("adapter_excluded_entities must be non-negative")
    requirements = dict(mandatory_requirements or {"full": 0, "partial": 0, "absent": 0})
    if set(requirements) != {"full", "partial", "absent"} or any(value < 0 for value in requirements.values()):
        raise ValueError("mandatory_requirements must contain non-negative full/partial/absent counts")
    losses = list(loss_entries)
    if scientific_claim is not None:
        if coverage is not None or partial_coverage_status is not None:
            raise ValueError("v2 coverage cannot contain legacy coverage or partial_coverage_status fields")
        if native_row_expectations is None:
            if not native_row_expectations_null_reason:
                raise ValueError("native_row_expectations_null_reason is required when the expectation is null")
        elif native_row_expectations_null_reason is not None:
            raise ValueError("native_row_expectations_null_reason must be null when the expectation is known")
        claim = _normalize_scientific_claim(scientific_claim)
        projection_max, projection_basis = _scoped_loss_maximum(
            losses,
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        )
        native_gap_max, native_gap_basis = _scoped_loss_maximum(
            losses,
            loss_scope="NATIVE_CONDITION_FIDELITY_GAP",
        )
        if requirement_summary is None:
            if claim["projection_loss_max"] != projection_max:
                raise ValueError("projection_loss_max does not match the projection-scoped loss ledger")
            if claim["projection_loss_evidence_basis"] != projection_basis:
                raise ValueError("projection_loss_evidence_basis does not match the projection-scoped loss ledger")
            if claim["native_condition_gap_max"] != native_gap_max:
                raise ValueError("native_condition_gap_max does not match the native-gap-scoped loss ledger")
            if claim["native_condition_gap_evidence_basis"] != native_gap_basis:
                raise ValueError("native_condition_gap_evidence_basis does not match the native-gap-scoped loss ledger")
        document = {
            "adapter_admitted_entities": adapter_admitted_entities,
            "adapter_excluded_entities": excluded,
            "collision_affected_entities": collision_affected_entities,
            "isolated_entities": isolated_entities,
            "native_row_expectations": native_row_expectations,
            "native_row_expectations_null_reason": native_row_expectations_null_reason,
            "parser_candidate_entities": parser_candidate_entities,
            "resolution_terminal_counts": dict(resolution_terminal_counts or {}),
            "subject_id": subject_id,
            **claim,
        }
        if requirement_summary is None:
            document["mandatory_requirements"] = requirements
            document["schema_version"] = "m2m-coverage-summary-v2"
            schema_name = "coverage-summary-v2.schema.json"
        else:
            if terminal is None:
                raise ValueError("v3 coverage requires a terminal")
            terminal_value = _terminal_value(terminal)
            summary = deepcopy(dict(requirement_summary))
            if summary.get("terminal") != terminal_value:
                raise ValueError("requirement summary terminal does not match coverage terminal")
            if summary.get("projection_loss_max") != claim["projection_loss_max"]:
                raise ValueError("atomic projection-loss maximum does not match the scientific claim")
            if summary.get("native_condition_gap_max") != claim["native_condition_gap_max"]:
                raise ValueError("atomic native-gap maximum does not match the scientific claim")
            document.update(
                {
                    "requirement_summary": summary,
                    "schema_version": COVERAGE_CONTRACT,
                    "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
                    "terminal": terminal_value,
                }
            )
            from .upstream_scope import unavailable_scope

            document["upstream_scope"] = (
                deepcopy(dict(upstream_scope)) if upstream_scope is not None else unavailable_scope()
            )
            schema_name = "coverage-summary-v3.schema.json"
        _validate_coverage_claim_counts(document, claim)
        validate_document(document, schema_name, scientific=True)
        return document

    ratios: dict[str, dict[str, int]]
    if coverage is None:
        ratios = {
            "entity_coverage": {
                "denominator": parser_candidate_entities,
                "numerator": adapter_admitted_entities,
            }
        }
    else:
        ratios = {
            str(name): {"denominator": int(ratio["denominator"]), "numerator": int(ratio["numerator"])}
            for name, ratio in coverage.items()
        }
    for name, ratio in ratios.items():
        if ratio["numerator"] < 0 or ratio["denominator"] < 0:
            raise ValueError(f"coverage ratio must be non-negative: {name}")
        if ratio["numerator"] > ratio["denominator"]:
            raise ValueError(f"coverage numerator exceeds denominator: {name}")
    if partial_coverage_status is None:
        if requirements["absent"]:
            status = "ABSENT_MANDATORY_COVERAGE"
        elif requirements["partial"] or collision_affected_entities or excluded:
            status = "PARTIAL_NATIVE_ENTITY_COVERAGE"
        elif parser_candidate_entities == 0 and native_row_expectations is None:
            status = "NOT_APPLICABLE"
        else:
            status = "FULL_NATIVE_ENTITY_COVERAGE"
    else:
        status = partial_coverage_status
    document = {
        "adapter_admitted_entities": adapter_admitted_entities,
        "adapter_excluded_entities": excluded,
        "collision_affected_entities": collision_affected_entities,
        "coverage": ratios,
        "highest_mandatory_loss_severity": highest_mandatory_loss_severity(losses),
        "isolated_entities": isolated_entities,
        "mandatory_requirements": requirements,
        "native_row_expectations": native_row_expectations,
        "parser_candidate_entities": parser_candidate_entities,
        "partial_coverage_status": status,
        "resolution_terminal_counts": dict(resolution_terminal_counts or {}),
        "schema_version": "m2m-coverage-summary-v1",
        "subject_id": subject_id,
    }
    validate_document(document, "coverage-summary.schema.json", scientific=True)
    return document


make_coverage_summary = build_coverage_summary


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def build_artifact_records(
    staging_dir: str | os.PathLike[str],
    artifacts: Mapping[str, str] | Iterable[str],
    *,
    default_role: str = "NATIVE_ADAPTED_INPUT",
) -> list[dict[str, Any]]:
    """Hash native artifacts after they have been written into staging."""

    root = Path(staging_dir).resolve()
    items: Iterable[tuple[str, str]] = (
        artifacts.items() if isinstance(artifacts, Mapping) else ((path, default_role) for path in artifacts)
    )
    records: list[dict[str, Any]] = []
    for path_value, role in items:
        relative = relative_artifact_path(path_value)
        candidate = (root / Path(*PurePosixPath(relative).parts)).resolve()
        try:
            candidate.relative_to(root)
        except ValueError as error:
            raise ValueError(f"artifact escapes staging directory: {relative}") from error
        if not candidate.is_file() or candidate.is_symlink():
            raise FileNotFoundError(f"declared artifact is not a regular file: {candidate}")
        records.append(
            {
                "bytes": candidate.stat().st_size,
                "path": relative,
                "role": role,
                "sha256": _sha256_file(candidate),
            }
        )
    records.sort(key=lambda record: utf8_sort_key(str(record["path"])))
    paths = [str(record["path"]) for record in records]
    if len(paths) != len(set(paths)):
        raise ValueError("transformation artifact paths must be unique")
    return records


def build_transformation_operation(
    *,
    operation_id: str,
    kind: str,
    input_families: Iterable[str],
    rule: str,
    output: str,
) -> dict[str, Any]:
    return {
        "input_families": sorted(set(input_families), key=utf8_sort_key),
        "kind": kind,
        "operation_id": operation_id,
        "output": output,
        "rule": rule,
    }


make_transformation_operation = build_transformation_operation


def build_transformation_manifest(
    *,
    adapter_id: str,
    treatment_id: str,
    subject_id: str,
    operations: Iterable[Mapping[str, Any]],
    artifacts: Iterable[Mapping[str, Any]] | None = None,
    staging_dir: str | os.PathLike[str] | None = None,
    artifact_paths: Mapping[str, str] | Iterable[str] = (),
    source_materialization: str = "NOT_USED",
    method_native_preprocessing: str = "NOT_PERFORMED",
    schema_version: str = "m2m-transformation-manifest-v1",
) -> dict[str, Any]:
    """Build transformation provenance, hashing artifacts only after native writes."""

    if artifacts is not None and staging_dir is not None:
        raise ValueError("pass artifacts or staging_dir/artifact_paths, not both")
    if artifacts is None:
        artifact_records = build_artifact_records(staging_dir, artifact_paths) if staging_dir is not None else []
    else:
        artifact_records = [deepcopy(dict(record)) for record in artifacts]
        artifact_records.sort(key=lambda record: utf8_sort_key(str(record["path"])))
    operation_records = [deepcopy(dict(operation)) for operation in operations]
    operation_records.sort(key=lambda operation: utf8_sort_key(str(operation["operation_id"])))
    document = {
        "adapter_id": adapter_id,
        "artifacts": artifact_records,
        "method_native_preprocessing": method_native_preprocessing,
        "operations": operation_records,
        "schema_version": schema_version,
        "semantic_reparse": "PROHIBITED_NOT_PERFORMED",
        "source_materialization": source_materialization,
        "subject_id": subject_id,
        "treatment_id": treatment_id,
    }
    if schema_version == TRANSFORMATION_CONTRACT:
        document["scientific_profile_id"] = SCIENTIFIC_PROFILE_ID
    schema_name = VERSIONED_SCHEMA_BY_ARTIFACT.get(("transformation-manifest.json", schema_version))
    if schema_name is None:
        raise ValueError(f"unknown transformation manifest schema version: {schema_version}")
    validate_document(document, schema_name, scientific=True)
    return document


make_transformation_manifest = build_transformation_manifest


def verify_transformation_artifacts(run_dir: str | os.PathLike[str], manifest: Mapping[str, Any]) -> None:
    root = Path(run_dir).resolve()
    for record in manifest["artifacts"]:
        relative = relative_artifact_path(str(record["path"]))
        path = (root / Path(*PurePosixPath(relative).parts)).resolve()
        try:
            path.relative_to(root)
        except ValueError as error:
            raise ValueError(f"transformation artifact escapes run directory: {relative}") from error
        if not path.is_file() or path.is_symlink():
            raise FileNotFoundError(f"transformation artifact is missing: {relative}")
        if path.stat().st_size != int(record["bytes"]) or _sha256_file(path) != record["sha256"]:
            raise ValueError(f"transformation artifact fingerprint mismatch: {relative}")


def build_structured_failure(
    *,
    terminal: Terminal | str,
    code: str,
    adapter_id: str,
    treatment_id: str,
    subject_id: str,
    message: str,
    missing_requirements: Iterable[str] = (),
    evidence: Iterable[str] = (),
) -> dict[str, Any]:
    terminal_value = _terminal_value(terminal)
    if terminal_value in EMITTED_TERMINALS:
        raise ValueError("structured failure cannot use an emitted terminal")
    document = {
        "adapter_id": adapter_id,
        "code": code,
        "evidence": sorted(set(evidence), key=utf8_sort_key),
        "message": message,
        "missing_requirements": sorted(set(missing_requirements), key=utf8_sort_key),
        "schema_version": "m2m-structured-failure-v1",
        "subject_id": subject_id,
        "terminal": terminal_value,
        "treatment_id": treatment_id,
    }
    validate_document(document, "structured-failure.schema.json", scientific=True)
    return document


make_structured_failure = build_structured_failure


def write_governance_document(
    run_dir: str | os.PathLike[str],
    filename: str,
    document: Mapping[str, Any],
    *,
    schema_dir: str | os.PathLike[str] | None = None,
) -> Path:
    schema_name = _schema_for_artifact(filename, document)
    scientific = filename != "execution-record.json"
    validate_document(document, schema_name, schema_dir=schema_dir, scientific=scientific)
    destination = Path(run_dir) / filename
    write_json(destination, document)
    validate_json_file(
        destination,
        schema_dir=schema_dir,
        scientific=scientific,
        require_canonical=True,
    )
    return destination


def write_governance_documents(
    run_dir: str | os.PathLike[str],
    documents: Mapping[str, Mapping[str, Any]],
    *,
    schema_dir: str | os.PathLike[str] | None = None,
) -> list[Path]:
    written: list[Path] = []
    for filename in sorted(documents, key=utf8_sort_key):
        written.append(write_governance_document(run_dir, filename, documents[filename], schema_dir=schema_dir))
    return written


def _validate_versioned_scientific_policy(run_manifest: Mapping[str, Any]) -> str:
    identity = (str(run_manifest["adapter_id"]), str(run_manifest["treatment_id"]))
    policy = _CURRENT_V2_TREATMENT_POLICIES.get(identity)
    if policy is None:
        raise ValueError(f"v2 run uses an unrecognized current Adapter/treatment identity: {identity!r}")
    contract_version = str(run_manifest["schema_version"])
    expected_version = (
        _ARCHIVAL_V2_ADAPTER_VERSION if contract_version == "m2m-run-manifest-v2" else _CURRENT_ADAPTER_VERSION
    )
    if run_manifest["adapter_version"] != expected_version:
        raise ValueError(f"{contract_version} adapter_version must be exactly {expected_version}")

    method = policy["method"]
    terminal = str(run_manifest["terminal"])
    subject_id = str(run_manifest["subject"]["subject_id"])
    unsupported = terminal == Terminal.UNSUPPORTED_MANDATORY_EVIDENCE.value
    invalid_parser = terminal == Terminal.INVALID_PARSER_PACKAGE.value
    if unsupported and method != "data-centric":
        raise ValueError("UNSUPPORTED_MANDATORY_EVIDENCE is not valid for this versioned treatment/subject")

    expected_claim_level = "UNSUPPORTED_BY_FROZEN_PROFILE" if unsupported else policy["claim_level"]
    expected: dict[str, Any] = {
        "claim_level": expected_claim_level,
        "claim_evidence_basis": "STRUCTURALLY_IMPLIED",
        "native_condition_gap_max": policy["native_gap"],
        "native_condition_gap_evidence_basis": policy["native_gap_basis"],
    }
    if contract_version == RUN_CONTRACT:
        # Current maxima and their bases are derived from the exact atom inventory
        # later in validation; archival method ceilings are not observations.
        expected.pop("native_condition_gap_max")
        expected.pop("native_condition_gap_evidence_basis")
    if invalid_parser:
        # Every applicable atom remains present but is explicitly not
        # evaluated.  With no observed per-atom severity, the derived maximum
        # is S0_NONE and its evidence basis is UNKNOWN; it is not the method's
        # normal current native-gap ceiling.
        expected["native_condition_gap_max"] = None if contract_version == RUN_CONTRACT else "S0_NONE"
        expected["native_condition_gap_evidence_basis"] = "UNKNOWN"
    if unsupported:
        expected.update(
            {
                "native_parity_status": "UNSUPPORTED_MANDATORY_EVIDENCE",
                "native_parity_evidence_basis": "STRUCTURALLY_IMPLIED",
                "native_entity_parity": "NOT_APPLICABLE",
                "native_entity_parity_evidence_basis": "STRUCTURALLY_IMPLIED",
            }
        )
        current_dcp = method == "data-centric" and contract_version == RUN_CONTRACT
        if current_dcp:
            numerator = run_manifest["adapter_entity_coverage_numerator"]
            denominator = run_manifest["adapter_entity_coverage_denominator"]
            status = run_manifest["adapter_entity_coverage"]
            expected_status = "PARTIAL" if isinstance(numerator, int) and numerator > 0 else "ABSENT"
            if (
                status != expected_status
                or not isinstance(numerator, int)
                or not isinstance(denominator, int)
                or numerator > denominator
                or run_manifest["adapter_entity_coverage_evidence_basis"] != "MEASURED"
            ):
                raise ValueError(
                    "current DCP unsupported coverage must retain its measured partial/absent gate evidence"
                )
        elif (
            run_manifest["adapter_entity_coverage"] != "ABSENT"
            or run_manifest["adapter_entity_coverage_numerator"] != 0
            or run_manifest["adapter_entity_coverage_denominator"] is not None
            or run_manifest["adapter_entity_coverage_evidence_basis"] != "STRUCTURALLY_IMPLIED"
        ):
            raise ValueError("governed unsupported run has invalid Adapter coverage semantics")
    elif terminal in EMITTED_TERMINALS:
        roller_collision = (
            contract_version == "m2m-run-manifest-v2" and method == "mo2om" and subject_id == "apache-roller"
        )
        expected.update(
            {
                "native_parity_status": "PARTIAL" if roller_collision else "UNVERIFIED",
                "native_parity_evidence_basis": "MEASURED" if roller_collision else "NATIVE_PARITY_UNVERIFIED",
                "native_entity_parity": "PARTIAL" if roller_collision else "UNVERIFIED",
                "native_entity_parity_evidence_basis": ("MEASURED" if roller_collision else "NATIVE_PARITY_UNVERIFIED"),
            }
        )
        if run_manifest["adapter_entity_coverage"] == "ABSENT":
            raise ValueError("emitted current run cannot have ABSENT Adapter entity coverage")
    else:
        expected.update(
            {
                "native_parity_status": "NOT_APPLICABLE",
                "native_parity_evidence_basis": "STRUCTURALLY_IMPLIED",
                "native_entity_parity": "NOT_APPLICABLE",
                "native_entity_parity_evidence_basis": "STRUCTURALLY_IMPLIED",
            }
        )
        if run_manifest["adapter_entity_coverage"] != "ABSENT":
            raise ValueError("non-emitted current run must have ABSENT Adapter entity coverage")

    if invalid_parser and (
        run_manifest["adapter_entity_coverage_numerator"] is not None
        or run_manifest["adapter_entity_coverage_denominator"] is not None
        or run_manifest["adapter_entity_coverage_evidence_basis"] != "UNKNOWN"
    ):
        raise ValueError("invalid-Parser coverage must be not established with UNKNOWN evidence")
    if (
        not unsupported
        and not invalid_parser
        and (
            run_manifest["adapter_entity_coverage_denominator"] is None
            or run_manifest["adapter_entity_coverage_evidence_basis"] != "MEASURED"
        )
    ):
        raise ValueError("non-unsupported current coverage requires a known denominator with measured evidence")

    for field, expected_value in expected.items():
        if run_manifest[field] != expected_value:
            raise ValueError(
                f"scientific policy mismatch for {field}: expected={expected_value!r}, observed={run_manifest[field]!r}"
            )
    if (
        run_manifest["claim_level"] == "NATIVE_EQUIVALENT"
        or run_manifest["native_parity_status"] == "DEMONSTRATED"
        or run_manifest["native_entity_parity"] == "DEMONSTRATED"
    ):
        raise ValueError("no current treatment has demonstrated native equivalence or entity parity")
    return method


def _validate_archival_v1_identity(run_manifest: Mapping[str, Any]) -> str:
    """Recognize only the immutable v1.0.2 Adapter identities as archival."""

    identity = (str(run_manifest["adapter_id"]), str(run_manifest["treatment_id"]))
    policy = _ARCHIVAL_V1_TREATMENT_POLICIES.get(identity)
    if policy is None:
        raise ValueError(f"v1 run uses an unrecognized archival Adapter/treatment identity: {identity!r}")
    method, expected_version = policy
    if run_manifest["adapter_version"] != expected_version:
        raise ValueError(f"m2m-run-manifest-v1 {method} adapter_version must be exactly {expected_version}")
    return method


def _validate_v2_artifact_set(
    root: Path,
    run_manifest: Mapping[str, Any],
    transformation: Mapping[str, Any],
) -> None:
    declared = tuple(str(path) for path in run_manifest["scientific_artifacts"])
    transformed = tuple(str(record["path"]) for record in transformation["artifacts"])
    if declared != tuple(sorted(declared, key=utf8_sort_key)):
        raise ValueError("run-manifest scientific_artifacts are not in canonical UTF-8 bytewise order")
    if transformed != tuple(sorted(transformed, key=utf8_sort_key)):
        raise ValueError("transformation artifact records are not in canonical UTF-8 bytewise order")
    if declared != transformed:
        raise ValueError("run-manifest scientific_artifacts do not exactly match transformation artifacts")

    excluded = {*COMMON_GOVERNANCE_FILES, *_CHECKSUM_CONTROL_FILES}
    if run_manifest["schema_version"] == RUN_CONTRACT:
        excluded.add("requirement-status.json")
    actual: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative in excluded:
            continue
        normalized = relative_artifact_path(relative)
        if normalized != relative:
            raise ValueError(f"run package contains a non-normalized artifact path: {relative}")
        actual.append(relative)
    actual.sort(key=utf8_sort_key)
    if tuple(actual) != declared:
        missing = sorted(set(declared) - set(actual), key=utf8_sort_key)
        undeclared = sorted(set(actual) - set(declared), key=utf8_sort_key)
        raise ValueError(f"v2 native/scientific artifact set is not exact; missing={missing}, undeclared={undeclared}")
    if run_manifest["terminal"] not in EMITTED_TERMINALS:
        allowed = {"structured-failure.json"}
        if run_manifest["schema_version"] == RUN_CONTRACT and run_manifest.get("method") == "data-centric":
            allowed.add("dcp-evidence-inventory.json")
        if set(declared) != allowed:
            raise ValueError("non-emitted run has an invalid terminal-specific scientific artifact set")


def _validate_v2_source_transformation_evidence(
    root: Path,
    evidence: Mapping[str, Any],
    *,
    subject_id: str,
    require_output_ranges: bool,
) -> None:
    if evidence["subject_id"] != subject_id:
        raise ValueError("source-transformation evidence subject_id does not match run-manifest")
    files = list(evidence["files"])
    source_order = [str(path) for path in evidence["source_order"]]
    file_paths = [str(record["safe_relative_path"]) for record in files]
    if source_order != file_paths:
        raise ValueError("source-transformation files do not exactly match source_order")
    if source_order != sorted(source_order, key=utf8_sort_key):
        raise ValueError("source-transformation source_order is not canonical UTF-8 bytewise order")
    if [record["ordinal"] for record in files] != list(range(len(files))):
        raise ValueError("source-transformation file ordinals are not contiguous from zero")
    parser_file_ids = [str(record["parser_file_id"]) for record in files]
    if len(parser_file_ids) != len(set(parser_file_ids)):
        raise ValueError("source-transformation parser_file_id values are not unique")
    if len(file_paths) != len(set(file_paths)):
        raise ValueError("source-transformation safe_relative_path values are not unique")
    for path in file_paths:
        if relative_artifact_path(path) != path:
            raise ValueError(f"source-transformation path is not normalized: {path}")
    expected_separators = max(0, len(files) - 1)
    if evidence["inserted_separator_count"] != expected_separators:
        raise ValueError("source-transformation inserted_separator_count does not reconcile files")

    combined = root / "OneFileSource.java"
    if not combined.is_file() or combined.is_symlink():
        raise FileNotFoundError("Mo2oM source evidence requires regular OneFileSource.java")
    combined_bytes = combined.read_bytes()

    if require_output_ranges:
        if evidence.get("output_utf8_byte_count") != len(combined_bytes):
            raise ValueError("source-transformation total output byte count does not match OneFileSource.java")
        gaps = list(evidence.get("inserted_separator_gaps", []))
        if len(gaps) != expected_separators:
            raise ValueError("source-transformation separator-gap inventory does not reconcile files")
        if evidence.get("final_combined_source_sha256") != hashlib.sha256(combined_bytes).hexdigest():
            raise ValueError("source-transformation final combined-source hash does not match OneFileSource.java")
    else:
        gaps = []

    removed_identities: set[tuple[str, str, int]] = set()
    output_bytes = 0
    cursor = 0
    for ordinal, record in enumerate(files):
        input_count = int(record["input_utf8_byte_count"])
        output_count = int(record["output_utf8_byte_count"])
        removed_lines = list(record["removed_lines"])
        if input_count < output_count:
            raise ValueError("source-transformation output byte count exceeds input byte count")
        removed_byte_count = sum(int(line["original_line_utf8_byte_count"]) for line in removed_lines)
        if input_count - output_count != removed_byte_count:
            raise ValueError("source-transformation removed-line bytes do not reconcile input/output byte counts")
        line_numbers = [int(line["original_line_number"]) for line in removed_lines]
        if line_numbers != sorted(set(line_numbers)):
            raise ValueError("source-transformation removed line numbers are not unique and increasing")
        for line in removed_lines:
            if line["parser_file_id"] != record["parser_file_id"]:
                raise ValueError("removed-line parser_file_id does not match its parent file")
            if line["safe_relative_path"] != record["safe_relative_path"]:
                raise ValueError("removed-line safe_relative_path does not match its parent file")
            if line["resulting_contribution_sha256"] != record["resulting_contribution_sha256"]:
                raise ValueError("removed-line contribution hash does not match its parent file")
            if line["transformation_rule_version"] != evidence["transformation_rule_version"]:
                raise ValueError("removed-line transformation rule does not match its parent evidence")
            if require_output_ranges:
                input_range = line.get("input_range")
                if not isinstance(input_range, Mapping):
                    raise ValueError("v3 removed package line is missing its input half-open range")
                input_start = input_range.get("start_utf8_byte")
                input_end = input_range.get("end_utf8_byte")
                if (
                    not isinstance(input_start, int)
                    or isinstance(input_start, bool)
                    or not isinstance(input_end, int)
                    or isinstance(input_end, bool)
                    or input_start < 0
                    or input_end > input_count
                    or input_end <= input_start
                    or input_end - input_start != int(line["original_line_utf8_byte_count"])
                ):
                    raise ValueError("v3 removed package-line input range is invalid or not contained")
            identity = (
                str(line["parser_file_id"]),
                str(line["safe_relative_path"]),
                int(line["original_line_number"]),
            )
            if identity in removed_identities:
                raise ValueError("source-transformation removed-line identity is duplicated")
            removed_identities.add(identity)

        if require_output_ranges:
            ranges = [line["input_range"] for line in removed_lines]
            if any(
                int(current["start_utf8_byte"]) < int(previous["end_utf8_byte"])
                for previous, current in pairwise(ranges)
            ):
                raise ValueError("v3 removed package-line input ranges overlap or are not ordered")
            output_range = record.get("output_range")
            if not isinstance(output_range, Mapping) or output_range.get("start_utf8_byte") != cursor:
                raise ValueError("source-transformation contribution start does not match canonical byte cursor")
            if output_range.get("end_utf8_byte") != cursor + output_count:
                raise ValueError("source-transformation contribution end does not match canonical byte cursor")
            if record.get("final_combined_source_sha256") != evidence["final_combined_source_sha256"]:
                raise ValueError("source-transformation per-file final combined-source hash is inconsistent")
            expected_separator_range = (
                None
                if ordinal == 0
                else {
                    "start_utf8_byte": cursor - 1,
                    "end_utf8_byte": cursor,
                }
            )
            if record.get("separator_output_range") != expected_separator_range:
                raise ValueError("source-transformation per-file separator range is inconsistent")
        contribution = combined_bytes[cursor : cursor + output_count]
        if len(contribution) != output_count:
            raise ValueError("OneFileSource.java is shorter than its declared source contributions")
        if hashlib.sha256(contribution).hexdigest() != record["resulting_contribution_sha256"]:
            raise ValueError("source-transformation contribution hash does not match OneFileSource.java")
        cursor += output_count
        if ordinal < len(files) - 1:
            if require_output_ranges:
                gap = gaps[ordinal]
                if gap.get("before_file_ordinal") != ordinal + 1:
                    raise ValueError("source-transformation separator gap has a non-canonical file ordinal")
                if gap.get("output_start_utf8_byte") != cursor or gap.get("output_end_utf8_byte") != cursor + 1:
                    raise ValueError("source-transformation separator gap does not match the inserted LF byte")
            if combined_bytes[cursor : cursor + 1] != b"\n":
                raise ValueError("OneFileSource.java does not contain the declared single-LF separator")
            cursor += 1
        output_bytes += output_count

    expected_combined_bytes = output_bytes + expected_separators
    if len(combined_bytes) != expected_combined_bytes or cursor != len(combined_bytes):
        raise ValueError("OneFileSource.java byte size does not reconcile source contributions and separators")


def _validate_v2_entity_mapping_evidence(
    documents: Mapping[str, Any],
    run_manifest: Mapping[str, Any],
    coverage: Mapping[str, Any],
) -> None:
    entity_order = documents.get("entity-order-manifest.json")
    mapping = documents.get("parser-native-mapping-ledger.json")
    if entity_order is None or mapping is None:
        raise FileNotFoundError("v2 run is missing entity-order or mapping evidence")

    entities = list(entity_order["entries"])
    if [entry["ordinal"] for entry in entities] != list(range(len(entities))):
        raise ValueError("v2 entity-order ordinals are not contiguous from zero")
    entity_ids = [str(entry["canonical_id"]) for entry in entities]
    if len(entity_ids) != len(set(entity_ids)):
        raise ValueError("v2 entity-order canonical_id values are not unique")
    if sum(bool(entry["isolated"]) for entry in entities) != coverage["isolated_entities"]:
        raise ValueError("coverage isolated_entities does not match entity-order evidence")
    if sum(bool(entry["collision_affected"]) for entry in entities) != coverage["collision_affected_entities"]:
        raise ValueError("coverage collision_affected_entities does not match entity-order evidence")

    declared = set(str(path) for path in run_manifest["scientific_artifacts"])
    mapped_entity_ids: set[str] = set()
    for entry in mapping["entries"]:
        native_artifact = str(entry["native_artifact"])
        if native_artifact not in declared:
            raise ValueError("mapping-ledger native_artifact is not a declared v2 scientific artifact")
        mapped_entity_ids.update(str(canonical_id) for canonical_id in entry["canonical_ids"])
    missing_entities = sorted(set(entity_ids) - mapped_entity_ids, key=utf8_sort_key)
    if missing_entities:
        raise ValueError(f"v2 admitted entities are missing mapping evidence: {missing_entities}")


def _stable_evidence_id(prefix: str, *parts: object) -> str:
    body = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}:{hashlib.sha256(body).hexdigest()}"


def _mandatory_requirement_counts(entries: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    rows = [
        entry
        for entry in entries
        if entry.get("scientific_mandatoryity") == "MANDATORY"
        and entry.get("loss_scope") == "PARSER_TO_TREATMENT_PROJECTION"
    ]
    return {
        "full": sum(entry["severity"] == "S0_NONE" and entry["mapping_status"] == "FULL" for entry in rows),
        "partial": sum(
            entry["mapping_status"] not in {"UNSUPPORTED", "OMITTED"}
            and not (entry["severity"] == "S0_NONE" and entry["mapping_status"] == "FULL")
            for entry in rows
        ),
        "absent": sum(entry["mapping_status"] in {"UNSUPPORTED", "OMITTED"} for entry in rows),
    }


def _validate_repaired_v2_evidence(
    documents: Mapping[str, Any],
    run_manifest: Mapping[str, Any],
    coverage: Mapping[str, Any],
    *,
    method: str,
) -> None:
    """Apply exact integrity checks introduced by the independent-audit repair."""

    mapping = documents["parser-native-mapping-ledger.json"]
    loss = documents["adapter-loss-ledger.json"]
    if mapping["schema_version"] != "m2m-parser-native-mapping-ledger-v2":
        return

    mapping_ids: list[str] = []
    for entry in mapping["entries"]:
        canonical_ids = [str(value) for value in entry["canonical_ids"]]
        parser_fact_ids = [str(value) for value in entry["parser_fact_ids"]]
        canonical_kinds = entry.get("canonical_kinds")
        if not canonical_ids:
            raise ValueError("repaired v2 mapping must contain nonempty canonical_ids")
        if canonical_kinds is None or len(canonical_kinds) != len(canonical_ids):
            raise ValueError("repaired v2 mapping must identify one canonical kind per canonical ID")
        if len(parser_fact_ids) != len(set(parser_fact_ids)):
            raise ValueError("repaired v2 mapping parser_fact_ids must be unique")
        expected = _stable_evidence_id(
            "mapping",
            entry["native_artifact"],
            entry["native_location"],
            *canonical_ids,
            *parser_fact_ids,
        )
        if entry["mapping_id"] != expected:
            raise ValueError("mapping_id does not match its exact mapping identity")
        mapping_ids.append(str(entry["mapping_id"]))
    if mapping_ids != sorted(mapping_ids, key=utf8_sort_key) or len(mapping_ids) != len(set(mapping_ids)):
        raise ValueError("repaired v2 mapping IDs must be unique and UTF-8 bytewise ordered")

    entity_order = documents["entity-order-manifest.json"]
    entity_kind = str(entity_order["entity_kind"])
    admitted = {str(entry["canonical_id"]) for entry in entity_order["entries"]}
    represented = {
        canonical_id
        for entry in mapping["entries"]
        if entry["mapping_status"] != "OMITTED"
        for canonical_id, canonical_kind in zip(entry["canonical_ids"], entry["canonical_kinds"], strict=True)
        if canonical_kind == entity_kind
    }
    if represented != admitted:
        raise ValueError("repaired v2 primary entity mappings do not exactly match entity-order evidence")

    loss_ids: list[str] = []
    actual_pairs: set[tuple[str, str]] = set()
    generic_native_rows = 0
    counted_fact_loss_types = {
        "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED",
        "TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE",
        "IMPLICIT_METHOD_INITIALIZER_EXCLUDED",
        "NATIVE_DECLARATION_KIND_EXCLUDED",
        "ANONYMOUS_OR_QUALIFIED_NAME_NULL_TYPE_EXCLUDED",
    }
    for entry in loss["entries"]:
        expected = _stable_evidence_id(
            "loss",
            entry["adapter_id"],
            entry["subject_id"],
            entry["native_requirement_id"],
            entry["loss_type"],
            entry["native_target"],
        )
        if entry["loss_id"] != expected:
            raise ValueError("loss_id does not match its exact loss identity")
        loss_ids.append(str(entry["loss_id"]))
        affected = entry["affected_count"]
        denominator = entry["denominator"]
        if affected is not None and denominator is not None and affected > denominator:
            raise ValueError("loss affected_count exceeds denominator")
        if (
            entry["loss_type"] in counted_fact_loss_types
            and entry["evidence_basis"] == "MEASURED"
            and affected != len(set(entry["parser_fact_ids"]))
        ):
            raise ValueError("measured fact-exclusion count does not reconcile parser_fact_ids")
        generic_requirement = f"{run_manifest['adapter_id']}-NATIVE-CONDITION-FIDELITY"
        if entry["native_requirement_id"] == generic_requirement:
            if (
                entry["loss_type"] != "NATIVE_CONDITION_FIDELITY_GAP"
                or entry["loss_scope"] != "NATIVE_CONDITION_FIDELITY_GAP"
            ):
                raise ValueError("generic native-condition row has contradictory type or scope")
            generic_native_rows += 1
        else:
            actual_pairs.add((str(entry["native_requirement_id"]), str(entry["loss_type"])))
    if loss_ids != sorted(loss_ids, key=utf8_sort_key) or len(loss_ids) != len(set(loss_ids)):
        raise ValueError("repaired v2 loss IDs must be unique and UTF-8 bytewise ordered")
    if generic_native_rows != 1:
        raise ValueError("repaired v2 loss inventory requires exactly one generic native-condition row")
    if (
        run_manifest["schema_version"] == "m2m-run-manifest-v2"
        and run_manifest["terminal"] in EMITTED_TERMINALS
        and actual_pairs != _REQUIRED_EMITTED_LOSS_PAIRS[method]
    ):
        missing = sorted(_REQUIRED_EMITTED_LOSS_PAIRS[method] - actual_pairs)
        extra = sorted(actual_pairs - _REQUIRED_EMITTED_LOSS_PAIRS[method])
        raise ValueError(f"repaired v2 atomic loss inventory is not exact; missing={missing}, extra={extra}")
    if run_manifest["schema_version"] != RUN_CONTRACT:
        expected_requirement_counts = _mandatory_requirement_counts(loss["entries"])
        if coverage["mandatory_requirements"] != expected_requirement_counts:
            raise ValueError("coverage mandatory_requirements does not reconcile the active requirement model")


def _validate_v2_method_sidecars(
    root: Path,
    documents: Mapping[str, Any],
    run_manifest: Mapping[str, Any],
    coverage: Mapping[str, Any],
    *,
    method: str,
) -> None:
    source_evidence = documents.get("source-transformation-evidence.json")
    collision_ledger = documents.get("native-alias-collision-ledger.json")
    emitted = run_manifest["terminal"] in EMITTED_TERMINALS
    if method != "mo2om" or not emitted:
        if source_evidence is not None or collision_ledger is not None:
            raise ValueError("Mo2oM scientific sidecars are prohibited for this v2 run")
        return

    required = {
        "OneFileSource.java",
        "native-alias-collision-ledger.json",
        "source-transformation-evidence.json",
    }
    if set(run_manifest["scientific_artifacts"]) != required:
        raise ValueError("emitted Mo2oM v2 run must declare its exact three-artifact contract")
    if source_evidence is None or collision_ledger is None:
        raise FileNotFoundError("emitted Mo2oM v2 run is missing mandatory scientific sidecars")
    subject_id = str(run_manifest["subject"]["subject_id"])
    _validate_v2_source_transformation_evidence(
        root,
        source_evidence,
        subject_id=subject_id,
        require_output_ranges=run_manifest["schema_version"] == RUN_CONTRACT,
    )
    if collision_ledger["subject_id"] != subject_id:
        raise ValueError("native-alias collision ledger subject_id does not match run-manifest")
    if collision_ledger["source_order"] != source_evidence["source_order"]:
        raise ValueError("native-alias collision ledger source_order does not match source evidence")

    mapping = documents["parser-native-mapping-ledger.json"]
    for record in source_evidence["files"]:
        parser_file_id = str(record["parser_file_id"])
        ordinal = int(record["ordinal"])
        matches = [
            entry
            for entry in mapping["entries"]
            if entry["canonical_ids"] == [parser_file_id]
            and entry["native_artifact"] == "OneFileSource.java"
            and entry["native_location"] == f"file-contribution:{ordinal}"
            and parser_file_id in entry["parser_fact_ids"]
        ]
        if len(matches) != 1:
            raise ValueError("source-transformation file does not have one exact contribution mapping")

    collision_rows = list(collision_ledger["collisions"])
    aliases = [str(row["native_alias"]) for row in collision_rows]
    if aliases != sorted(set(aliases), key=utf8_sort_key):
        raise ValueError("native-alias collision rows are not uniquely UTF-8 bytewise ordered")
    entity_order = documents["entity-order-manifest.json"]
    entities_by_id = {str(entry["canonical_id"]): entry for entry in entity_order["entries"]}
    canonical_ids: list[str] = []
    for row in collision_rows:
        row_ids = [str(value) for value in row["canonical_ids"]]
        if len(row_ids) != len(set(row_ids)):
            raise ValueError("native-alias collision row repeats a canonical entity")
        if len(row["source_paths"]) != len(row_ids):
            raise ValueError("native-alias collision source_paths do not align with canonical_ids")
        for canonical_id, source_path in zip(row_ids, row["source_paths"], strict=True):
            entity = entities_by_id.get(canonical_id)
            if entity is None:
                raise ValueError("native-alias collision references an unadmitted canonical entity")
            if entity["path"] != source_path:
                raise ValueError("native-alias collision source_path does not match entity-order evidence")
            if str(entity["native_alias"]).rsplit(".", 1)[-1] != row["native_alias"]:
                raise ValueError("native-alias collision alias does not match entity-order evidence")
        canonical_ids.extend(row_ids)
    if len(canonical_ids) != len(set(canonical_ids)):
        raise ValueError("canonical entity appears in more than one native-alias collision group")
    affected = sum(len(row["canonical_ids"]) for row in collision_rows)
    dropped = sum(len(row["canonical_ids"]) - 1 for row in collision_rows)
    if collision_ledger["affected_entity_count"] != affected:
        raise ValueError("native-alias collision affected_entity_count does not reconcile collision rows")
    if collision_ledger["potentially_dropped_entity_count"] != dropped:
        raise ValueError("native-alias collision dropped count does not reconcile collision rows")
    if coverage["collision_affected_entities"] != affected:
        raise ValueError("coverage collision count does not match native-alias collision ledger")
    flagged_collision_ids = {
        str(entry["canonical_id"]) for entry in entity_order["entries"] if entry["collision_affected"]
    }
    if flagged_collision_ids != set(canonical_ids):
        raise ValueError("entity-order collision flags do not exactly match the native-alias collision ledger")
    if run_manifest["schema_version"] == "m2m-run-manifest-v2":
        measured_partial = affected > 0
        claimed_partial = (
            run_manifest["native_parity_status"] == "PARTIAL" and run_manifest["native_entity_parity"] == "PARTIAL"
        )
        if measured_partial != claimed_partial:
            raise ValueError("Mo2oM native partial-parity claim does not match measured collision evidence")
    expected_rows = int(coverage["adapter_admitted_entities"]) - dropped
    if coverage["native_row_expectations"] != expected_rows:
        raise ValueError("coverage native_row_expectations does not reconcile native-alias collision groups")


def _validate_v2_source_view(
    root: Path,
    documents: Mapping[str, Any],
    run_manifest: Mapping[str, Any],
    *,
    method: str,
) -> None:
    """Verify the materialized source-view contract from package-local evidence."""

    manifest = documents.get("source-view-manifest.json")
    emitted = run_manifest["terminal"] in EMITTED_TERMINALS
    if method != "data-centric" or not emitted:
        if manifest is not None or any(
            path.is_file() and path.relative_to(root).as_posix().startswith("governed-source-view/")
            for path in root.rglob("*")
        ):
            raise ValueError("governed source-view evidence is allowed only for emitted Data-Centric runs")
        return
    if manifest is None:
        raise FileNotFoundError("emitted Data-Centric run is missing source-view-manifest.json")
    subject_id = str(run_manifest["subject"]["subject_id"])
    if manifest["subject_id"] != subject_id:
        raise ValueError("source-view manifest subject_id does not match run-manifest")

    records = list(manifest["records"])
    if not records:
        raise ValueError("emitted Data-Centric source-view manifest must not be empty")
    source_paths = [str(record["source_path"]) for record in records]
    file_ids = [str(record["canonical_file_id"]) for record in records]
    if source_paths != sorted(source_paths, key=utf8_sort_key):
        raise ValueError("source-view records are not in UTF-8 bytewise source-path order")
    if len(file_ids) != len(set(file_ids)) or len(source_paths) != len(set(source_paths)):
        raise ValueError("source-view canonical file IDs and paths must be unique")
    if len({path.casefold() for path in source_paths}) != len(source_paths):
        raise ValueError("source-view paths are not Unicode-casefold unique")

    declared = set(str(path) for path in run_manifest["scientific_artifacts"])
    expected_artifacts: set[str] = set()
    mappings = list(documents["parser-native-mapping-ledger.json"]["entries"])
    for record in records:
        source_path = relative_artifact_path(str(record["source_path"]))
        materialized_path = relative_artifact_path(str(record["materialized_path"]))
        expected_path = f"governed-source-view/{source_path}"
        if materialized_path != expected_path:
            raise ValueError("source-view materialized_path does not exactly derive from source_path")
        expected_artifacts.add(materialized_path)
        path = root / Path(*PurePosixPath(materialized_path).parts)
        if not path.is_file() or path.is_symlink():
            raise FileNotFoundError(f"source-view materialized file is missing or linked: {materialized_path}")
        byte_count = path.stat().st_size
        digest = _sha256_file(path)
        if (
            digest != record["original_sha256"]
            or digest != record["materialized_sha256"]
            or byte_count != record["original_byte_length"]
            or record["source_set_role"] != "PRODUCTION"
            or record["inclusion_state"] != "INCLUDED"
            or record["byte_preserving"] is not True
        ):
            raise ValueError(f"source-view custody fields do not reconcile materialized bytes: {materialized_path}")
        if run_manifest["schema_version"] == RUN_CONTRACT:
            matches = [
                entry
                for entry in mappings
                if entry["canonical_ids"] == [record["canonical_file_id"]]
                and entry.get("canonical_kinds") == ["FILE"]
                and entry["parser_fact_ids"] == [record["canonical_file_id"]]
                and entry["native_artifact"] == materialized_path
                and entry.get("roles") == ["GOVERNED_SOURCE_FILE"]
                and entry.get("transformation_ids") == ["DCP-SOURCE-001"]
                and entry.get("content_sha256") == digest
                and entry.get("content_utf8_byte_count") == byte_count
            ]
            if len(matches) != 1:
                raise ValueError("source-view record does not have one exact byte-bound FILE mapping")
    if not expected_artifacts.issubset(declared) or "source-view-manifest.json" not in declared:
        raise ValueError("Data-Centric source-view artifacts are not exactly declared by run-manifest")
    declared_source_files = {path for path in declared if path.startswith("governed-source-view/")}
    if declared_source_files != expected_artifacts:
        raise ValueError("declared governed source files do not exactly match source-view manifest records")


def validate_source_view_against_parser(
    run_dir: str | os.PathLike[str],
    input_root: str | os.PathLike[str],
) -> None:
    """Reconcile an emitted Data-Centric source view to the exact frozen Parser export."""

    from .custody import ExportContext
    from .indexes import SubjectIndex

    root = Path(run_dir)
    run_manifest = json.loads((root / "run-manifest.json").read_text(encoding="utf-8"))
    if run_manifest["adapter_id"] != "DCP-EXPLICIT-ORM-ADAPTER-V1" or run_manifest["terminal"] not in EMITTED_TERMINALS:
        return
    manifest = json.loads((root / "source-view-manifest.json").read_text(encoding="utf-8"))
    subject_id = str(run_manifest["subject"]["subject_id"])
    context = ExportContext.open(Path(input_root).resolve())
    index = SubjectIndex(context.load_subject(subject_id))
    source_roots = {str(row["id"]): row.get("build_unit_id") for row in index.iter_family("source_roots")}
    scope_terminals = {
        str(row["path"]): str(row.get("inclusion_state", "UNKNOWN")) for row in index.iter_family("scope_decisions")
    }
    expected: list[dict[str, Any]] = []
    for row, raw in index.iter_source_file_contents(content="original"):
        digest = hashlib.sha256(raw).hexdigest()
        source_path = str(row["path"]).replace("\\", "/")
        source_root_id = str(row["source_root_id"])
        expected.append(
            {
                "canonical_file_id": str(row["id"]),
                "source_path": source_path,
                "materialized_path": f"governed-source-view/{source_path}",
                "original_sha256": digest,
                "materialized_sha256": digest,
                "encoding": str(row["encoding"]),
                "original_byte_length": len(raw),
                "source_root_id": source_root_id,
                "build_unit_id": source_roots.get(source_root_id),
                "source_set_role": str(row["source_set_role"]),
                "inclusion_state": str(row["inclusion_state"]),
                "scope_terminal": scope_terminals.get(source_path, "INCLUDED"),
                "byte_preserving": True,
            }
        )
    if manifest["records"] != expected:
        raise ValueError("source-view manifest does not exactly reconcile the declared Parser source-file universe")


def validate_governance_directory(
    run_dir: str | os.PathLike[str],
    *,
    schema_dir: str | os.PathLike[str] | None = None,
    require_common: bool = True,
) -> tuple[str, ...]:
    """Validate schemas plus cross-file run/governance invariants."""

    root = Path(run_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"run directory does not exist: {root}")
    if require_common:
        missing = [filename for filename in COMMON_GOVERNANCE_FILES if not (root / filename).is_file()]
        if missing:
            raise FileNotFoundError(f"run governance files are missing: {', '.join(missing)}")

    validated: list[str] = []
    documents: dict[str, Any] = {}
    for path in sorted(root.rglob("*"), key=lambda item: utf8_sort_key(item.relative_to(root).as_posix())):
        if not path.is_file():
            continue
        if path.name in UNVERSIONED_SCHEMA_BY_ARTIFACT or path.name in VERSIONED_ARTIFACT_NAMES:
            relative = path.relative_to(root).as_posix()
            scientific = path.name != "execution-record.json"
            documents[path.name] = validate_json_file(
                path,
                schema_dir=schema_dir,
                scientific=scientific,
                require_canonical=path.name != "data.json",
            )
            validated.append(relative)
        jsonl_schema = JSONL_SCHEMA_BY_ARTIFACT.get(path.name)
        if jsonl_schema is not None:
            validate_jsonl_file(path, jsonl_schema, schema_dir=schema_dir)
            validated.append(path.relative_to(root).as_posix())

    run_manifest = documents.get("run-manifest.json")
    if run_manifest is not None:
        contract_version = run_manifest["schema_version"]
        versioned_profile = {
            "m2m-run-manifest-v1": {
                "parser-native-mapping-ledger.json": "m2m-parser-native-mapping-ledger-v1",
                "transformation-manifest.json": "m2m-transformation-manifest-v1",
                "structured-failure.json": "m2m-structured-failure-v1",
                "adapted-runner-contract.json": "magnet-parser-frdg-runner-contract-v1",
                "adapter-loss-ledger.json": "m2m-adapter-loss-ledger-v1",
                "coverage-summary.json": "m2m-coverage-summary-v1",
                "source-transformation-evidence.json": "m2m-source-transformation-evidence-v1",
            },
            "m2m-run-manifest-v2": {
                "parser-native-mapping-ledger.json": "m2m-parser-native-mapping-ledger-v1",
                "transformation-manifest.json": "m2m-transformation-manifest-v1",
                "structured-failure.json": "m2m-structured-failure-v1",
                "adapted-runner-contract.json": "magnet-parser-frdg-runner-contract-v1",
                "adapter-loss-ledger.json": "m2m-adapter-loss-ledger-v2",
                "coverage-summary.json": "m2m-coverage-summary-v2",
                "source-transformation-evidence.json": "m2m-source-transformation-evidence-v2",
            },
            RUN_CONTRACT: {
                "adapted-runner-contract.json": "magnet-parser-frdg-runner-contract-v3",
                "adapter-loss-ledger.json": LOSS_CONTRACT,
                "coverage-summary.json": COVERAGE_CONTRACT,
                "parser-native-mapping-ledger.json": MAPPING_CONTRACT,
                "requirement-status.json": REQUIREMENT_STATUS_CONTRACT,
                "source-transformation-evidence.json": SOURCE_TRANSFORMATION_CONTRACT,
                "structured-failure.json": STRUCTURED_FAILURE_CONTRACT,
                "transformation-manifest.json": TRANSFORMATION_CONTRACT,
                "dcp-evidence-inventory.json": DCP_EVIDENCE_CONTRACT,
            },
        }[contract_version]
        if contract_version != RUN_CONTRACT and (
            "requirement-status.json" in documents
            or any(
                isinstance(document, Mapping) and document.get("scientific_profile_id") == SCIENTIFIC_PROFILE_ID
                for document in documents.values()
            )
        ):
            raise ValueError("archival run contains current-profile governance")
        for filename, expected_version in versioned_profile.items():
            profile_document = documents.get(filename)
            if profile_document is not None and profile_document["schema_version"] != expected_version:
                raise ValueError(f"{filename} schema_version does not match {contract_version} run contract profile")
        versioned_method: str | None = None
        run_claim: dict[str, Any] | None = None
        if contract_version == "m2m-run-manifest-v1":
            versioned_method = _validate_archival_v1_identity(run_manifest)
        if contract_version in {"m2m-run-manifest-v2", RUN_CONTRACT}:
            run_claim = _normalize_scientific_claim({field: run_manifest[field] for field in SCIENTIFIC_CLAIM_FIELDS})
            versioned_method = _validate_versioned_scientific_policy(run_manifest)
        if contract_version == RUN_CONTRACT:
            from .requirements import (
                derive_requirement_summary,
                get_method_contract,
                load_scientific_contract,
                validate_requirement_status_multiset,
            )

            load_scientific_contract()
            if run_manifest["scientific_profile_id"] != SCIENTIFIC_PROFILE_ID:
                raise ValueError("current run scientific_profile_id does not match the authenticated contract")
            current_identity = current_identity_digests()
            for field, expected_digest in current_identity.items():
                if run_manifest.get(field) != expected_digest:
                    raise ValueError(f"current run {field} does not match the active scientific identity")
            if versioned_method is None:
                raise AssertionError("v3 method was not resolved")
            method_contract = get_method_contract(versioned_method)
            allowed_terminals = method_contract["terminal_policy"]["allowed_terminals"]
            if run_manifest["terminal"] not in allowed_terminals:
                raise ValueError("current run terminal is prohibited by the authenticated method contract")
            if run_manifest.get("method") != versioned_method:
                raise ValueError("current run method does not match its Adapter/treatment identity")
            from ..registry import get_method

            current_spec = get_method(versioned_method)
            if run_manifest.get("treatment_version") != current_spec.treatment_version:
                raise ValueError("current run treatment_version does not match the active method registry")
            requirement_status = documents.get("requirement-status.json")
            if requirement_status is None:
                raise FileNotFoundError("current run is missing requirement-status.json")
            if (
                requirement_status["method"],
                requirement_status["treatment_id"],
                requirement_status["subject_id"],
                requirement_status["terminal"],
            ) != (
                versioned_method,
                run_manifest["treatment_id"],
                run_manifest["subject"]["subject_id"],
                run_manifest["terminal"],
            ):
                raise ValueError("requirement-status identity/terminal does not match run-manifest")
            validate_requirement_status_multiset(
                versioned_method,
                run_manifest["terminal"],
                requirement_status["entries"],
            )
        expected = deterministic_run_id_from_manifest(run_manifest)
        if run_manifest["run_id"] != expected:
            raise ValueError("run-manifest.json run_id does not match its scientific identity")
        terminal = run_manifest["terminal"]
        failure_exists = (root / "structured-failure.json").is_file()
        if terminal in EMITTED_TERMINALS and failure_exists:
            raise ValueError("emitted run must not contain structured-failure.json")
        if terminal not in EMITTED_TERMINALS and not failure_exists:
            raise ValueError("non-emitted run must contain structured-failure.json")
        for artifact in run_manifest["scientific_artifacts"]:
            relative = relative_artifact_path(artifact)
            if not (root / Path(*PurePosixPath(relative).parts)).is_file():
                raise FileNotFoundError(f"run-manifest scientific artifact is missing: {relative}")

        subject_id = run_manifest["subject"]["subject_id"]
        adapter_id = run_manifest["adapter_id"]
        treatment_id = run_manifest["treatment_id"]
        entity_order = documents.get("entity-order-manifest.json")
        mapping = documents.get("parser-native-mapping-ledger.json")
        loss = documents.get("adapter-loss-ledger.json")
        coverage = documents.get("coverage-summary.json")
        transformation = documents.get("transformation-manifest.json")
        failure = documents.get("structured-failure.json")
        if entity_order is not None and entity_order["subject_id"] != subject_id:
            raise ValueError("entity-order subject_id does not match run-manifest")
        if mapping is not None:
            if (mapping["adapter_id"], mapping["treatment_id"], mapping["subject_id"]) != (
                adapter_id,
                treatment_id,
                subject_id,
            ):
                raise ValueError("mapping-ledger identity does not match run-manifest")
            for entry in mapping["entries"]:
                if entry["native_artifact"] is not None:
                    mapping_path = relative_artifact_path(entry["native_artifact"])
                    if mapping_path != entry["native_artifact"]:
                        raise ValueError("mapping-ledger native_artifact path is not normalized")
        if loss is not None:
            for entry in loss["entries"]:
                if (entry["adapter_id"], entry["treatment_id"], entry["subject_id"]) != (
                    adapter_id,
                    treatment_id,
                    subject_id,
                ):
                    raise ValueError("loss-ledger identity does not match run-manifest")
                if entry["terminal_decision"] != terminal:
                    raise ValueError("loss-ledger terminal_decision does not match run-manifest")
        if coverage is not None:
            if coverage["subject_id"] != subject_id:
                raise ValueError("coverage subject_id does not match run-manifest")
            if entity_order is not None and len(entity_order["entries"]) != coverage["adapter_admitted_entities"]:
                raise ValueError("entity-order length does not match admitted-entity coverage count")
            if contract_version in {"m2m-run-manifest-v2", RUN_CONTRACT}:
                if run_claim is None:
                    raise AssertionError("v2 run claim was not normalized")
                coverage_claim = _normalize_scientific_claim(
                    {field: coverage[field] for field in SCIENTIFIC_CLAIM_FIELDS}
                )
                for field in SCIENTIFIC_CLAIM_FIELDS:
                    if coverage[field] != run_manifest[field]:
                        raise ValueError(f"coverage {field} does not match run-manifest")
                _validate_coverage_claim_counts(coverage, coverage_claim)
                if loss is not None and contract_version == "m2m-run-manifest-v2":
                    projection_max, projection_basis = _scoped_loss_maximum(
                        loss["entries"],
                        loss_scope="PARSER_TO_TREATMENT_PROJECTION",
                    )
                    native_gap_max, native_gap_basis = _scoped_loss_maximum(
                        loss["entries"],
                        loss_scope="NATIVE_CONDITION_FIDELITY_GAP",
                    )
                    if coverage["projection_loss_max"] != projection_max:
                        raise ValueError("coverage projection_loss_max does not match loss-ledger entries")
                    if coverage["projection_loss_evidence_basis"] != projection_basis:
                        raise ValueError("coverage projection_loss_evidence_basis does not match loss-ledger entries")
                    if coverage["native_condition_gap_max"] != native_gap_max:
                        raise ValueError("coverage native_condition_gap_max does not match loss-ledger entries")
                    if coverage["native_condition_gap_evidence_basis"] != native_gap_basis:
                        raise ValueError(
                            "coverage native_condition_gap_evidence_basis does not match loss-ledger entries"
                        )
        if transformation is not None and (
            transformation["adapter_id"],
            transformation["treatment_id"],
            transformation["subject_id"],
        ) != (adapter_id, treatment_id, subject_id):
            raise ValueError("transformation identity does not match run-manifest")
        if failure is not None and (
            failure["adapter_id"],
            failure["treatment_id"],
            failure["subject_id"],
            failure["terminal"],
        ) != (adapter_id, treatment_id, subject_id, terminal):
            raise ValueError("structured-failure identity/terminal does not match run-manifest")
        if contract_version in {"m2m-run-manifest-v2", RUN_CONTRACT}:
            if loss is None or coverage is None or transformation is None or versioned_method is None:
                raise FileNotFoundError("versioned run is missing mandatory scientific governance evidence")
            _validate_v2_artifact_set(root, run_manifest, transformation)
            _validate_v2_entity_mapping_evidence(documents, run_manifest, coverage)
            if contract_version == "m2m-run-manifest-v2":
                _validate_repaired_v2_evidence(
                    documents,
                    run_manifest,
                    coverage,
                    method=versioned_method,
                )
            _validate_v2_method_sidecars(
                root,
                documents,
                run_manifest,
                coverage,
                method=versioned_method,
            )
            _validate_v2_source_view(root, documents, run_manifest, method=versioned_method)
            if contract_version == RUN_CONTRACT:
                from .requirements import validate_loss_multiset

                if not isinstance(mapping, Mapping):
                    raise ValueError("current scientific run requires a mapping ledger")
                mapping_ids: list[str] = []
                for entry in mapping["entries"]:
                    payload = {key: value for key, value in entry.items() if key != "mapping_id"}
                    expected_mapping_id = f"mapping:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"
                    if entry["mapping_id"] != expected_mapping_id:
                        raise ValueError("mapping_id does not bind the complete mapping entry")
                    mapping_ids.append(str(entry["mapping_id"]))
                if mapping_ids != sorted(mapping_ids, key=utf8_sort_key) or len(mapping_ids) != len(set(mapping_ids)):
                    raise ValueError("current mapping IDs are not unique and canonically ordered")
                loss_ids: list[str] = []
                for entry in loss["entries"]:
                    payload = {key: value for key, value in entry.items() if key != "loss_id"}
                    expected_loss_id = f"loss:{hashlib.sha256(canonical_json_bytes(payload)).hexdigest()}"
                    if entry["loss_id"] != expected_loss_id:
                        raise ValueError("loss_id does not bind the complete loss entry")
                    loss_ids.append(str(entry["loss_id"]))
                if loss_ids != sorted(loss_ids, key=utf8_sort_key) or len(loss_ids) != len(set(loss_ids)):
                    raise ValueError("current loss IDs are not unique and canonically ordered")
                validate_loss_multiset(versioned_method, terminal, loss["entries"])
                status = documents["requirement-status.json"]
                derived = derive_requirement_summary(status["entries"], terminal)
                if coverage.get("requirement_summary") != derived:
                    raise ValueError("coverage requirement_summary is not derived exactly from atomic dispositions")

    transformation = documents.get("transformation-manifest.json")
    if transformation is not None:
        verify_transformation_artifacts(root, transformation)

    return tuple(validated)


validate_governance_files = validate_governance_directory
