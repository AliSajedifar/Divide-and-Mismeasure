from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

CATALOG_CONTRACT = "java-parser-adapter-input-catalog-v1"
SUBJECT_CONTRACT = "java-parser-subject-adapter-input-v1"
PROFILE_ID = "JAVA_TEN_SUBJECT_VALIDATED_PROFILE_V1"
PARSER_GATE = "JAVA_TEN_SUBJECT_VALIDATED_PARSER_COMPLETE"
EXPORT_GATE = "JAVA_TEN_SUBJECT_ADAPTER_INPUT_EXPORT_COMPLETE"
BASE_SCHEMA_SHA256 = "00e1d75fcb1d4a9b90d382203aa81f82de18d4eee45b7862564d327e5ddb363a"
EXTENSION_SCHEMA_SHA256 = "b00144bd88afe8b7951862f64b37e71570b15685df21e14e02873c1870ba84ed"


class Terminal(StrEnum):
    EMITTED_VALIDATED_INPUT = "EMITTED_VALIDATED_INPUT"
    EMITTED_EXPLICIT_ADAPTED_INPUT = "EMITTED_EXPLICIT_ADAPTED_INPUT"
    UNSUPPORTED_MANDATORY_EVIDENCE = "UNSUPPORTED_MANDATORY_EVIDENCE"
    INVALID_PARSER_PACKAGE = "INVALID_PARSER_PACKAGE"
    NON_BIJECTIVE_ENTITY_MAPPING = "NON_BIJECTIVE_ENTITY_MAPPING"
    INVALID_NATIVE_SHAPE = "INVALID_NATIVE_SHAPE"
    LOSS_POLICY_VIOLATION = "LOSS_POLICY_VIOLATION"


class AdapterError(RuntimeError):
    terminal = Terminal.LOSS_POLICY_VIOLATION
    code = "ADAPTER_ERROR"


class ParserPackageError(AdapterError):
    terminal = Terminal.INVALID_PARSER_PACKAGE
    code = "INVALID_PARSER_PACKAGE"

    def __init__(self, message: str, *, diagnostics: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.diagnostics = [dict(row) for row in diagnostics or []]


class NativeShapeError(AdapterError):
    terminal = Terminal.INVALID_NATIVE_SHAPE
    code = "INVALID_NATIVE_SHAPE"


class MappingError(AdapterError):
    terminal = Terminal.NON_BIJECTIVE_ENTITY_MAPPING
    code = "NON_BIJECTIVE_ENTITY_MAPPING"


class UnsupportedEvidenceError(AdapterError):
    terminal = Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
    code = "UNSUPPORTED_MANDATORY_EVIDENCE"


@dataclass(frozen=True)
class MethodSpec:
    key: str
    display_name: str
    adapter_id: str
    adapter_version: str
    treatment_id: str
    default_terminal: Terminal
    artifacts: tuple[str, ...]
    treatment_version: str = "1.0.0"
    supported_subjects: tuple[str, ...] = ()
    unsupported_code: str | None = None


@dataclass(frozen=True)
class SubjectContract:
    root: Path
    catalog: dict[str, Any]
    catalog_entry: dict[str, Any]
    manifest: dict[str, Any]
    canonical_path: Path
    extension_path: Path
    package_manifest_path: Path
    package_integrity_path: Path
    base_schema_path: Path
    extension_schema_path: Path
    export_integrity: dict[str, Any]

    @property
    def subject_id(self) -> str:
        return str(self.manifest["subject_id"])

    @property
    def semantic(self) -> dict[str, Any]:
        value: dict[str, Any] = self.manifest["semantic"]
        return value


@dataclass(frozen=True)
class EntityRecord:
    canonical_id: str
    native_alias: str
    simple_name: str
    path: str
    start_utf8_byte: int
    semantic_key: str
    file_id: str
    qualified_name: str | None = None
    owner_id: str | None = None
    signature: str | None = None
    span: dict[str, Any] = field(default_factory=dict)
    exact_source_slice: str = ""
    origin: str = ""
    implicit: bool = False
    entity_kind: str = ""
    declaration_kind: str | None = None
    nesting_kind: str | None = None
    executable_kind: str | None = None
    source_order_ordinal: int | None = None


@dataclass
class AdapterResult:
    terminal: Terminal
    entity_kind: str
    entities: list[EntityRecord]
    native_artifacts: list[str]
    mapping_entries: list[dict[str, Any]] = field(default_factory=list)
    loss_entries: list[dict[str, Any]] = field(default_factory=list)
    operations: list[dict[str, Any]] = field(default_factory=list)
    coverage_overrides: dict[str, Any] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)
    failure: dict[str, Any] | None = None
    isolated_ids: list[str] = field(default_factory=list)
    collision_affected_ids: list[str] = field(default_factory=list)
    entity_ordering_rule: tuple[str, ...] = (
        "path:utf8-bytewise",
        "start_utf8_byte:numeric",
        "semantic_key:utf8-bytewise",
        "canonical_id:utf8-bytewise",
    )
    preserve_entity_order: bool = False
