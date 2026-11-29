from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from m2m_adapters.adapters.data_centric import DataCentricAdapter
from m2m_adapters.core.contracts import EntityRecord, MethodSpec, Terminal
from m2m_adapters.registry import get_method

EXPECTED_LOSS_PAIRS = {
    ("DCP-ORM-DEFAULTS", "ORM_DEFAULTS_SUPPRESSED"),
    ("DCP-DATABASE-RELATIONSHIPS", "DATABASE_RELATIONSHIP_SEMANTICS_LOSS"),
    ("DCP-UNMAPPED-DATABASE-OBJECTS", "UNMAPPED_DATABASE_OBJECTS_UNKNOWN"),
    ("DCP-DATABASE-AUTHORITY", "DATABASE_AUTHORITY_AND_COMPLETENESS_UNVERIFIED"),
    ("DCP-PK-NAME-COLLISION", "GLOBAL_PRIMARY_KEY_NAME_COLLISION"),
    ("DCP-SAME-TABLE-ALIAS-AGGREGATION", "COLUMN_JOINCOLUMN_ALIAS_AGGREGATION"),
    ("DCP-NATIVE-INSERTION-ORDER", "NATIVE_INSERTION_ORDER_UNAVAILABLE"),
}


def _spec() -> MethodSpec:
    return MethodSpec(
        key="data-centric",
        display_name="Data-Centric Process",
        adapter_id="DCP-TEST-ADAPTER",
        adapter_version="1.2.0",
        treatment_id="DCP-TEST-TREATMENT",
        default_terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
        artifacts=(),
    )


def _span(file_id: str, start: int) -> dict[str, Any]:
    return {"file_id": file_id, "start_utf8_byte": start, "end_utf8_byte": start + 1}


def _entity(
    canonical_id: str,
    *,
    kind: str,
    owner_id: str | None = None,
    ordinal: int = 0,
) -> EntityRecord:
    path = f"src/{canonical_id.replace(':', '_')}.java"
    file_id = f"file:{canonical_id}"
    return EntityRecord(
        canonical_id=canonical_id,
        native_alias=canonical_id,
        simple_name=canonical_id.rsplit(":", 1)[-1],
        path=path,
        start_utf8_byte=ordinal + 1,
        semantic_key=f"semantic:{canonical_id}",
        file_id=file_id,
        qualified_name=f"example.{canonical_id.rsplit(':', 1)[-1]}" if kind == "TYPE" else None,
        owner_id=owner_id,
        span=_span(file_id, ordinal + 1),
        origin="SOURCE_DECLARATION",
        entity_kind=kind,
        source_order_ordinal=ordinal,
    )


def _annotation(
    identifier: str,
    target_id: str,
    kind: str,
    name: str | None = None,
    *,
    status: str = "RESOLVED_EXTERNAL",
    descriptor: str | None = None,
    origin: str = "EXPLICIT",
) -> dict[str, Any]:
    exact_descriptor = descriptor or f"jakarta.persistence.{kind}"
    members: list[dict[str, Any]] = []
    if name is not None:
        member_descriptor = f"{exact_descriptor}.name()"
        members.append(
            {
                "member_name": "name",
                "origin": origin,
                "raw_value": json.dumps(name),
                "normalized_value": {
                    "kind": "LITERAL",
                    "literal_kind": "STRING",
                    "canonical_value": name,
                },
                "resolution": {
                    "attempted": True,
                    "descriptor": member_descriptor,
                    "status": status,
                    "target": {"descriptor": member_descriptor},
                },
            }
        )
    return {
        "id": identifier,
        "target_id": target_id,
        "annotation_type": {
            "attempted": True,
            "descriptor": exact_descriptor,
            "status": status,
            "target": {"descriptor": exact_descriptor},
        },
        "member_values": members,
        "span": _span("file:annotations", len(identifier)),
    }


