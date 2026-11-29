from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Protocol

from ..core.contracts import AdapterResult, EntityRecord, MethodSpec, Terminal


class SubjectIndexLike(Protocol):
    contract: Any

    def types(self) -> tuple[EntityRecord, ...]: ...
    def executables(self) -> tuple[EntityRecord, ...]: ...
    def fields(self) -> tuple[EntityRecord, ...]: ...
    def iter_family(self, name: str) -> Any: ...
    def iter_extension_family(self, name: str) -> Any: ...
    def source_files(
        self,
        included_only: bool = True,
        production_only: bool = True,
        include_content: bool = False,
    ) -> Any: ...
    def iter_source_file_contents(
        self,
        *,
        content: str = "original",
        included_only: bool = True,
        production_only: bool = True,
        staging_root: Path | None = None,
    ) -> Any: ...
    def owner_type_id(self, entity_id: str) -> str | None: ...
    def local_call_occurrences(self) -> Any: ...
    def structural_relations(self, local_only: bool = False, kinds: set[str] | None = None) -> Any: ...
    def annotations(self, target_id: str | None = None) -> Any: ...
    def lexical(self, target_id: str | None = None) -> Any: ...
    def comments(self, target_id: str | None = None) -> Any: ...
    def resolution_counts(self) -> dict[str, int]: ...


def stable_id(prefix: str, *parts: object) -> str:
    body = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}:{hashlib.sha256(body).hexdigest()}"


def mapping_entry(
    canonical_ids: list[str],
    parser_fact_ids: list[str],
    artifact: str,
    location: str,
    status: str = "FULL",
    evidence_refs: list[str] | None = None,
    spans: list[dict[str, Any]] | None = None,
    *,
    canonical_kinds: list[str] | None = None,
    native_pointer: str | None = None,
    roles: list[str] | None = None,
    transformation_ids: list[str] | None = None,
    contributors: list[dict[str, Any]] | None = None,
    composite_identity: str | None = None,
    source_pointer: str | None = None,
    content_sha256: str | None = None,
    content_utf8_byte_count: int | None = None,
    semantic_keys: list[str] | None = None,
    parser_family: str | None = None,
    source_files: list[str] | None = None,
    output_ordinal: int | None = None,
    output_identity: str | None = None,
    source_slice_sha256: str | None = None,
    candidate_denominator: int | None = None,
    omission_reason: str | None = None,
    omission_severity: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "mapping_id": stable_id("mapping", artifact, location, *canonical_ids, *parser_fact_ids),
        "canonical_ids": canonical_ids,
        "parser_fact_ids": parser_fact_ids,
        "native_artifact": artifact,
        "native_location": location,
        "mapping_status": status,
        "evidence_refs": evidence_refs or [],
        "source_spans": spans or [],
    }
    optional = {
        "canonical_kinds": canonical_kinds,
        "native_pointer": native_pointer,
        "roles": roles,
        "transformation_ids": transformation_ids,
        "contributors": contributors,
        "composite_identity": composite_identity,
        "source_pointer": source_pointer,
        "content_sha256": content_sha256,
        "content_utf8_byte_count": content_utf8_byte_count,
        "semantic_keys": semantic_keys,
        "parser_family": parser_family,
        "source_files": source_files,
        "output_ordinal": output_ordinal,
        "output_identity": output_identity,
        "source_slice_sha256": source_slice_sha256,
        "candidate_denominator": candidate_denominator,
        "omission_reason": omission_reason,
        "omission_severity": omission_severity,
    }
    entry.update({key: value for key, value in optional.items() if value is not None})
    return entry


def loss_entry(
    spec: MethodSpec,
    subject_id: str,
    requirement: str,
    source_family: str,
    target: str,
    loss_type: str,
    severity: str,
    basis: str,
    terminal: Terminal,
    *,
    fact_ids: list[str] | None = None,
    affected: int | None = None,
    denominator: int | None = None,
    null_reason: str | None = None,
    preserved: str = "",
    missing: str = "",
    method_consequence: str = "",
    study_consequence: str = "",
    mapping_status: str = "PARTIAL",
    scientific_mandatoryity: str = "MANDATORY",
    operational_mandatoryity: str = "MANDATORY",
    loss_scope: str | None = None,
) -> dict[str, Any]:
    entry = {
        "loss_id": stable_id("loss", spec.adapter_id, subject_id, requirement, loss_type, target),
        "adapter_id": spec.adapter_id,
        "treatment_id": spec.treatment_id,
        "subject_id": subject_id,
        "native_requirement_id": requirement,
        "scientific_mandatoryity": scientific_mandatoryity,
        "operational_mandatoryity": operational_mandatoryity,
        "parser_source_family": source_family,
        "parser_fact_ids": fact_ids or [],
        "native_target": target,
        "mapping_status": mapping_status,
        "loss_type": loss_type,
        "severity": severity,
        "evidence_basis": basis,
        "affected_count": affected,
        "denominator": denominator,
        "null_reason": null_reason,
        "information_preserved": preserved,
        "information_missing": missing,
        "method_consequence": method_consequence,
        "study_consequence": study_consequence,
        "terminal_decision": terminal.value,
    }
    if loss_scope is not None:
        entry["loss_scope"] = loss_scope
    return entry


def operation(operation_id: str, kind: str, inputs: list[str], rule: str, output: str) -> dict[str, Any]:
    return {"operation_id": operation_id, "kind": kind, "input_families": inputs, "rule": rule, "output": output}


class BaseAdapter(ABC):
    def __init__(self, spec: MethodSpec) -> None:
        self.spec = spec

    @abstractmethod
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        raise NotImplementedError
