from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from m2m_adapters.core.contracts import ParserPackageError, SubjectContract
from m2m_adapters.core.indexes import SubjectIndex


def _resolution(status: str, target: str | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {
        "requested": True,
        "attempted": True,
        "status": status,
        "candidates": [],
        "diagnostic_ids": [],
    }
    if target is not None:
        value["target"] = {"reference_kind": "LOCAL", "stable_id": target}
    return value


def _source(file_id: str, path: str, text: str) -> dict[str, Any]:
    raw = text.encode("utf-8")
    return {
        "id": file_id,
        "semantic_key": f"key:{file_id}",
        "source_root_id": "root:1",
        "path": path,
        "original_hash": hashlib.sha256(raw).hexdigest(),
        "original_byte_length": len(raw),
        "encoding": "UTF-8",
        "original_content_base64": base64.b64encode(raw).decode("ascii"),
        "canonical_utf8_length": len(raw),
        "canonical_utf8_text": text,
        "source_set_role": "PRODUCTION",
        "origin": "HANDWRITTEN",
        "component_role": "APPLICATION",
        "inclusion_state": "INCLUDED",
        "parse_status": "PARSED_FULL",
        "diagnostic_ids": [],
        "requirement_refs": [],
    }


def _entity(
    entity_id: str,
    kind: str,
    name: str,
    file_id: str,
    start: int,
    owner: str | None = None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": entity_id,
        "semantic_key": f"key:{entity_id}",
        "kind": kind,
        "name": name,
        "file_id": file_id,
        "span": {"file_id": file_id, "start_utf8_byte": start},
        "exact_source_slice": name,
        "origin": "HANDWRITTEN",
        "inclusion_state": "INCLUDED",
        "requirement_refs": [],
        "extension_refs": [],
    }
    if kind == "TYPE":
        value["qualified_name"] = f"example.{name}"
    if owner is not None:
        value["owner_id"] = owner
    return value


def _contract(tmp_path: Path) -> SubjectContract:
    canonical_path = tmp_path / "canonical.json"
    extension_path = tmp_path / "extension.json"
    canonical = {
        "source_files": [
            _source("file:z", "z/Z.java", "class Z {}\n"),
            _source("file:a", "a/A.java", "class A {}\n"),
        ],
        "source_roots": [
            {
                "id": "root:1",
                "semantic_key": "key:root",
                "build_unit_id": "build:1",
                "path": "src",
                "source_set_role": "PRODUCTION",
                "origin": "DECLARED_BUILD",
                "inclusion_state": "INCLUDED",
                "requirement_refs": [],
            }
        ],
        "entities": [
            _entity("type:z", "TYPE", "Z", "file:z", 0),
            _entity("type:a", "TYPE", "A", "file:a", 0),
            _entity("exec:z", "EXECUTABLE", "z", "file:z", 1, "type:z"),
            _entity("exec:a", "EXECUTABLE", "a", "file:a", 1, "type:a"),
            _entity("field:a", "FIELD", "value", "file:a", 2, "type:a"),
        ],
        "java_types": [
            {"entity_id": "type:z", "declaration_kind": "CLASS"},
            {"entity_id": "type:a", "declaration_kind": "CLASS"},
        ],
        "executables": [
            {
                "entity_id": "exec:z",
                "owner_type_id": "type:z",
                "declaration_signature": "z()",
                "implicit": False,
            },
            {
                "entity_id": "exec:a",
                "owner_type_id": "type:a",
                "declaration_signature": "a()",
                "implicit": False,
            },
        ],
        "fields": [
            {
                "entity_id": "field:a",
                "owner_type_id": "type:a",
                "declared_type": _resolution("RESOLVED_EXTERNAL"),
            }
        ],
        "invocation_sites": [
            {
                "id": "site:local",
                "caller_id": "exec:z",
                "file_id": "file:z",
                "kind": "METHOD_CALL",
                "span": {"file_id": "file:z", "start_utf8_byte": 2},
                "exact_source_slice": "a()",
                "declared_target": _resolution("RESOLVED_LOCAL", "exec:a"),
                "requirement_refs": [],
            },
            {
                "id": "site:weak",
                "caller_id": "exec:z",
                "file_id": "file:z",
                "kind": "METHOD_CALL",
                "span": {"file_id": "file:z", "start_utf8_byte": 3},
                "exact_source_slice": "missing()",
                "declared_target": _resolution("UNRESOLVED"),
                "requirement_refs": [],
            },
        ],
        "relations": [
            {
                "id": "relation:local",
                "semantic_key": "key:relation:local",
                "kind": "INVOKES_DECLARED",
                "source_id": "exec:z",
                "site_id": "site:local",
                "occurrence_index": 0,
                "target_reference": {"reference_kind": "LOCAL", "stable_id": "exec:a"},
                "declared_target": _resolution("RESOLVED_LOCAL", "exec:a"),
                "requirement_refs": [],
            },
            {
                "id": "relation:weak",
                "semantic_key": "key:relation:weak",
                "kind": "INVOKES_DECLARED",
                "source_id": "exec:z",
                "site_id": "site:weak",
                "occurrence_index": 0,
                "target_reference": {"reference_kind": "UNRESOLVED", "descriptor": "missing"},
                "declared_target": _resolution("UNRESOLVED"),
                "requirement_refs": [],
            },
        ],
        "annotation_facts": [],
        "lexical_facts": [],
        "comment_facts": [],
        "diagnostics": [],
    }
    canonical_path.write_text(json.dumps(canonical, separators=(",", ":")), encoding="utf-8")
    payload = {
        "invocation_details": [
            {
                "id": "detail:local",
                "semantic_key": "key:detail:local",
                "base_invocation_site_id": "site:local",
                "exact_kind": "METHOD_INVOCATION",
                "requirement_refs": [],
            },
            {
                "id": "detail:weak",
                "semantic_key": "key:detail:weak",
                "base_invocation_site_id": "site:weak",
                "exact_kind": "METHOD_INVOCATION",
                "requirement_refs": [],
            },
        ],
        "structural_relations": [
            {
                "id": "struct:local",
                "semantic_key": "key:struct:local",
                "kind": "FIELD_TYPE",
                "source_declaration_id": "field:a",
                "requested_target": "Z",
                "resolution_status": "RESOLVED_LOCAL",
                "resolved_target": "type:z",
                "span": {"file_id": "file:a", "start_utf8_byte": 2},
                "exact_source_slice": "Z",
                "terminal": "EMITTED",
                "diagnostic_ids": [],
                "requirement_refs": [],
            },
            {
                "id": "struct:weak",
                "semantic_key": "key:struct:weak",
                "kind": "FIELD_TYPE",
                "source_declaration_id": "field:a",
                "requested_target": "Missing",
                "resolution_status": "RECOVERED_PARTIAL",
                "resolved_target": "type:z",
                "span": {"file_id": "file:a", "start_utf8_byte": 3},
                "exact_source_slice": "Missing",
                "terminal": "UNRESOLVED_TERMINAL",
                "diagnostic_ids": [],
                "requirement_refs": [],
            },
        ],
        "annotation_targets": [],
        "declarations": [],
        "native_candidate_universe": [],
        "coverage_families": [],
        "requirement_refs": [],
    }
    extension_path.write_text(
        json.dumps({"extensions": [{"id": "extension:1", "payload": payload}]}),
        encoding="utf-8",
    )
    manifest = {
        "subject_id": "fixture",
        "semantic": {"primary_repetition": 1},
        "available_fact_families": [*canonical, *payload],
    }
    return SubjectContract(
        root=tmp_path,
        catalog={},
        catalog_entry={},
        manifest=manifest,
        canonical_path=canonical_path,
        extension_path=extension_path,
        package_manifest_path=canonical_path,
        package_integrity_path=canonical_path,
        base_schema_path=canonical_path,
        extension_schema_path=extension_path,
        export_integrity={},
    )


def test_identity_owners_calls_and_weak_resolution_are_loss_aware(tmp_path: Path) -> None:
    index = SubjectIndex(_contract(tmp_path))
    assert index.type_order == ("type:a", "type:z")
    assert index.owner_type_id("exec:a") == "type:a"
    assert index.owner_type_id("field:a") == "type:a"

    calls = list(index.local_call_occurrences())
    assert len(calls) == 1
    assert calls[0]["source_type_id"] == "type:z"
    assert calls[0]["target_type_id"] == "type:a"
    assert calls[0]["invocation_kind"] == "METHOD_INVOCATION"

    structural = list(index.structural_relations())
    assert structural[0]["target_id"] == "type:z"
    weak = next(row for row in structural if row["resolution_status"] == "RECOVERED_PARTIAL")
    assert weak["target_id"] is None
    counts = index.resolution_counts()
    assert counts["UNRESOLVED"] == 1
    assert counts["RECOVERED_PARTIAL"] == 1
    assert counts["RESOLVED_LOCAL"] == 2


@pytest.mark.parametrize(
    ("replacement", "message"),
    [
        ("type:absent", "absent canonical endpoint"),
        ("exec:a", "expected 'TYPE'"),
    ],
)
def test_consumed_local_structural_target_fails_closed_without_identity_repair(
    tmp_path: Path,
    replacement: str,
    message: str,
) -> None:
    contract = _contract(tmp_path)
    extension = json.loads(contract.extension_path.read_text(encoding="utf-8"))
    structural = extension["extensions"][0]["payload"]["structural_relations"]
    structural[0]["resolved_target"] = replacement
    contract.extension_path.write_text(json.dumps(extension), encoding="utf-8")

    with pytest.raises(ParserPackageError, match=message):
        list(SubjectIndex(contract).structural_relations(kinds={"FIELD_TYPE"}))


def test_source_content_iteration_is_path_ordered_and_hash_checked(tmp_path: Path) -> None:
    index = SubjectIndex(_contract(tmp_path))
    files = list(index.iter_source_file_contents(content="original"))
    assert [metadata["path"] for metadata, _ in files] == ["a/A.java", "z/Z.java"]
    assert [content for _, content in files] == [b"class A {}\n", b"class Z {}\n"]
    assert all(metadata["byte_preserving"] for metadata, _ in files)