class ContractIndex:
    def __init__(
        self,
        *,
        types: Iterable[EntityRecord],
        fields: Iterable[EntityRecord] = (),
        annotations: Iterable[dict[str, Any]] = (),
        subject_id: str = "dcp-contract-subject",
    ) -> None:
        self.contract = SimpleNamespace(subject_id=subject_id)
        self.type_rows = list(types)
        self.field_rows = list(fields)
        self.annotation_rows = list(annotations)
        self.owners = {
            field.canonical_id: field.owner_id for field in self.field_rows if isinstance(field.owner_id, str)
        }
        self.families: dict[str, list[dict[str, Any]]] = {
            "entities": [
                {"id": entity.canonical_id, "kind": entity.entity_kind, "semantic_key": entity.semantic_key}
                for entity in [*self.type_rows, *self.field_rows]
            ],
            "source_roots": [],
            "scope_decisions": [],
        }

    def types(self) -> tuple[EntityRecord, ...]:
        return tuple(self.type_rows)

    def fields(self) -> tuple[EntityRecord, ...]:
        return tuple(self.field_rows)

    def executables(self) -> tuple[EntityRecord, ...]:
        # This fixture deliberately contains only TYPE and FIELD entities.
        return ()

    def annotations(self, target_id: str | None = None) -> Iterator[dict[str, Any]]:
        yield from (row for row in self.annotation_rows if target_id is None or row.get("target_id") == target_id)

    def iter_family(self, name: str) -> Iterator[dict[str, Any]]:
        yield from self.families.get(name, ())

    def owner_type_id(self, entity_id: str) -> str | None:
        return self.owners.get(entity_id)

    def source_files(
        self,
        included_only: bool = True,
        production_only: bool = True,
        include_content: bool = False,
    ) -> Iterator[dict[str, Any]]:
        del included_only, production_only, include_content
        return iter(())


def _resolve_pointer(document: Any, pointer: str) -> Any:
    current = document
    if pointer == "":
        return current
    assert pointer.startswith("/")
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        current = current[int(token)] if isinstance(current, list) else current[token]
    return current


def _losses_by_requirement(result: Any) -> dict[str, dict[str, Any]]:
    pairs = {(row["native_requirement_id"], row["loss_type"]) for row in result.loss_entries}
    assert pairs == EXPECTED_LOSS_PAIRS
    assert len(result.loss_entries) == len(EXPECTED_LOSS_PAIRS)
    return {row["native_requirement_id"]: row for row in result.loss_entries}


def test_dcp_unnamed_table_annotation_and_unannotated_field_remain_evidence(tmp_path: Path) -> None:
    entity = _entity("type:A", kind="TYPE")
    field = _entity("field:plain", kind="FIELD", owner_id=entity.canonical_id)
    index = ContractIndex(
        types=[entity],
        fields=[field],
        annotations=[
            _annotation("ann:entity", entity.canonical_id, "Entity"),
            _annotation("ann:table", entity.canonical_id, "Table"),
        ],
    )
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})
    inventory = json.loads((tmp_path / "dcp-evidence-inventory.json").read_text())
    assert inventory["universes"]["explicit_table_annotations"] == {
        "count": 1,
        "annotation_ids": ["ann:table"],
        "canonical_ids": ["type:A"],
    }
    assert inventory["universes"]["explicit_table_names"]["count"] == 0
    assert inventory["universes"]["entity_owned_fields"] == {"count": 1, "canonical_ids": ["field:plain"]}
    stored = inventory["gates"][0]["fields"][0]
    assert stored["evidence_status"] == "NO_EXPLICIT_COLUMN_JOIN_OR_ID"
    assert stored["missing_requirements"] == []
    omissions = [row for row in result.mapping_entries if row.get("omission_reason") == "NO_EXPLICIT_COLUMN_JOIN_OR_ID"]
    assert len(omissions) == 1
    assert omissions[0]["source_pointer"] == "/entities/1"
    assert _resolve_pointer(inventory, omissions[0]["native_pointer"]) == stored
    assert not (tmp_path / "data.json").exists()


def test_dcp_global_failure_is_mapped_and_empty_mandatory_carriers_are_absent(tmp_path: Path) -> None:
    from m2m_adapters.core.requirement_evidence import collect_requirement_observations

    index = ContractIndex(types=[_entity("type:A", kind="TYPE")])
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})
    failures = [row for row in result.mapping_entries if row.get("roles") == ["MANDATORY_GATE_FAILURE"]]
    assert len(failures) == 1
    assert failures[0]["canonical_ids"] == []
    assert failures[0]["source_pointer"] == "/annotation_facts"
    assert failures[0]["native_pointer"] == "/defects/0"
    assert failures[0]["output_ordinal"] == 0
    observations = collect_requirement_observations("data-centric", index, result, tmp_path)
    for atom in ("A3-DCP-M02", "A3-DCP-M03"):
        assert observations[atom]["disposition"] == "ABSENT"
        assert observations[atom]["numerator"] == observations[atom]["denominator"] == 0
    assert observations["A3-DCP-M12"]["disposition"] == "ABSENT"
    assert observations["A3-DCP-M08"]["disposition"] == "ABSENT"
    assert observations["V3-DCP-FAILED-GATE-MAPPINGS"]["numerator"] == 1


