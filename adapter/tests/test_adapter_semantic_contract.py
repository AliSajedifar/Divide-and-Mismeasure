from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from m2m_adapters.adapters.magnet import MagnetAdapter
from m2m_adapters.adapters.mo2om import Mo2oMAdapter, _remove_native_package_lines_v2
from m2m_adapters.adapters.monoembed import MonoEmbedAdapter
from m2m_adapters.core.contracts import EntityRecord, MethodSpec, Terminal
from m2m_adapters.core.governance import validate_document
from m2m_adapters.core.serialization import read_adjacency_npz


def _span(file_id: str, start: int, end: int | None = None) -> dict[str, Any]:
    return {
        "file_id": file_id,
        "start_utf8_byte": start,
        "end_utf8_byte": start + 1 if end is None else end,
    }


def _entity(
    canonical_id: str,
    path: str,
    start: int,
    *,
    kind: str,
    owner_id: str | None = None,
    qualified_name: str | None = None,
    signature: str | None = None,
    source: str = "",
    executable_kind: str | None = None,
    implicit: bool = False,
) -> EntityRecord:
    simple_name = signature.split("(", 1)[0] if signature else (qualified_name or canonical_id).split(".")[-1]
    alias = f"{qualified_name}.{signature}" if qualified_name and signature else qualified_name or simple_name
    return EntityRecord(
        canonical_id=canonical_id,
        native_alias=alias,
        simple_name=simple_name,
        path=path,
        start_utf8_byte=start,
        semantic_key=f"semantic:{canonical_id}",
        file_id=f"file:{path}",
        qualified_name=qualified_name,
        owner_id=owner_id,
        signature=signature,
        span=_span(f"file:{path}", start, start + len(source.encode("utf-8"))),
        exact_source_slice=source,
        origin="SOURCE_DECLARATION",
        implicit=implicit,
        entity_kind=kind,
        executable_kind=executable_kind,
    )


def _spec(key: str) -> MethodSpec:
    treatment = {
        "magnet": "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1",
        "mo2om": "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2",
        "monoembed": "MONOEMBED_CURR_TYPE_DOC_PARSER_ADAPTED_V1",
    }[key]
    return MethodSpec(
        key=key,
        display_name=key,
        adapter_id=f"{key.upper()}-ADAPTER-V1",
        adapter_version="1.2.0",
        treatment_id=treatment,
        default_terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
        artifacts=(),
    )


class ContractIndex:
    def __init__(
        self,
        *,
        types: list[EntityRecord] | None = None,
        executables: list[EntityRecord] | None = None,
        calls: list[dict[str, Any]] | None = None,
        source_files: list[dict[str, Any]] | None = None,
        families: dict[str, list[dict[str, Any]]] | None = None,
        extension_wrappers: list[dict[str, Any]] | None = None,
        owners: dict[str, str] | None = None,
    ) -> None:
        self.contract = SimpleNamespace(subject_id="subject-one")
        self._types = types or []
        self._executables = executables or []
        self._calls = calls or []
        self._source_files = source_files or []
        self._families = families or {}
        self._extension_wrappers = extension_wrappers or []
        self._owners = owners or {}

    def types(self) -> tuple[EntityRecord, ...]:
        return tuple(self._types)

    def executables(self) -> tuple[EntityRecord, ...]:
        return tuple(self._executables)

    def fields(self) -> tuple[EntityRecord, ...]:
        return ()

    def iter_family(self, name: str):  # type: ignore[no-untyped-def]
        yield from self._families.get(name, ())

    def iter_extension_payloads(self):  # type: ignore[no-untyped-def]
        yield from self._extension_wrappers

    def iter_extension_family(self, name: str):  # type: ignore[no-untyped-def]
        for wrapper in self._extension_wrappers:
            yield from wrapper.get("payload", {}).get(name, ())

    def source_files(
        self,
        included_only: bool = True,
        production_only: bool = True,
        include_content: bool = False,
    ):
        del included_only, production_only, include_content
        yield from self._source_files

    def iter_source_file_contents(
        self,
        *,
        content: str = "original",
        included_only: bool = True,
        production_only: bool = True,
        staging_root: Path | None = None,
    ):
        del content, included_only, production_only, staging_root
        for row in sorted(self._source_files, key=lambda item: str(item["path"]).encode("utf-8")):
            yield row, str(row["canonical_utf8_text"]).encode("utf-8")

    def owner_type_id(self, entity_id: str) -> str | None:
        return self._owners.get(entity_id)

    def local_call_occurrences(self):  # type: ignore[no-untyped-def]
        yield from self._calls

    def structural_relations(self, local_only: bool = False, kinds: set[str] | None = None):  # type: ignore[no-untyped-def]
        del local_only, kinds
        return iter(())

    def lexical(self, target_id: str | None = None):  # type: ignore[no-untyped-def]
        yield from (
            row
            for row in self._families.get("lexical_facts", ())
            if target_id is None or row.get("target_id") == target_id
        )

    def comments(self, target_id: str | None = None):  # type: ignore[no-untyped-def]
        yield from (
            row
            for row in self._families.get("comment_facts", ())
            if target_id is None or row.get("doc_target_id") == target_id
        )

    def annotations(self, target_id: str | None = None):  # type: ignore[no-untyped-def]
        del target_id
        return iter(())

    def resolution_counts(self) -> dict[str, int]:
        return {"RESOLVED_LOCAL": len(self._calls)}