def test_dcp_column_coverage_does_not_depend_on_missing_primary_key(tmp_path: Path) -> None:
    from m2m_adapters.core.requirement_evidence import collect_requirement_observations

    entity = _entity("type:A", kind="TYPE")
    field = _entity("field:column", kind="FIELD", owner_id=entity.canonical_id)
    table = _annotation("ann:table", entity.canonical_id, "Table", "table_a")
    suppressed = _annotation("ann:suppressed", entity.canonical_id, "Table", "ignored", origin="DEFAULT")
    table["member_values"].extend(suppressed["member_values"])
    index = ContractIndex(
        types=[entity],
        fields=[field],
        annotations=[
            _annotation("ann:entity", entity.canonical_id, "Entity"),
            table,
            _annotation("ann:column", field.canonical_id, "Column", "value"),
        ],
    )
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})
    observations = collect_requirement_observations("data-centric", index, result, tmp_path)
    assert observations["A3-DCP-M02"]["disposition"] == "SATISFIED"
    assert observations["A3-DCP-M02"]["numerator"] == observations["A3-DCP-M02"]["denominator"] == 1
    evidence = [row for row in result.mapping_entries if row["roles"] == ["ANNOTATION_EVIDENCE"]]
    table_evidence = next(row for row in evidence if row["parser_fact_ids"] == ["ann:table"])
    assert {row["member_source_pointer"] for row in table_evidence["contributors"]} == {
        "/annotation_facts/1/member_values/0",
        "/annotation_facts/1/member_values/1",
    }


def test_dcp_source_file_mapping_uses_raw_array_ordinal_and_source_path(tmp_path: Path) -> None:
    import base64
    import hashlib

    index = _complete_fixture()
    raw = b"class A {}\r\n"
    source = {
        "id": "file:source",
        "path": "src/A.java",
        "inclusion_state": "INCLUDED",
        "source_set_role": "PRODUCTION",
        "original_content_base64": base64.b64encode(raw).decode(),
        "original_byte_length": len(raw),
        "original_hash": hashlib.sha256(raw).hexdigest(),
        "source_root_id": "root:main",
        "encoding": "UTF-8",
    }
    index.families["source_files"] = [{"id": "file:excluded", "path": "test/Test.java"}, source]
    index.source_files = lambda **kwargs: iter([source])  # type: ignore[method-assign]
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})
    mapping = next(row for row in result.mapping_entries if row["roles"] == ["GOVERNED_SOURCE_FILE"])
    assert mapping["source_pointer"] == "/source_files/1"
    assert mapping["source_files"] == ["src/A.java"]
    assert mapping["contributors"][0]["native_pointer"] == ""
    assert (tmp_path / "governed-source-view/src/A.java").read_bytes() == raw


def _complete_fixture() -> ContractIndex:
    type_a = _entity("type:A", kind="TYPE", ordinal=0)
    type_b = _entity("type:B", kind="TYPE", ordinal=1)
    unrelated = _entity("type:Unrelated", kind="TYPE", ordinal=2)
    a_id = _entity("field:A.id", kind="FIELD", owner_id=type_a.canonical_id, ordinal=0)
    a_owner = _entity("field:A.owner", kind="FIELD", owner_id=type_a.canonical_id, ordinal=1)
    b_id = _entity("field:B.id", kind="FIELD", owner_id=type_b.canonical_id, ordinal=0)
    annotations = [
        _annotation("ann:A:entity", type_a.canonical_id, "Entity"),
        _annotation("ann:A:table", type_a.canonical_id, "Table", "a_table"),
        _annotation("ann:A:id-column", a_id.canonical_id, "Column", "id"),
        _annotation("ann:A:id", a_id.canonical_id, "Id"),
        _annotation("ann:A:owner-column", a_owner.canonical_id, "Column", "owner_id"),
        _annotation("ann:A:owner-join", a_owner.canonical_id, "JoinColumn", "OWNER_ID"),
        _annotation("ann:B:entity", type_b.canonical_id, "Entity"),
        _annotation("ann:B:table", type_b.canonical_id, "Table", "b_table"),
        _annotation("ann:B:id-column", b_id.canonical_id, "Column", "id"),
        _annotation("ann:B:id", b_id.canonical_id, "Id"),
    ]
    return ContractIndex(
        types=[unrelated, type_b, type_a],
        fields=[a_owner, b_id, a_id],
        annotations=annotations,
    )


def test_dcp_emission_has_exact_universes_direct_mappings_and_seven_loss_atoms(tmp_path: Path) -> None:
    index = _complete_fixture()
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})

    assert result.terminal is Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT
    assert result.coverage_overrides["parser_candidate_entities"] == 2
    assert result.coverage_overrides["dcp_parser_type_entities"] == 3
    assert result.coverage_overrides["dcp_orm_candidate_entities"] == 2
    assert result.coverage_overrides["dcp_treatment_admitted_entities"] == 2
    assert [row.canonical_id for row in result.entities] == ["type:A", "type:B"]

    data = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    assert list(data) == ["a_table", "b_table"]
    assert data["a_table"] == {
        "columns": ["id", "owner_id"],
        "primaryKey": "id",
        "foreignKeys": ["OWNER_ID"],
    }
    inventory = json.loads((tmp_path / "dcp-evidence-inventory.json").read_text(encoding="utf-8"))
    assert inventory["schema_version"] == "m2m-adapter-dcp-evidence-inventory-v3"
    assert inventory["scientific_profile_id"] == "M2M_ADAPTER_PREINTEGRATION_V3"
    assert inventory["universes"]["parser_types"]["count"] == 3
    assert inventory["universes"]["explicit_orm_entities"]["count"] == 2
    assert inventory["universes"]["explicit_table_annotations"]["count"] == 2
    assert inventory["universes"]["partial_table_evidence"]["count"] == 2
    assert inventory["universes"]["treatment_eligible_tables"]["count"] == 2
    assert inventory["universes"]["emitted_tables"]["count"] == 2
    assert inventory["counts"]["failed_mandatory_gates"] == 0
    assert inventory["failed_mandatory_gate_counts"] == {}
    assert inventory["counts"]["explicit_join_column_names"] == 1
    assert inventory["counts"]["global_repeated_primary_key_name_entities"] == 2
    assert inventory["counts"]["same_table_column_join_alias_overlaps"] == 1

    roles = [row["roles"] for row in result.mapping_entries]
    assert roles.count(["ENTITY"]) == 2
    assert roles.count(["TABLE"]) == 2
    assert roles.count(["PRIMARY_KEY"]) == 2
    assert roles.count(["FIELD", "FOREIGN_KEY"]) == 1
    assert any(row["native_pointer"] == "/a_table/primaryKey" for row in result.mapping_entries)
    assert any(row["native_pointer"] == "/a_table/foreignKeys/0" for row in result.mapping_entries)
    assert all("parser_family" in row for row in result.mapping_entries)
    assert all("source_files" in row for row in result.mapping_entries)
    table_ordinals = {"/a_table": 0, "/b_table": 1}
    for row in result.mapping_entries:
        if row["native_artifact"] != "data.json":
            continue
        pointer = row["native_pointer"]
        if row["roles"] in (["ENTITY"], ["TABLE"]):
            assert row["output_ordinal"] == table_ordinals[pointer]
        elif row["roles"] == ["PRIMARY_KEY"]:
            assert row["output_ordinal"] == 0
        else:
            assert row["output_ordinal"] == int(pointer.rsplit("/", 1)[-1])
    canonical = {
        "entities": index.families["entities"],
        "annotation_facts": index.annotation_rows,
        "source_files": [],
    }
    for row in result.mapping_entries:
        assert _resolve_pointer(canonical, row["source_pointer"]) is not None
        for contributor in row.get("contributors", []):
            assert contributor.get("semantic_key") or row["canonical_kinds"] == ["FILE"]
            if contributor.get("source_pointer") is not None:
                assert _resolve_pointer(canonical, contributor["source_pointer"]) is not None

    losses = _losses_by_requirement(result)
    relationship = losses["DCP-DATABASE-RELATIONSHIPS"]
    assert relationship["severity"] == "S4_CRITICAL"
    assert relationship["evidence_basis"] == "UNKNOWN"
    assert relationship["affected_count"] is relationship["denominator"] is None
    assert "1 exact explicit JoinColumn" in relationship["information_preserved"]
    assert losses["DCP-PK-NAME-COLLISION"]["affected_count"] == 2
    assert losses["DCP-PK-NAME-COLLISION"]["denominator"] == 2
    assert losses["DCP-SAME-TABLE-ALIAS-AGGREGATION"]["affected_count"] == 1
    assert losses["DCP-SAME-TABLE-ALIAS-AGGREGATION"]["denominator"] == 1
    assert losses["DCP-NATIVE-INSERTION-ORDER"]["evidence_basis"] == "UNKNOWN"