def _base_entity(entity: EntityRecord) -> dict[str, Any]:
    return {
        "id": entity.canonical_id,
        "semantic_key": entity.semantic_key,
        "span": entity.span,
    }


def _call(ordinal: int, source: str, target: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    relation_id = f"relation:{ordinal}"
    site_id = f"site:{ordinal}"
    detail_id = f"invocation-detail:{ordinal}"
    span = _span("file:calls", ordinal * 10, ordinal * 10 + 3)
    relation = {"id": relation_id, "semantic_key": f"semantic:{relation_id}", "span": span}
    site = {"id": site_id, "semantic_key": f"semantic:{site_id}", "span": span}
    detail = {"id": detail_id, "semantic_key": f"semantic:{detail_id}", "span": span}
    return (
        {
            "id": relation_id,
            "relation_id": relation_id,
            "site_id": site_id,
            "source_id": source,
            "target_id": target,
            "kind": "METHOD_CALL",
            "invocation_kind": "METHOD_CALL",
            "resolution_status": "RESOLVED_LOCAL",
            "span": span,
            "parser_fact_ids": [relation_id, site_id, detail_id],
            "relation": relation,
            "site": site,
            "invocation_detail": detail,
        },
        site,
        detail,
    )


def test_mo2om_persists_half_open_ranges_gaps_and_complete_loss_atoms(tmp_path: Path) -> None:
    type_a = _entity("type:A", "src/A.java", 5, kind="TYPE", qualified_name="a.A", source="class A {}")
    type_b = _entity("type:B", "src/B.java", 5, kind="TYPE", qualified_name="b.B", source="class B {}")
    sources = [
        {"id": "file:B", "path": "src/B.java", "canonical_utf8_text": "package b;\nclass B {}\n"},
        {"id": "file:A", "path": "src/A.java", "canonical_utf8_text": " package a;\nclass A {}"},
    ]
    index = ContractIndex(
        types=[type_b, type_a],
        source_files=sources,
        families={
            "entities": [_base_entity(type_a), _base_entity(type_b)],
            "java_types": [
                {"entity_id": "type:A", "declaration_kind": "CLASS", "nesting_kind": "TOP_LEVEL"},
                {"entity_id": "type:B", "declaration_kind": "CLASS", "nesting_kind": "LOCAL"},
            ],
        },
    )
    output = tmp_path / "mo2om"
    result = Mo2oMAdapter(_spec("mo2om")).adapt(index, output, {})

    combined = (output / "OneFileSource.java").read_bytes()
    evidence = json.loads((output / "source-transformation-evidence.json").read_text(encoding="utf-8"))
    validate_document(evidence, "source-transformation-evidence-v3.schema.json", scientific=True)
    assert evidence["output_utf8_byte_count"] == len(combined)
    assert evidence["inserted_separator_gaps"] == [
        {
            "before_file_ordinal": 1,
            "output_start_utf8_byte": len(b"class A {}"),
            "output_end_utf8_byte": len(b"class A {}\n"),
        }
    ]
    for record in evidence["files"]:
        start = record["output_range"]["start_utf8_byte"]
        end = record["output_range"]["end_utf8_byte"]
        assert end - start == record["output_utf8_byte_count"]
        assert hashlib.sha256(combined[start:end]).hexdigest() == record["resulting_contribution_sha256"]
        assert record["final_combined_source_sha256"] == hashlib.sha256(combined).hexdigest()
        for removed in record["removed_lines"]:
            assert removed["input_range"]["end_utf8_byte"] > removed["input_range"]["start_utf8_byte"]

    assert {(row["native_requirement_id"], row["loss_type"]) for row in result.loss_entries} == {
        ("MO2OM-OMITTED-DECLARATION-KINDS", "NATIVE_DECLARATION_KIND_EXCLUDED"),
        ("MO2OM-GOVERNED-COMBINED-SOURCE", "PACKAGE_DECLARATION_REMOVAL"),
        ("MO2OM-SCOPE-DOCUMENT-MERGE", "SCOPE_AND_DOCUMENT_MERGE"),
        ("MO2OM-NESTED-DECLARATION-ABSORPTION", "NESTED_DECLARATION_ABSORPTION"),
        ("MO2OM-NATIVE-ALIAS-BIJECTION", "DUPLICATE_COLLISION"),
    }


def test_magnet_separates_lossless_occurrences_from_zero_diagonal_and_maps_all_evidence(tmp_path: Path) -> None:
    type_a = _entity("type:A", "src/A.java", 0, kind="TYPE", qualified_name="p.A", source="class A {}")
    type_b = _entity("type:B", "src/B.java", 0, kind="TYPE", qualified_name="p.B", source="class B {}")
    type_c = _entity("type:C", "src/C.java", 0, kind="TYPE", qualified_name="p.C", source="class C {}")
    exec_a = _entity(
        "exec:A",
        "src/A.java",
        10,
        kind="EXECUTABLE",
        owner_id="type:A",
        signature="a()",
        source="void a() {}",
        executable_kind="METHOD",
    )
    exec_b = _entity(
        "exec:B",
        "src/B.java",
        10,
        kind="EXECUTABLE",
        owner_id="type:B",
        signature="b()",
        source="void b() {}",
        executable_kind="METHOD",
    )
    exec_c = _entity(
        "exec:C",
        "src/C.java",
        10,
        kind="EXECUTABLE",
        owner_id="type:C",
        signature="C()",
        executable_kind="CONSTRUCTOR",
        implicit=True,
    )
    call_specs = [
        ("exec:A", "exec:B"),
        ("exec:A", "exec:B"),
        ("exec:B", "exec:A"),
        ("exec:B", "exec:B"),
        ("exec:C", "exec:C"),
    ]
    triples = [_call(ordinal, source, target) for ordinal, (source, target) in enumerate(call_specs)]
    calls = [triple[0] for triple in triples]
    sites = [triple[1] for triple in triples]
    details = [triple[2] for triple in triples]
    base_entities = [type_c, exec_b, type_a, exec_c, type_b, exec_a]
    owners = {
        "type:A": "type:A",
        "type:B": "type:B",
        "type:C": "type:C",
        "exec:A": "type:A",
        "exec:B": "type:B",
        "exec:C": "type:C",
    }
    index = ContractIndex(
        types=[type_c, type_b, type_a],
        executables=[exec_c, exec_b, exec_a],
        calls=calls,
        owners=owners,
        families={
            "entities": [_base_entity(entity) for entity in base_entities],
            "relations": [row["relation"] for row in calls],
            "invocation_sites": sites,
            "lexical_facts": [],
            "comment_facts": [],
        },
        extension_wrappers=[{"payload": {"invocation_details": details}}],
    )
    output = tmp_path / "magnet"
    result = MagnetAdapter(_spec("magnet")).adapt(index, output, {})

    adjacency = read_adjacency_npz(output / "adjacency.npz")
    np.testing.assert_array_equal(
        adjacency,
        np.array([[0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 0.0]]),
    )
    assert result.isolated_ids == ["exec:C"]
    with (output / "occurrences.csv").open(encoding="utf-8", newline="") as handle:
        occurrences = list(csv.DictReader(handle))
    assert [int(row["occurrence_ordinal"]) for row in occurrences] == list(range(5))
    assert [(row["source"], row["target"]) for row in occurrences].count(("exec:A", "exec:B")) == 2
    assert sum(row["source"] == row["target"] for row in occurrences) == 2

    contract = json.loads((output / "adapted-runner-contract.json").read_text(encoding="utf-8"))
    stats = contract["adjacency_contract"]
    assert stats["self_occurrence_diagonal_retained"] is False
    assert stats["accepted_occurrence_count"] == 5
    assert stats["unique_directed_pair_count"] == 4
    assert stats["unique_undirected_nonself_pair_count"] == 1
    assert stats["repeated_occurrence_count"] == 1
    assert stats["self_occurrence_count"] == 2
    assert contract["document_contract"]["empty_document_count"] == 1
    validate_document(contract, "adapted-runner-contract-v3.schema.json", scientific=True)
    assert contract["scientific_profile_id"] == "M2M_ADAPTER_PREINTEGRATION_V3"

    occurrence_mappings = [
        row
        for row in result.mapping_entries
        if row["native_artifact"] == "occurrences.csv" and row["mapping_status"] == "FULL"
    ]
    assert len(occurrence_mappings) == 5
    assert [row["native_pointer"] for row in occurrence_mappings] == [f"/occurrences/{ordinal}" for ordinal in range(5)]
    assert all(row["source_pointer"].startswith("/relations/") for row in occurrence_mappings)
    assert all(
        {"MAGNET-OCCURRENCES-001", "MAGNET-ADJACENCY-001"} == set(row["transformation_ids"])
        for row in occurrence_mappings
    )
    assert all(all("semantic_key" in contributor for contributor in row["contributors"]) for row in occurrence_mappings)
    kdm_null = [row for row in result.mapping_entries if row["roles"] == ["KDM_NATIVE_TARGET_ABSENT"]]
    assert len(kdm_null) == 3
    assert all(row["mapping_status"] == "UNSUPPORTED" for row in kdm_null)
    assert all(row["contributors"][0]["native_target"] is None for row in kdm_null)

    direction_loss = next(
        row for row in result.loss_entries if row["loss_type"] == "DIRECTION_AND_MULTIPLICITY_COLLAPSE"
    )
    self_loss = next(row for row in result.loss_entries if row["loss_type"] == "SELF_OCCURRENCE_COLLAPSE")
    document_loss = next(
        row for row in result.loss_entries if row["loss_type"] == "DOCUMENT_NATIVE_EMBEDDING_PARITY_UNVERIFIED"
    )
    assert (direction_loss["affected_count"], direction_loss["denominator"]) == (5, 5)
    assert (self_loss["affected_count"], self_loss["denominator"]) == (2, 5)
    assert (document_loss["affected_count"], document_loss["denominator"]) == (1, 3)


def test_monoembed_uses_real_canonical_entity_array_ordinals_for_source_pointers(tmp_path: Path) -> None:
    omitted = _entity("type:omitted", "src/Z.java", 2, kind="TYPE", source="class Z {}")
    type_b = _entity("type:B", "src/B.java", 2, kind="TYPE", qualified_name="p.B", source="class B {}")
    type_a = _entity("type:A", "src/A.java", 2, kind="TYPE", qualified_name="p.A", source="class A {}")
    index = ContractIndex(
        types=[type_b, omitted, type_a],
        families={"entities": [_base_entity(omitted), _base_entity(type_b), _base_entity(type_a)]},
    )

    result = MonoEmbedAdapter(_spec("monoembed")).adapt(index, tmp_path / "monoembed", {})
    mappings = {row["canonical_ids"][0]: row for row in result.mapping_entries}
    assert mappings["type:A"]["source_pointer"] == "/entities/2/exact_source_slice"
    assert mappings["type:B"]["source_pointer"] == "/entities/1/exact_source_slice"
    assert mappings["type:omitted"]["source_pointer"] == "/entities/0"
    assert mappings["type:A"]["contributors"][0]["source_pointer"] == "/entities/2/exact_source_slice"
    assert mappings["type:omitted"]["contributors"][0]["native_record_ordinal"] is None
    assert mappings["type:omitted"]["contributors"][0]["span"] == omitted.span
    assert mappings["type:omitted"]["native_pointer"] is None
    assert mappings["type:omitted"]["output_ordinal"] is None


@pytest.mark.parametrize("separator", ["\v", "\f", "\x85", "\u2028", "\u2029"])
def test_mo2om_unicode_separators_do_not_start_java_package_lines(separator: str) -> None:
    source = f"// one Java comment{separator}package hidden;\r\npackage real;\rclass A {{}}\n"
    transformed, removed = _remove_native_package_lines_v2(source)
    assert transformed == f"// one Java comment{separator}package hidden;\r\nclass A {{}}\n"
    assert len(removed) == 1
    assert removed[0].original_line_number == 2
    assert (
        source.encode("utf-8")[removed[0].input_start_utf8_byte : removed[0].input_end_utf8_byte] == b"package real;\r"
    )


def test_magnet_display_aliases_join_exact_owner_and_do_not_merge_signatures(tmp_path: Path) -> None:
    from dataclasses import replace

    owner_a = _entity("type:A", "A.java", 0, kind="TYPE", qualified_name="p.A")
    owner_b = _entity("type:B", "B.java", 0, kind="TYPE", qualified_name="p.B")
    anonymous = _entity("type:anon", "C.java", 0, kind="TYPE")
    methods = [
        _entity(
            "exec:1", "A.java", 1, kind="EXECUTABLE", owner_id="type:A", signature="work()", executable_kind="METHOD"
        ),
        _entity(
            "exec:2", "A.java", 2, kind="EXECUTABLE", owner_id="type:A", signature="work(int)", executable_kind="METHOD"
        ),
        _entity(
            "exec:3", "B.java", 1, kind="EXECUTABLE", owner_id="type:B", signature="work()", executable_kind="METHOD"
        ),
        _entity(
            "exec:4", "C.java", 1, kind="EXECUTABLE", owner_id="type:anon", signature="work()", executable_kind="METHOD"
        ),
    ]
    methods = [replace(row, native_alias=row.signature or "") for row in methods]
    index = ContractIndex(types=[owner_a, owner_b, anonymous], executables=methods)
    result = MagnetAdapter(_spec("magnet")).adapt(index, tmp_path, {})
    contract = json.loads((tmp_path / "adapted-runner-contract.json").read_text())
    validate_document(contract, "adapted-runner-contract-v3.schema.json", scientific=True)
    adjacency = contract["adjacency_contract"]
    assert adjacency["axis_alias_collision_groups"] == [
        {"dotted_alias": "p.A.work", "canonical_ids": ["exec:1", "exec:2"], "native_axis_ordinals": [0, 1]}
    ]
    assert adjacency["dotted_alias_absent_canonical_ids"] == ["exec:4"]
    assert [row.canonical_id for row in result.entities] == ["exec:1", "exec:2", "exec:3", "exec:4"]
    altered = json.loads(json.dumps(contract))
    altered["adjacency_contract"]["self_occurrence_diagonal_retained"] = True
    with pytest.raises(ValueError):
        validate_document(altered, "adapted-runner-contract-v3.schema.json", scientific=True)
    altered = json.loads(json.dumps(contract))
    altered["document_contract"]["invented"] = True
    with pytest.raises(ValueError):
        validate_document(altered, "adapted-runner-contract-v3.schema.json", scientific=True)