def test_dcp_full_gate_aggregates_every_entity_failure_and_keeps_null_native_traceability(
    tmp_path: Path,
) -> None:
    type_a = _entity("type:A", kind="TYPE", ordinal=0)
    type_b = _entity("type:B", kind="TYPE", ordinal=1)
    field_a = _entity("field:A.id", kind="FIELD", owner_id=type_a.canonical_id, ordinal=0)
    field_b = _entity("field:B.id", kind="FIELD", owner_id=type_b.canonical_id, ordinal=0)
    annotations = [
        _annotation("ann:A:entity", type_a.canonical_id, "Entity"),
        _annotation("ann:A:table", type_a.canonical_id, "Table", "a_table"),
        _annotation("ann:A:id", field_a.canonical_id, "Id"),
        _annotation("ann:B:entity", type_b.canonical_id, "Entity"),
        _annotation("ann:B:table", type_b.canonical_id, "Table", "b_table"),
        _annotation("ann:B:id", field_b.canonical_id, "Id"),
    ]
    index = ContractIndex(types=[type_a, type_b], fields=[field_a, field_b], annotations=annotations)
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})

    assert result.terminal is Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
    assert not (tmp_path / "data.json").exists()
    assert result.coverage_overrides["parser_candidate_entities"] == 2
    assert result.coverage_overrides["dcp_parser_type_entities"] == 2
    assert result.coverage_overrides["dcp_evidence_admitted_entities"] == 2
    assert result.coverage_overrides["dcp_treatment_admitted_entities"] == 0
    assert [row.canonical_id for row in result.entities] == ["type:A", "type:B"]
    failure = json.loads((tmp_path / "structured-failure.json").read_text(encoding="utf-8"))
    assert "evaluated_gate_defects=4" in failure["evidence"]
    defect_rows = [row for row in failure["evidence"] if row.startswith("gate_defect[")]
    assert len(defect_rows) == 4
    assert any("entity=type:A" in row for row in defect_rows)
    assert any("entity=type:B" in row for row in defect_rows)

    assert result.mapping_entries
    inventory = json.loads((tmp_path / "dcp-evidence-inventory.json").read_text(encoding="utf-8"))
    assert inventory["universes"]["partial_table_evidence"]["count"] == 2
    assert inventory["universes"]["treatment_eligible_tables"]["count"] == 0
    assert inventory["universes"]["emitted_tables"]["count"] == 0
    assert inventory["counts"]["failed_mandatory_gates"] == 4
    assert sum(inventory["failed_mandatory_gate_counts"].values()) == 4
    assert {row["native_artifact"] for row in result.mapping_entries} == {"dcp-evidence-inventory.json"}
    assert all(row["native_location"].startswith(("/gates/", "/defects/")) for row in result.mapping_entries)
    canonical = {"entities": index.families["entities"], "annotation_facts": annotations}
    for row in result.mapping_entries:
        assert _resolve_pointer(canonical, row["source_pointer"]) is not None
        assert row["mapping_status"] == ("FULL" if row["roles"] == ["ANNOTATION_EVIDENCE"] else "UNSUPPORTED")
        assert _resolve_pointer(inventory, row["native_pointer"]) is not None
        assert all(contributor["native_artifact"] is None for contributor in row["contributors"])
        assert all(contributor["native_pointer"] is None for contributor in row["contributors"])
        assert all(contributor["native_value"] is None for contributor in row["contributors"])
    _losses_by_requirement(result)


def test_dcp_absent_entity_universe_maps_every_parser_type_without_fabricating_native_rows(
    tmp_path: Path,
) -> None:
    types = [_entity(f"type:{name}", kind="TYPE", ordinal=ordinal) for ordinal, name in enumerate("ABC")]
    index = ContractIndex(types=types)
    result = DataCentricAdapter(_spec()).adapt(index, tmp_path, {})

    assert result.terminal is Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
    assert result.entity_kind == "NONE"
    assert result.entities == []
    assert result.coverage_overrides["parser_candidate_entities"] == 0
    assert result.coverage_overrides["dcp_parser_type_entities"] == 3
    assert result.coverage_overrides["dcp_evidence_coverage_status"] == "ABSENT_FROM_FROZEN_PARSER"
    assert len(result.mapping_entries) == 4
    omitted = [row for row in result.mapping_entries if row["mapping_status"] == "OMITTED"]
    assert len(omitted) == 3
    assert {row["canonical_ids"][0] for row in omitted} == {row.canonical_id for row in types}
    failed = [row for row in result.mapping_entries if row["roles"] == ["MANDATORY_GATE_FAILURE"]]
    assert len(failed) == 1 and failed[0]["canonical_ids"] == []
    assert all(row["native_artifact"] == "dcp-evidence-inventory.json" for row in result.mapping_entries)
    assert all(row["contributors"][0]["native_value"] is None for row in omitted)
    inventory = json.loads((tmp_path / "dcp-evidence-inventory.json").read_text(encoding="utf-8"))
    assert inventory["universes"]["explicit_orm_entities"]["count"] == 0
    assert inventory["universes"]["partial_table_evidence"]["count"] == 0
    assert inventory["counts"]["failed_mandatory_gates"] == 1
    assert inventory["failed_mandatory_gate_counts"] == {"DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT": 1}
    losses = _losses_by_requirement(result)
    assert losses["DCP-DATABASE-RELATIONSHIPS"]["affected_count"] is None
    assert losses["DCP-DATABASE-RELATIONSHIPS"]["denominator"] is None


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        (
            lambda entity: [
                _annotation(
                    "ann:spoof",
                    entity.canonical_id,
                    "Entity",
                    descriptor="example.persistence.Entity",
                )
            ],
            "DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT",
        ),
        (
            lambda entity: [_annotation("ann:weak", entity.canonical_id, "Entity", status="RECOVERED_PARTIAL")],
            "DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT",
        ),
        (
            lambda entity: [
                _annotation("ann:entity", entity.canonical_id, "Entity"),
                _annotation("ann:table", entity.canonical_id, "Table", "users", origin="DEFAULT"),
            ],
            "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT",
        ),
        (
            lambda entity: [
                _annotation("ann:entity", entity.canonical_id, "Entity"),
                _annotation("ann:table", entity.canonical_id, "Table", ""),
            ],
            "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT",
        ),
    ],
)
def test_dcp_never_promotes_suffix_weak_default_or_empty_annotation_identity(
    tmp_path: Path,
    mutator: Any,
    expected_code: str,
) -> None:
    entity = _entity("type:A", kind="TYPE")
    result = DataCentricAdapter(_spec()).adapt(
        ContractIndex(types=[entity], annotations=mutator(entity)),
        tmp_path,
        {},
    )
    assert result.terminal is Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
    assert result.failure is not None
    assert result.failure["code"] == expected_code
    assert not (tmp_path / "data.json").exists()


def test_dcp_duplicate_table_member_is_inventoried_before_terminal_choice(tmp_path: Path) -> None:
    entity = _entity("type:A", kind="TYPE")
    table = _annotation("ann:table", entity.canonical_id, "Table", "users")
    table["member_values"].append(dict(table["member_values"][0]))
    result = DataCentricAdapter(_spec()).adapt(
        ContractIndex(
            types=[entity],
            annotations=[_annotation("ann:entity", entity.canonical_id, "Entity"), table],
        ),
        tmp_path,
        {},
    )
    assert result.terminal is Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
    assert result.failure is not None
    assert result.failure["code"] == "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT"
    assert result.failure["missing_requirements"] == [
        "exactly one explicit @Table.name for canonical type type:A",
        "at least one co-targeted explicit primary-key identity for canonical type type:A",
    ]
    assert any(row["parser_fact_ids"] == ["ann:table"] for row in result.mapping_entries)
