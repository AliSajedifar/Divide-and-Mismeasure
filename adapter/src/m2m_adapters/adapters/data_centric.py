from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, EntityRecord, NativeShapeError, Terminal
from ..core.profile import DCP_EVIDENCE_CONTRACT, SCIENTIFIC_PROFILE_ID
from ..core.serialization import write_json, write_ordered_json
from ..core.source_view import materialize_source_view
from .base import BaseAdapter, SubjectIndexLike, loss_entry, mapping_entry, operation

_JPA_DESCRIPTORS = {
    kind: frozenset({f"javax.persistence.{kind}", f"jakarta.persistence.{kind}"})
    for kind in ("Entity", "Table", "Column", "Id", "JoinColumn")
}
_RESOLVED_ANNOTATION_STATES = frozenset({"RESOLVED_EXTERNAL", "RESOLVED_LOCAL"})
_ORM_TRANSFORMATION_ID = "DCP-ORM-001"
_EVIDENCE_TRANSFORMATION_ID = "DCP-EVIDENCE-GATE-001"
_EVIDENCE_ARTIFACT = "dcp-evidence-inventory.json"


def _json_pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _resolved_annotation_kind(annotation: Mapping[str, Any]) -> str | None:
    resolution = annotation.get("annotation_type")
    if not isinstance(resolution, Mapping):
        return None
    descriptor = resolution.get("descriptor")
    target = resolution.get("target")
    target_descriptor = target.get("descriptor") if isinstance(target, Mapping) else None
    if (
        not isinstance(descriptor, str)
        or resolution.get("status") not in _RESOLVED_ANNOTATION_STATES
        or target_descriptor != descriptor
        or resolution.get("attempted") is not True
    ):
        return None
    return next((kind for kind, values in _JPA_DESCRIPTORS.items() if descriptor in values), None)


def _explicit_name_member(annotation: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    annotation_type = annotation.get("annotation_type")
    descriptor = annotation_type.get("descriptor") if isinstance(annotation_type, Mapping) else None
    members = annotation.get("member_values")
    if not isinstance(members, Sequence) or isinstance(members, (str, bytes)):
        return None
    matches: list[tuple[str, Mapping[str, Any]]] = []
    for member in members:
        if not isinstance(member, Mapping) or member.get("member_name") != "name" or member.get("origin") != "EXPLICIT":
            continue
        normalized = member.get("normalized_value")
        resolution = member.get("resolution")
        if not isinstance(normalized, Mapping) or not isinstance(resolution, Mapping):
            continue
        value = normalized.get("canonical_value")
        expected_descriptor = f"{descriptor}.name()" if isinstance(descriptor, str) else None
        target = resolution.get("target")
        target_descriptor = target.get("descriptor") if isinstance(target, Mapping) else None
        if (
            normalized.get("kind") == "LITERAL"
            and normalized.get("literal_kind") == "STRING"
            and isinstance(value, str)
            and bool(value)
            and resolution.get("status") in _RESOLVED_ANNOTATION_STATES
            and resolution.get("attempted") is True
            and resolution.get("descriptor") == expected_descriptor
            and target_descriptor == expected_descriptor
        ):
            matches.append((value, member))
    return matches[0] if len(matches) == 1 else None


def _field_order(entity: EntityRecord) -> tuple[int, int, bytes]:
    ordinal = entity.source_order_ordinal if entity.source_order_ordinal is not None else 2**63 - 1
    return ordinal, entity.start_utf8_byte, entity.canonical_id.encode("utf-8")


def _annotation_order(annotation: Mapping[str, Any]) -> tuple[int, bytes]:
    span = annotation.get("span")
    start = span.get("start_utf8_byte") if isinstance(span, Mapping) else None
    return (
        int(start) if isinstance(start, int) and not isinstance(start, bool) else 2**63 - 1,
        str(annotation.get("id", "")).encode("utf-8"),
    )


def _entity_pointer_maps(
    index: SubjectIndexLike,
    types: Sequence[EntityRecord],
    fields: Sequence[EntityRecord],
) -> tuple[dict[str, str], dict[str, str]]:
    """Return resolvable canonical-array pointers for every consumed entity.

    Production ``SubjectIndex`` instances expose the canonical ``entities``
    family.  The small protocol fakes used by unit tests may not; the fallback
    remains deterministic, while contract tests supply the family explicitly
    so that every asserted pointer can be resolved.
    """

    rows = list(index.iter_family("entities"))
    pointers: dict[str, str] = {}
    if rows:
        for ordinal, row in enumerate(rows):
            identifier = row.get("id")
            if isinstance(identifier, str) and identifier not in pointers:
                pointers[identifier] = f"/entities/{ordinal}"
    else:
        for ordinal, entity in enumerate([*types, *fields]):
            pointers.setdefault(entity.canonical_id, f"/entities/{ordinal}")
    return (
        {entity.canonical_id: pointers[entity.canonical_id] for entity in types if entity.canonical_id in pointers},
        {entity.canonical_id: pointers[entity.canonical_id] for entity in fields if entity.canonical_id in pointers},
    )


def _annotation_pointer_maps(
    annotations: Sequence[Mapping[str, Any]],
) -> tuple[dict[int, str], dict[tuple[int, int], str]]:
    annotation_pointers: dict[int, str] = {}
    member_pointers: dict[tuple[int, int], str] = {}
    for annotation_ordinal, annotation in enumerate(annotations):
        annotation_pointers[id(annotation)] = f"/annotation_facts/{annotation_ordinal}"
        members = annotation.get("member_values")
        if isinstance(members, Sequence) and not isinstance(members, (str, bytes)):
            for member_ordinal, member in enumerate(members):
                if isinstance(member, Mapping):
                    member_pointers[(id(annotation), id(member))] = (
                        f"/annotation_facts/{annotation_ordinal}/member_values/{member_ordinal}"
                    )
    return annotation_pointers, member_pointers


def _annotation_evidence(
    annotation: Mapping[str, Any],
    member: Mapping[str, Any] | None,
    *,
    annotation_pointers: Mapping[int, str],
    member_pointers: Mapping[tuple[int, int], str],
) -> dict[str, Any]:
    normalized = member.get("normalized_value") if member is not None else None
    resolution = member.get("resolution") if member is not None else None
    return {
        "annotation_id": str(annotation.get("id", "")),
        "annotation_descriptor": (
            annotation.get("annotation_type", {}).get("descriptor")
            if isinstance(annotation.get("annotation_type"), Mapping)
            else None
        ),
        "annotation_source_pointer": annotation_pointers.get(id(annotation)),
        "member_source_pointer": (member_pointers.get((id(annotation), id(member))) if member is not None else None),
        "member_name": member.get("member_name") if member is not None else None,
        "member_origin": member.get("origin") if member is not None else None,
        "member_resolution_status": resolution.get("status") if isinstance(resolution, Mapping) else None,
        "raw_value": (member.get("raw_value", member.get("raw_expression")) if member is not None else None),
        "canonical_value": (normalized.get("canonical_value") if isinstance(normalized, Mapping) else None),
    }


def _assert_bijective(values: Sequence[tuple[str, str]], *, label: str) -> None:
    exact: dict[str, str] = {}
    folded: dict[str, tuple[str, str]] = {}
    for value, canonical_id in values:
        previous = exact.get(value)
        if previous is not None and previous != canonical_id:
            raise ValueError(f"{label} exact-name collision: {value!r}")
        exact[value] = canonical_id
        prior_folded = folded.get(value.casefold())
        if prior_folded is not None and prior_folded != (value, canonical_id):
            raise ValueError(f"{label} Unicode-casefold collision: {prior_folded[0]!r}, {value!r}")
        folded[value.casefold()] = (value, canonical_id)


def _complete_mapping_metadata(
    rows: list[dict[str, Any]],
    entities: Mapping[str, EntityRecord],
) -> None:
    """Populate the v3 traceability fields from already selected Parser evidence."""

    for row in rows:
        selected = [entities[value] for value in row["canonical_ids"] if value in entities]
        row.setdefault("semantic_keys", [entity.semantic_key for entity in selected])
        pointer = str(row.get("source_pointer") or "")
        row.setdefault("parser_family", pointer.split("/")[1] if pointer.startswith("/") else "entities")
        row.setdefault("source_files", list(dict.fromkeys(entity.path for entity in selected if entity.path)))
        row.setdefault("native_pointer", row.get("native_location"))
        row.setdefault("output_ordinal", None)
        row.setdefault(
            "output_identity",
            str(row.get("composite_identity") or f"{row.get('native_artifact')}#{row.get('native_location')}"),
        )
        for contributor_ordinal, contributor in enumerate(row.get("contributors", [])):
            contributor.setdefault("contributor_ordinal", contributor_ordinal)


def _member_contributor(
    annotation: Mapping[str, Any],
    member: Mapping[str, Any] | None,
    *,
    entity: EntityRecord,
    entity_source_pointer: str,
    annotation_pointers: Mapping[int, str],
    member_pointers: Mapping[tuple[int, int], str],
    role: str,
    native_artifact: str | None,
    native_pointer: str | None,
) -> dict[str, Any]:
    annotation_type = annotation["annotation_type"]
    normalized = member.get("normalized_value") if member is not None else None
    resolution = member.get("resolution") if member is not None else None
    annotation_pointer = annotation_pointers[id(annotation)]
    member_pointer = member_pointers.get((id(annotation), id(member))) if member is not None else None
    return {
        "annotation_id": str(annotation["id"]),
        "annotation_descriptor": str(annotation_type["descriptor"]),
        "annotation_resolution_status": str(annotation_type["status"]),
        "canonical_id": entity.canonical_id,
        "entity_kind": entity.entity_kind,
        "semantic_key": entity.semantic_key,
        "span": entity.span,
        "annotation_span": dict(annotation.get("span", {})),
        "path": entity.path,
        "entity_source_pointer": entity_source_pointer,
        "annotation_source_pointer": annotation_pointer,
        "member_source_pointer": member_pointer,
        "source_pointer": member_pointer or annotation_pointer,
        "member_name": member.get("member_name") if member is not None else None,
        "member_origin": member.get("origin") if member is not None else None,
        "member_resolution_status": resolution.get("status") if isinstance(resolution, Mapping) else None,
        "raw_value": member.get("raw_value", member.get("raw_expression")) if member is not None else None,
        "canonical_value": normalized.get("canonical_value") if isinstance(normalized, Mapping) else None,
        "native_artifact": native_artifact,
        "native_pointer": native_pointer,
        "native_value": (
            normalized.get("canonical_value")
            if native_artifact is not None and isinstance(normalized, Mapping)
            else None
        ),
        "role": role,
    }


def _dcp_loss_entries(
    adapter: DataCentricAdapter,
    *,
    subject_id: str,
    terminal: Terminal,
    default_annotation_ids: Sequence[str],
    default_member_count: int,
    total_member_count: int,
    relationship_fact_ids: Sequence[str],
    primary_key_names: Sequence[str],
    primary_key_fact_ids: Sequence[str],
    alias_overlap_count: int,
    join_name_count: int,
) -> list[dict[str, Any]]:
    emitted = terminal is Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT
    unsupported_status = "PARTIAL" if emitted else "UNSUPPORTED"
    pk_counts = Counter(primary_key_names)
    pk_collision_affected = sum(count for count in pk_counts.values() if count > 1)
    return [
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-ORM-DEFAULTS",
            "annotation_facts.member_values",
            "data.json",
            "ORM_DEFAULTS_SUPPRESSED",
            "S2_MEDIUM" if default_member_count else "S0_NONE",
            "MEASURED",
            terminal,
            fact_ids=list(default_annotation_ids),
            affected=default_member_count,
            denominator=total_member_count,
            preserved="Exact explicit name members and complete contributor identities are retained.",
            missing="Provider defaults and non-name ORM members are not projected into the table document.",
            method_consequence="Only exact explicit table/column/key names feed data.json.",
            study_consequence="Provider-default semantics must not be inferred from this treatment.",
            mapping_status="FULL" if emitted and default_member_count == 0 else unsupported_status,
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-DATABASE-RELATIONSHIPS",
            "annotation_facts",
            "data.json foreignKeys",
            "DATABASE_RELATIONSHIP_SEMANTICS_LOSS",
            "S4_CRITICAL",
            "UNKNOWN",
            terminal,
            fact_ids=list(relationship_fact_ids),
            affected=None,
            denominator=None,
            null_reason=(
                "Explicit JoinColumn tokens do not establish an authoritative runtime database relationship "
                "universe, so affected and denominator counts are unknown."
            ),
            preserved=f"Retained {len(relationship_fact_ids)} exact explicit JoinColumn name token(s).",
            missing="Foreign-key target table/key, direction, constraint, multiplicity, and runtime semantics.",
            method_consequence="Foreign keys remain name-only Parser evidence, never inferred database edges.",
            study_consequence="No database-relationship equivalence or empty-relation claim may be reported.",
            mapping_status=unsupported_status,
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-UNMAPPED-DATABASE-OBJECTS",
            "database schema",
            "data.json",
            "UNMAPPED_DATABASE_OBJECTS_UNKNOWN",
            "S4_CRITICAL",
            "UNKNOWN",
            terminal,
            affected=None,
            denominator=None,
            null_reason="The frozen Parser profile has no authoritative runtime database-object universe.",
            preserved="Exact explicit ORM-derived table-document evidence.",
            missing="Database objects absent from Java annotation evidence.",
            method_consequence="Unmapped database objects cannot be counted or invented.",
            study_consequence="Database completeness remains unknown.",
            mapping_status=unsupported_status,
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-DATABASE-AUTHORITY",
            "database schema/runtime",
            "native Data-Centric condition",
            "DATABASE_AUTHORITY_AND_COMPLETENESS_UNVERIFIED",
            "S4_CRITICAL",
            "UNKNOWN",
            terminal,
            affected=None,
            denominator=None,
            null_reason="No authoritative database schema/runtime snapshot is present in the Parser export.",
            preserved="The exact Parser-derived feasibility boundary is explicit.",
            missing="Authority and completeness parity with the native database condition.",
            method_consequence="The artifact remains a feasibility projection.",
            study_consequence="Do not report it as a native database condition.",
            mapping_status=unsupported_status,
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-PK-NAME-COLLISION",
            "annotation_facts",
            "data.json primaryKey",
            "GLOBAL_PRIMARY_KEY_NAME_COLLISION",
            "S3_HIGH" if pk_collision_affected else "S0_NONE",
            "MEASURED",
            terminal,
            fact_ids=list(primary_key_fact_ids),
            affected=pk_collision_affected,
            denominator=len(primary_key_names),
            preserved="Every table-scoped primary-key name and its direct Parser mapping are retained.",
            missing="A repeated primary-key name is not a globally unique database-object identity.",
            method_consequence="Primary keys remain table-scoped even when their names repeat globally.",
            study_consequence="Global identity must not be inferred from primary-key name equality.",
            mapping_status=("FULL" if emitted and pk_collision_affected == 0 else unsupported_status),
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-SAME-TABLE-ALIAS-AGGREGATION",
            "annotation_facts",
            "data.json columns/foreignKeys",
            "COLUMN_JOINCOLUMN_ALIAS_AGGREGATION",
            "S3_HIGH" if alias_overlap_count else "S0_NONE",
            "MEASURED",
            terminal,
            fact_ids=list(relationship_fact_ids),
            affected=alias_overlap_count,
            denominator=join_name_count,
            preserved="Column and JoinColumn occurrences retain separate ordered roles and direct mappings.",
            missing="Equal names in the same table do not establish distinct authoritative database identities.",
            method_consequence="Downstream name aggregation can conflate Column and JoinColumn roles.",
            study_consequence="Role-qualified mappings are required when interpreting equal aliases.",
            mapping_status=("FULL" if emitted and alias_overlap_count == 0 else unsupported_status),
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
        loss_entry(
            adapter.spec,
            subject_id,
            "DCP-NATIVE-INSERTION-ORDER",
            "database schema/runtime",
            "data.json object/list insertion order",
            "NATIVE_INSERTION_ORDER_UNAVAILABLE",
            "S4_CRITICAL",
            "UNKNOWN",
            terminal,
            affected=None,
            denominator=None,
            null_reason=(
                "The Parser export preserves Java semantic/source order but contains no authoritative native "
                "database insertion order for comparison."
            ),
            preserved="One deterministic Parser-derived table and field order drives JSON and mappings.",
            missing="Authoritative native database insertion order.",
            method_consequence="The adapted order is reproducible but not native-order equivalent.",
            study_consequence="Order-sensitive downstream documents remain an explicit feasibility treatment.",
            mapping_status=unsupported_status,
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        ),
    ]


def _failure_result(
    adapter: DataCentricAdapter,
    staging: Path,
    *,
    subject_id: str,
    terminal: Terminal,
    code: str,
    message: str,
    missing: list[str],
    evidence: list[str],
    inventory: dict[str, Any],
    mappings: list[dict[str, Any]],
    losses: list[dict[str, Any]],
    parser_type_count: int,
    orm_candidate_count: int,
    partially_covered_entities: list[EntityRecord],
) -> AdapterResult:
    failure = {
        "schema_version": "m2m-structured-failure-v1",
        "terminal": terminal.value,
        "code": code,
        "adapter_id": adapter.spec.adapter_id,
        "treatment_id": adapter.spec.treatment_id,
        "subject_id": subject_id,
        "message": message,
        "missing_requirements": missing,
        "evidence": evidence,
    }
    inventory["terminal"] = terminal.value
    write_json(staging / "structured-failure.json", failure)
    write_json(staging / _EVIDENCE_ARTIFACT, inventory)
    partially_covered_count = len(partially_covered_entities)
    coverage_status = "PARTIALLY_COVERED" if partially_covered_count else "ABSENT_FROM_FROZEN_PARSER"
    return AdapterResult(
        terminal=terminal,
        entity_kind="TYPE" if partially_covered_entities else "NONE",
        entities=partially_covered_entities,
        native_artifacts=["structured-failure.json", _EVIDENCE_ARTIFACT],
        mapping_entries=mappings,
        loss_entries=losses,
        operations=[
            operation(
                _EVIDENCE_TRANSFORMATION_ID,
                "FULL_EXPLICIT_ORM_EVIDENCE_GATE",
                ["annotation_facts", "entities", "fields"],
                "inventory every exact JPA gate before deterministic terminal selection",
                "structured-failure.json",
            )
        ],
        failure=failure,
        coverage_overrides={
            "parser_candidate_entities": orm_candidate_count,
            "adapter_excluded_entities": max(0, orm_candidate_count - partially_covered_count),
            "dcp_parser_type_entities": parser_type_count,
            "dcp_orm_candidate_entities": orm_candidate_count,
            "dcp_treatment_admitted_entities": 0,
            "dcp_evidence_admitted_entities": partially_covered_count,
            "dcp_partially_covered_entities": partially_covered_count,
            "dcp_evidence_coverage_status": coverage_status,
        },
        limitations=["No database schema, SQL, annotation suffix, default name, or naming fallback is introduced."],
    )


class DataCentricAdapter(BaseAdapter):
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        subject_id = index.contract.subject_id
        type_rows = list(index.types())
        field_rows = list(index.fields())
        types = {row.canonical_id: row for row in type_rows}
        fields = {row.canonical_id: row for row in field_rows}
        annotations = list(index.annotations())
        type_pointers, field_pointers = _entity_pointer_maps(index, type_rows, field_rows)
        annotation_pointers, member_pointers = _annotation_pointer_maps(annotations)
        by_kind_target: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
        for annotation in annotations:
            kind = _resolved_annotation_kind(annotation)
            target_id = annotation.get("target_id")
            if kind is not None and isinstance(target_id, str):
                by_kind_target[kind][target_id].append(annotation)
        for targets in by_kind_target.values():
            for rows in targets.values():
                rows.sort(key=_annotation_order)

        entity_ids = sorted(
            (entity_id for entity_id in by_kind_target["Entity"] if entity_id in types),
            key=lambda value: value.encode("utf-8"),
        )
        owned_fields: dict[str, list[EntityRecord]] = defaultdict(list)
        for field in fields.values():
            owner = index.owner_type_id(field.canonical_id)
            if owner is not None:
                owned_fields[owner].append(field)
        for field_rows in owned_fields.values():
            field_rows.sort(key=_field_order)

        defects: list[dict[str, Any]] = []

        def add_defect(
            code: str,
            terminal: Terminal,
            requirement: str,
            message: str,
            *,
            entity_id: str | None = None,
            field_id: str | None = None,
            fact_ids: Sequence[str] = (),
        ) -> None:
            defects.append(
                {
                    "code": code,
                    "terminal": terminal.value,
                    "requirement": requirement,
                    "message": message,
                    "entity_id": entity_id,
                    "field_id": field_id,
                    "parser_fact_ids": list(fact_ids),
                }
            )

        table_gates: list[dict[str, Any]] = []
        for entity_id in entity_ids:
            entity = types[entity_id]
            local_defect_count = len(defects)
            entity_annotations = list(by_kind_target["Entity"].get(entity_id, []))
            if len(entity_annotations) != 1:
                add_defect(
                    "DCP_EXPLICIT_ORM_ENTITY_IDENTITY_NON_UNIQUE",
                    Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
                    f"exactly one exact resolved Entity annotation for canonical type {entity_id}",
                    f"Canonical type {entity_id} has {len(entity_annotations)} exact resolved Entity annotations.",
                    entity_id=entity_id,
                    fact_ids=[str(row.get("id", "")) for row in entity_annotations],
                )

            table_rows = list(by_kind_target["Table"].get(entity_id, []))
            named_tables = [(row, _explicit_name_member(row)) for row in table_rows]
            named_tables = [(row, pair) for row, pair in named_tables if pair is not None]
            table_annotation: dict[str, Any] | None = None
            table_member: Mapping[str, Any] | None = None
            table_name: str | None = None
            if len(table_rows) == 1 and len(named_tables) == 1:
                table_annotation, pair = named_tables[0]
                if pair is None:
                    raise AssertionError("filtered explicit Table member disappeared")
                table_name, table_member = pair
            else:
                add_defect(
                    "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT",
                    Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
                    f"exactly one explicit @Table.name for canonical type {entity_id}",
                    (
                        f"Canonical type {entity_id} has {len(table_rows)} exact Table annotation(s) and "
                        f"{len(named_tables)} complete explicit name member(s)."
                    ),
                    entity_id=entity_id,
                    fact_ids=[str(row.get("id", "")) for row in table_rows],
                )

            columns: list[tuple[str, EntityRecord, dict[str, Any], Mapping[str, Any], list[dict[str, Any]]]] = []
            foreign_keys: list[tuple[str, EntityRecord, dict[str, Any], Mapping[str, Any]]] = []
            primary_keys: list[tuple[str, EntityRecord, dict[str, Any], dict[str, Any], Mapping[str, Any]]] = []
            field_gates: list[dict[str, Any]] = []
            for field in owned_fields.get(entity.canonical_id, []):
                column_rows = list(by_kind_target["Column"].get(field.canonical_id, []))
                join_rows = list(by_kind_target["JoinColumn"].get(field.canonical_id, []))
                id_rows = list(by_kind_target["Id"].get(field.canonical_id, []))
                field_missing: list[str] = []
                named_columns = [(row, _explicit_name_member(row)) for row in column_rows]
                named_columns = [(row, pair) for row, pair in named_columns if pair is not None]
                named_joins = [(row, _explicit_name_member(row)) for row in join_rows]
                named_joins = [(row, pair) for row, pair in named_joins if pair is not None]
                if (
                    len(column_rows) > 1
                    or len(named_columns) != len(column_rows)
                    or len(join_rows) > 1
                    or len(named_joins) != len(join_rows)
                ):
                    requirement = (
                        f"complete explicit Column/JoinColumn identity for canonical field {field.canonical_id}"
                    )
                    field_missing.append(requirement)
                    add_defect(
                        "DCP_EXPLICIT_COLUMN_IDENTITY_ABSENT",
                        Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
                        requirement,
                        (
                            f"Canonical field {field.canonical_id} has columns={len(column_rows)}, "
                            f"named_columns={len(named_columns)}, joins={len(join_rows)}, "
                            f"named_joins={len(named_joins)}."
                        ),
                        entity_id=entity_id,
                        field_id=field.canonical_id,
                        fact_ids=[str(row.get("id", "")) for row in [*column_rows, *join_rows]],
                    )
                if id_rows and (len(id_rows) != 1 or len(named_columns) != 1):
                    requirement = f"co-targeted explicit @Id and @Column.name for canonical field {field.canonical_id}"
                    field_missing.append(requirement)
                    add_defect(
                        "DCP_EXPLICIT_PK_IDENTITY_ABSENT",
                        Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
                        requirement,
                        (
                            f"Canonical field {field.canonical_id} has id_annotations={len(id_rows)} and "
                            f"complete_named_columns={len(named_columns)}."
                        ),
                        entity_id=entity_id,
                        field_id=field.canonical_id,
                        fact_ids=[str(row.get("id", "")) for row in [*id_rows, *column_rows]],
                    )
                for row, pair in named_columns:
                    if pair is None:
                        raise AssertionError("filtered explicit Column member disappeared")
                    value, member = pair
                    columns.append((value, field, row, member, list(id_rows)))
                for row, pair in named_joins:
                    if pair is None:
                        raise AssertionError("filtered explicit JoinColumn member disappeared")
                    value, member = pair
                    foreign_keys.append((value, field, row, member))
                if len(id_rows) == 1 and len(named_columns) == 1:
                    column_annotation, pair = named_columns[0]
                    if pair is None:
                        raise AssertionError("filtered explicit primary-key Column member disappeared")
                    value, member = pair
                    primary_keys.append((value, field, id_rows[0], column_annotation, member))
                field_gates.append(
                    {
                        "field": field,
                        "column_rows": column_rows,
                        "named_columns": named_columns,
                        "join_rows": join_rows,
                        "named_joins": named_joins,
                        "id_rows": id_rows,
                        "missing_requirements": field_missing,
                        "evidence_status": (
                            "EXPLICIT_ANNOTATION_EVIDENCE"
                            if column_rows or join_rows or id_rows
                            else "NO_EXPLICIT_COLUMN_JOIN_OR_ID"
                        ),
                        "explicit_column_identity_valid": len(column_rows) == len(named_columns) == 1,
                    }
                )

            if not primary_keys:
                add_defect(
                    "DCP_EXPLICIT_PK_IDENTITY_ABSENT",
                    Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
                    f"at least one co-targeted explicit primary-key identity for canonical type {entity_id}",
                    f"Canonical type {entity_id} has no complete co-targeted exact Id and explicit Column.name.",
                    entity_id=entity_id,
                    fact_ids=[str(row.get("id", "")) for gate in field_gates for row in gate["id_rows"]],
                )

            if table_name is not None:
                try:
                    _assert_bijective(
                        [(name, field.canonical_id) for name, field, *_ in columns],
                        label=f"{table_name} column",
                    )
                except ValueError as error:
                    add_defect(
                        "DCP_COLUMN_IDENTITY_NON_BIJECTIVE",
                        Terminal.NON_BIJECTIVE_ENTITY_MAPPING,
                        f"case-sensitive and Unicode-casefold-bijective Column identity in table {table_name}",
                        str(error),
                        entity_id=entity_id,
                        fact_ids=[str(row.get("id", "")) for _, _, row, _, _ in columns],
                    )
                try:
                    _assert_bijective(
                        [(name, field.canonical_id) for name, field, *_ in foreign_keys],
                        label=f"{table_name} foreign key",
                    )
                except ValueError as error:
                    add_defect(
                        "DCP_COLUMN_IDENTITY_NON_BIJECTIVE",
                        Terminal.NON_BIJECTIVE_ENTITY_MAPPING,
                        f"case-sensitive and Unicode-casefold-bijective JoinColumn identity in table {table_name}",
                        str(error),
                        entity_id=entity_id,
                        fact_ids=[str(row.get("id", "")) for _, _, row, _ in foreign_keys],
                    )

            table_gates.append(
                {
                    "entity": entity,
                    "entity_annotations": entity_annotations,
                    "table_rows": table_rows,
                    "table_annotation": table_annotation,
                    "table_member": table_member,
                    "table_name": table_name,
                    "field_gates": field_gates,
                    "columns": columns,
                    "foreign_keys": foreign_keys,
                    "primary_keys": primary_keys,
                    "locally_complete": len(defects) == local_defect_count,
                }
            )

        valid_table_gates = [gate for gate in table_gates if gate["table_name"] is not None]
        try:
            _assert_bijective(
                [(str(gate["table_name"]), gate["entity"].canonical_id) for gate in valid_table_gates],
                label="table",
            )
        except ValueError as error:
            add_defect(
                "DCP_TABLE_IDENTITY_NON_BIJECTIVE",
                Terminal.NON_BIJECTIVE_ENTITY_MAPPING,
                "case-sensitive and Unicode-casefold-bijective table identity",
                str(error),
                fact_ids=[
                    str(gate["table_annotation"].get("id", ""))
                    for gate in valid_table_gates
                    if isinstance(gate["table_annotation"], Mapping)
                ],
            )

        table_gates.sort(
            key=lambda gate: (
                gate["entity"].semantic_key.encode("utf-8"),
                gate["entity"].canonical_id.encode("utf-8"),
                str(gate["table_name"] or "").encode("utf-8"),
            )
        )

        evaluated_annotations: list[dict[str, Any]] = []
        for gate in table_gates:
            evaluated_annotations.extend(gate["entity_annotations"])
            evaluated_annotations.extend(gate["table_rows"])
            for field_gate in gate["field_gates"]:
                evaluated_annotations.extend(field_gate["column_rows"])
                evaluated_annotations.extend(field_gate["join_rows"])
                evaluated_annotations.extend(field_gate["id_rows"])
        unique_evaluated: list[dict[str, Any]] = []
        seen_annotation_objects: set[int] = set()
        for annotation in evaluated_annotations:
            if id(annotation) not in seen_annotation_objects:
                seen_annotation_objects.add(id(annotation))
                unique_evaluated.append(annotation)
        default_annotation_ids: list[str] = []
        default_member_count = 0
        total_member_count = 0
        for annotation in unique_evaluated:
            members = annotation.get("member_values")
            if not isinstance(members, Sequence) or isinstance(members, (str, bytes)):
                continue
            total_member_count += len(members)
            defaults_here = sum(
                isinstance(member, Mapping)
                and (member.get("origin") == "DEFAULT" or member.get("member_name") != "name")
                for member in members
            )
            if defaults_here:
                default_annotation_ids.append(str(annotation.get("id", "")))
                default_member_count += defaults_here

        relationship_fact_ids = [
            str(row.get("id", "")) for gate in table_gates for _, _, row, _ in gate["foreign_keys"]
        ]
        primary_key_names = [str(name) for gate in table_gates for name, *_ in gate["primary_keys"]]
        primary_key_fact_ids = [
            str(row.get("id", ""))
            for gate in table_gates
            for _, _, id_row, column_row, _ in gate["primary_keys"]
            for row in (id_row, column_row)
        ]
        alias_overlap_records: list[dict[str, Any]] = []
        for gate in table_gates:
            columns_by_fold = {name.casefold(): name for name, *_ in gate["columns"]}
            joins_by_fold = {name.casefold(): name for name, *_ in gate["foreign_keys"]}
            for folded_name in sorted(
                set(columns_by_fold) & set(joins_by_fold), key=lambda value: value.encode("utf-8")
            ):
                alias_overlap_records.append(
                    {
                        "entity_id": gate["entity"].canonical_id,
                        "table_name": gate["table_name"],
                        "column_name": columns_by_fold[folded_name],
                        "join_column_name": joins_by_fold[folded_name],
                    }
                )

        def serialize_annotation(annotation: Mapping[str, Any]) -> dict[str, Any]:
            members = annotation.get("member_values")
            member_rows = (
                [member for member in members if isinstance(member, Mapping)]
                if isinstance(members, Sequence) and not isinstance(members, (str, bytes))
                else []
            )
            return {
                "annotation_id": str(annotation.get("id", "")),
                "resolved_kind": _resolved_annotation_kind(annotation),
                "source_pointer": annotation_pointers[id(annotation)],
                "span": dict(annotation.get("span", {})) if isinstance(annotation.get("span"), Mapping) else {},
                "members": [
                    _annotation_evidence(
                        annotation,
                        member,
                        annotation_pointers=annotation_pointers,
                        member_pointers=member_pointers,
                    )
                    for member in member_rows
                ],
            }

        represented_annotations = {
            id(annotation)
            for gate in table_gates
            for annotation in [
                *gate["entity_annotations"],
                *gate["table_rows"],
                *(
                    row
                    for field in gate["field_gates"]
                    for key in ("column_rows", "join_rows", "id_rows")
                    for row in field[key]
                ),
            ]
        }
        outside_annotations = [
            row
            for row in annotations
            if _resolved_annotation_kind(row) is not None and id(row) not in represented_annotations
        ]
        raw_entities = {str(row["id"]): (ordinal, row) for ordinal, row in enumerate(index.iter_family("entities"))}
        all_targets = {row.canonical_id: row for row in [*type_rows, *field_rows, *index.executables()]}
        source_paths = {row.file_id: row.path for row in all_targets.values()}
        for annotation in outside_annotations:
            target_id = str(annotation["target_id"])
            if target_id not in all_targets and target_id in raw_entities:
                _, raw = raw_entities[target_id]
                span = dict(raw.get("span") or {})
                all_targets[target_id] = EntityRecord(
                    canonical_id=target_id,
                    native_alias=str(raw.get("name", target_id)),
                    simple_name=str(raw.get("name", target_id)),
                    path=source_paths.get(str(raw.get("file_id")), ""),
                    start_utf8_byte=int(span.get("start_utf8_byte", 0)),
                    semantic_key=str(raw["semantic_key"]),
                    file_id=str(raw["file_id"]),
                    span=span,
                    entity_kind=str(raw["kind"]),
                )
        outside_records = []
        for annotation in outside_annotations:
            target_id = str(annotation["target_id"])
            target = all_targets.get(target_id)
            outside_records.append(
                {
                    "annotation": serialize_annotation(annotation),
                    "target_canonical_id": target_id,
                    "target_kind": target.entity_kind if target else None,
                    "target_source_pointer": f"/entities/{raw_entities[target_id][0]}"
                    if target_id in raw_entities
                    else None,
                    "rejection_reason": "EXACT_JPA_ANNOTATION_OUTSIDE_ENTITY_OWNED_TREATMENT_TARGETS",
                }
            )
        inventory_gates: list[dict[str, Any]] = []
        for gate in table_gates:
            entity = gate["entity"]
            inventory_fields: list[dict[str, Any]] = []
            for field_gate in gate["field_gates"]:
                field = field_gate["field"]
                inventory_fields.append(
                    {
                        "canonical_id": field.canonical_id,
                        "semantic_key": field.semantic_key,
                        "source_pointer": field_pointers[field.canonical_id],
                        "column_annotations": [serialize_annotation(row) for row in field_gate["column_rows"]],
                        "id_annotations": [serialize_annotation(row) for row in field_gate["id_rows"]],
                        "join_column_annotations": [serialize_annotation(row) for row in field_gate["join_rows"]],
                        "missing_requirements": list(field_gate["missing_requirements"]),
                        "evidence_status": field_gate["evidence_status"],
                        "explicit_column_identity_valid": field_gate["explicit_column_identity_valid"],
                        "native_targets": [],
                    }
                )
            gate_defects = [row for row in defects if row.get("entity_id") == entity.canonical_id]
            inventory_gates.append(
                {
                    "canonical_id": entity.canonical_id,
                    "semantic_key": entity.semantic_key,
                    "source_pointer": type_pointers[entity.canonical_id],
                    "entity_annotations": [serialize_annotation(row) for row in gate["entity_annotations"]],
                    "table_annotations": [serialize_annotation(row) for row in gate["table_rows"]],
                    "explicit_table_name": gate["table_name"],
                    "fields": inventory_fields,
                    "missing_requirements": [row["requirement"] for row in gate_defects],
                    "locally_complete": bool(gate["locally_complete"]),
                    "native_target": None,
                }
            )

        if not entity_ids:
            add_defect(
                "DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT",
                Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
                "at least one exact resolved explicit JPA Entity annotation",
                "No canonical type has an exact resolved explicit javax/jakarta.persistence.Entity annotation.",
            )

        valid_table_count = len(valid_table_gates)
        partial_table_ids = [
            gate["entity"].canonical_id
            for gate in table_gates
            if gate["table_rows"]
            or any(
                field_gate["column_rows"] or field_gate["id_rows"] or field_gate["join_rows"]
                for field_gate in gate["field_gates"]
            )
        ]
        eligible_ids = (
            [gate["entity"].canonical_id for gate in table_gates if gate["locally_complete"]] if not defects else []
        )
        defect_counts = Counter(str(row["code"]) for row in defects)
        inventory: dict[str, Any] = {
            "schema_version": DCP_EVIDENCE_CONTRACT,
            "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
            "subject_id": subject_id,
            "terminal": None,
            "universes": {
                "parser_types": {
                    "count": len(type_rows),
                    "entities": [
                        {
                            "canonical_id": entity.canonical_id,
                            "semantic_key": entity.semantic_key,
                            "source_pointer": type_pointers[entity.canonical_id],
                        }
                        for entity in type_rows
                    ],
                },
                "explicit_orm_entities": {"count": len(entity_ids), "canonical_ids": entity_ids},
                "explicit_table_annotations": {
                    "count": sum(len(gate["table_rows"]) for gate in table_gates),
                    "annotation_ids": [str(row["id"]) for gate in table_gates for row in gate["table_rows"]],
                    "canonical_ids": [gate["entity"].canonical_id for gate in table_gates if gate["table_rows"]],
                },
                "explicit_table_names": {
                    "count": valid_table_count,
                    "canonical_ids": [gate["entity"].canonical_id for gate in valid_table_gates],
                },
                "entity_owned_fields": {
                    "count": sum(len(gate["field_gates"]) for gate in table_gates),
                    "canonical_ids": [
                        field["field"].canonical_id for gate in table_gates for field in gate["field_gates"]
                    ],
                },
                "partial_table_evidence": {
                    "count": len(partial_table_ids),
                    "canonical_ids": partial_table_ids,
                },
                "treatment_eligible_tables": {"count": len(eligible_ids), "canonical_ids": eligible_ids},
                "emitted_tables": {"count": 0, "canonical_ids": []},
            },
            "counts": {
                "annotation_facts_inspected": len(annotations),
                "exact_entity_annotations": sum(len(gate["entity_annotations"]) for gate in table_gates),
                "exact_table_annotations": sum(len(gate["table_rows"]) for gate in table_gates),
                "entity_owned_fields": sum(len(owned_fields.get(entity_id, [])) for entity_id in entity_ids),
                "inspected_entity_owned_fields": sum(len(gate["field_gates"]) for gate in table_gates),
                "fields_without_explicit_column_join_or_id": sum(
                    field["evidence_status"] == "NO_EXPLICIT_COLUMN_JOIN_OR_ID"
                    for gate in table_gates
                    for field in gate["field_gates"]
                ),
                **{
                    f"exact_{name}_annotations": sum(
                        len(field[key]) for gate in table_gates for field in gate["field_gates"]
                    )
                    for name, key in (("column", "column_rows"), ("id", "id_rows"), ("join_column", "join_rows"))
                },
                **{
                    f"{name}_annotated_fields": sum(
                        bool(field[key]) for gate in table_gates for field in gate["field_gates"]
                    )
                    for name, key in (("column", "column_rows"), ("id", "id_rows"), ("join_column", "join_rows"))
                },
                "valid_explicit_column_fields": sum(
                    field["explicit_column_identity_valid"] for gate in table_gates for field in gate["field_gates"]
                ),
                "explicit_column_names": sum(len(gate["columns"]) for gate in table_gates),
                "co_targeted_primary_keys": len(primary_key_names),
                "explicit_join_column_names": len(relationship_fact_ids),
                "global_repeated_primary_key_name_entities": sum(
                    count for count in Counter(primary_key_names).values() if count > 1
                ),
                "same_table_column_join_alias_overlaps": len(alias_overlap_records),
                "failed_mandatory_gates": len(defects),
            },
            "failed_mandatory_gate_counts": dict(
                sorted(defect_counts.items(), key=lambda item: item[0].encode("utf-8"))
            ),
            "relationship_semantics": {
                "observed_join_column_source_names": len(relationship_fact_ids),
                "authoritative_database_relationships": None,
                "authority_status": "UNKNOWN",
                "reason": (
                    "Exact explicit JoinColumn source-name tokens do not establish target tables, target keys, "
                    "multiplicity, constraints, direction, or runtime database relationships."
                ),
            },
            "same_table_alias_overlaps": alias_overlap_records,
            "defects": defects,
            "gates": inventory_gates,
            "outside_treatment_annotations": outside_records,
        }

        def contributors_for(
            annotation: Mapping[str, Any],
            target: EntityRecord,
            target_pointer: str,
            role: str,
            *,
            native_artifact: str | None,
            native_pointer: str | None,
            exact_member: Mapping[str, Any] | None = None,
        ) -> list[dict[str, Any]]:
            if exact_member is not None:
                members: list[Mapping[str, Any] | None] = [exact_member]
            else:
                raw_members = annotation.get("member_values")
                members = (
                    [member for member in raw_members if isinstance(member, Mapping)]
                    if isinstance(raw_members, Sequence) and not isinstance(raw_members, (str, bytes))
                    else []
                )
                if not members:
                    members = [None]
            return [
                _member_contributor(
                    annotation,
                    member,
                    entity=target,
                    entity_source_pointer=target_pointer,
                    annotation_pointers=annotation_pointers,
                    member_pointers=member_pointers,
                    role=role,
                    native_artifact=native_artifact,
                    native_pointer=native_pointer,
                )
                for member in members
            ]

        evidence_mappings: list[dict[str, Any]] = []
        for ordinal, (annotation, outside) in enumerate(zip(outside_annotations, outside_records, strict=True)):
            target = all_targets.get(str(annotation["target_id"]))
            pointer = f"/outside_treatment_annotations/{ordinal}/annotation"
            target_ids = [target.canonical_id] if target is not None else []
            evidence_mappings.append(
                mapping_entry(
                    target_ids,
                    [str(annotation["id"])],
                    _EVIDENCE_ARTIFACT,
                    pointer,
                    status="OMITTED",
                    spans=[dict(annotation.get("span", {}))],
                    canonical_kinds=[target.entity_kind] if target else [],
                    native_pointer=pointer,
                    roles=["ANNOTATION_EVIDENCE", "OUTSIDE_TREATMENT"],
                    source_pointer=annotation_pointers[id(annotation)],
                    output_ordinal=ordinal,
                    output_identity=str(annotation["id"]),
                    transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                    omission_reason=str(outside["rejection_reason"]),
                    omission_severity="S3_HIGH",
                    contributors=contributors_for(
                        annotation,
                        target,
                        str(outside["target_source_pointer"]),
                        "OUTSIDE_TREATMENT",
                        native_artifact=None,
                        native_pointer=None,
                    )
                    if target is not None
                    else [],
                )
            )
        for gate_ordinal, gate in enumerate(table_gates):
            evidence_targets: list[tuple[EntityRecord, str, str, tuple[tuple[str, list[dict[str, Any]]], ...]]] = [
                (
                    gate["entity"],
                    type_pointers[gate["entity"].canonical_id],
                    f"/gates/{gate_ordinal}",
                    (("entity_annotations", gate["entity_annotations"]), ("table_annotations", gate["table_rows"])),
                )
            ]
            for field_ordinal, field_gate in enumerate(gate["field_gates"]):
                field = field_gate["field"]
                pointer = f"/gates/{gate_ordinal}/fields/{field_ordinal}"
                evidence_targets.append(
                    (
                        field,
                        field_pointers[field.canonical_id],
                        pointer,
                        (
                            ("column_annotations", field_gate["column_rows"]),
                            ("id_annotations", field_gate["id_rows"]),
                            ("join_column_annotations", field_gate["join_rows"]),
                        ),
                    )
                )
                if field_gate["evidence_status"] == "NO_EXPLICIT_COLUMN_JOIN_OR_ID":
                    evidence_mappings.append(
                        mapping_entry(
                            [field.canonical_id],
                            [field.canonical_id],
                            _EVIDENCE_ARTIFACT,
                            pointer,
                            "OMITTED",
                            spans=[field.span],
                            canonical_kinds=["FIELD"],
                            native_pointer=pointer,
                            roles=["FIELD_WITHOUT_EXPLICIT_ORM_IDENTITY"],
                            transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                            source_pointer=field_pointers[field.canonical_id],
                            output_ordinal=field_ordinal,
                            output_identity=field.canonical_id,
                            candidate_denominator=inventory["counts"]["entity_owned_fields"],
                            omission_reason="NO_EXPLICIT_COLUMN_JOIN_OR_ID",
                            omission_severity="S3_HIGH",
                            contributors=[
                                {
                                    "canonical_id": field.canonical_id,
                                    "entity_kind": "FIELD",
                                    "semantic_key": field.semantic_key,
                                    "source_pointer": field_pointers[field.canonical_id],
                                    "span": field.span,
                                    "path": field.path,
                                    "role": "FIELD_WITHOUT_EXPLICIT_ORM_IDENTITY",
                                    "native_artifact": None,
                                    "native_pointer": None,
                                    "native_value": None,
                                }
                            ],
                        )
                    )
            for target, target_pointer, inventory_pointer, groups in evidence_targets:
                for family, annotation_rows in groups:
                    for annotation_ordinal, annotation in enumerate(annotation_rows):
                        pointer = f"{inventory_pointer}/{family}/{annotation_ordinal}"
                        evidence_mappings.append(
                            mapping_entry(
                                [target.canonical_id],
                                [str(annotation["id"])],
                                _EVIDENCE_ARTIFACT,
                                pointer,
                                spans=[target.span, dict(annotation.get("span", {}))],
                                canonical_kinds=[
                                    target.entity_kind or ("TYPE" if target.canonical_id in types else "FIELD")
                                ],
                                native_pointer=pointer,
                                roles=["ANNOTATION_EVIDENCE"],
                                transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                                source_pointer=annotation_pointers[id(annotation)],
                                output_ordinal=annotation_ordinal,
                                output_identity=str(annotation["id"]),
                                contributors=contributors_for(
                                    annotation,
                                    target,
                                    target_pointer,
                                    "ANNOTATION_EVIDENCE",
                                    native_artifact=None,
                                    native_pointer=None,
                                ),
                            )
                        )

        losses = _dcp_loss_entries(
            self,
            subject_id=subject_id,
            terminal=(
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT
                if not defects and entity_ids
                else Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
            ),
            default_annotation_ids=default_annotation_ids,
            default_member_count=default_member_count,
            total_member_count=total_member_count,
            relationship_fact_ids=relationship_fact_ids,
            primary_key_names=primary_key_names,
            primary_key_fact_ids=primary_key_fact_ids,
            alias_overlap_count=len(alias_overlap_records),
            join_name_count=len(relationship_fact_ids),
        )

        if not entity_ids or defects:
            failure_mappings: list[dict[str, Any]] = list(evidence_mappings)
            failure_artifact = _EVIDENCE_ARTIFACT
            for gate_ordinal, gate in enumerate(table_gates):
                entity = gate["entity"]
                entity_pointer = type_pointers[entity.canonical_id]
                evidence_ref = f"{failure_artifact}#/gates/{gate_ordinal}"
                for annotation in gate["entity_annotations"]:
                    failure_mappings.append(
                        mapping_entry(
                            [entity.canonical_id],
                            [str(annotation["id"])],
                            failure_artifact,
                            f"/gates/{gate_ordinal}",
                            status="UNSUPPORTED",
                            evidence_refs=[evidence_ref],
                            spans=[entity.span, dict(annotation.get("span", {}))],
                            canonical_kinds=["TYPE"],
                            roles=["ENTITY"],
                            output_ordinal=gate_ordinal,
                            transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                            contributors=contributors_for(
                                annotation,
                                entity,
                                entity_pointer,
                                "ENTITY",
                                native_artifact=None,
                                native_pointer=None,
                            ),
                            composite_identity=f"{entity.canonical_id}\x1f{entity.semantic_key}",
                            source_pointer=entity_pointer,
                        )
                    )
                for annotation in gate["table_rows"]:
                    failure_mappings.append(
                        mapping_entry(
                            [entity.canonical_id],
                            [str(annotation["id"])],
                            failure_artifact,
                            f"/gates/{gate_ordinal}",
                            status="UNSUPPORTED",
                            evidence_refs=[evidence_ref],
                            spans=[entity.span, dict(annotation.get("span", {}))],
                            canonical_kinds=["TYPE"],
                            roles=["TABLE"],
                            output_ordinal=gate_ordinal,
                            transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                            contributors=contributors_for(
                                annotation,
                                entity,
                                entity_pointer,
                                "TABLE",
                                native_artifact=None,
                                native_pointer=None,
                            ),
                            composite_identity=f"{entity.canonical_id}\x1f{entity.semantic_key}",
                            source_pointer=annotation_pointers[id(annotation)],
                        )
                    )
                for _field_ordinal, field_gate in enumerate(gate["field_gates"]):
                    field = field_gate["field"]
                    field_pointer = field_pointers[field.canonical_id]
                    for role, rows in (
                        ("COLUMN", field_gate["column_rows"]),
                        ("PRIMARY_KEY", field_gate["id_rows"]),
                        ("FOREIGN_KEY", field_gate["join_rows"]),
                    ):
                        for annotation in rows:
                            failure_mappings.append(
                                mapping_entry(
                                    [entity.canonical_id, field.canonical_id],
                                    [str(annotation["id"])],
                                    failure_artifact,
                                    f"/gates/{gate_ordinal}/fields/{_field_ordinal}",
                                    status="UNSUPPORTED",
                                    evidence_refs=[evidence_ref],
                                    spans=[field.span, dict(annotation.get("span", {}))],
                                    canonical_kinds=["TYPE", "FIELD"],
                                    roles=["FIELD", role],
                                    output_ordinal=_field_ordinal,
                                    transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                                    contributors=contributors_for(
                                        annotation,
                                        field,
                                        field_pointer,
                                        role,
                                        native_artifact=None,
                                        native_pointer=None,
                                    ),
                                    composite_identity=f"{entity.canonical_id}\x1f{field.canonical_id}\x1f{field.semantic_key}",
                                    source_pointer=annotation_pointers[id(annotation)],
                                )
                            )
            if not table_gates:
                for ordinal, entity in enumerate(type_rows):
                    entity_pointer = type_pointers[entity.canonical_id]
                    inventory_pointer = f"/universes/parser_types/entities/{ordinal}"
                    failure_mappings.append(
                        mapping_entry(
                            [entity.canonical_id],
                            [],
                            failure_artifact,
                            inventory_pointer,
                            status="OMITTED",
                            evidence_refs=[f"{failure_artifact}#{inventory_pointer}"],
                            spans=[entity.span],
                            canonical_kinds=["TYPE"],
                            roles=["ENTITY", "ORM_ENTITY_CANDIDATE_REJECTED"],
                            output_ordinal=ordinal,
                            transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                            contributors=[
                                {
                                    "canonical_id": entity.canonical_id,
                                    "semantic_key": entity.semantic_key,
                                    "source_pointer": entity_pointer,
                                    "native_artifact": None,
                                    "native_pointer": None,
                                    "native_value": None,
                                    "role": "ORM_ENTITY_CANDIDATE_REJECTED",
                                }
                            ],
                            composite_identity=f"{entity.canonical_id}\x1f{entity.semantic_key}",
                            source_pointer=entity_pointer,
                        )
                    )

            for defect_ordinal, defect in enumerate(defects):
                defect_ids = [
                    value
                    for value in (defect.get("entity_id"), defect.get("field_id"))
                    if isinstance(value, str) and value
                ]
                defect_entities = [value for value in defect_ids if value in types or value in fields]
                defect_pointer = f"/defects/{defect_ordinal}"
                failure_mappings.append(
                    mapping_entry(
                        defect_entities,
                        [str(value) for value in defect.get("parser_fact_ids", []) if str(value)],
                        _EVIDENCE_ARTIFACT,
                        defect_pointer,
                        status="UNSUPPORTED",
                        evidence_refs=[f"{_EVIDENCE_ARTIFACT}#{defect_pointer}"],
                        spans=[
                            types[value].span if value in types else fields[value].span for value in defect_entities
                        ],
                        canonical_kinds=["TYPE" if value in types else "FIELD" for value in defect_entities],
                        roles=["MANDATORY_GATE_FAILURE"],
                        output_ordinal=defect_ordinal,
                        transformation_ids=[_EVIDENCE_TRANSFORMATION_ID],
                        contributors=[
                            {
                                "canonical_id": value,
                                "semantic_key": (types.get(value) or fields[value]).semantic_key,
                                "source_pointer": (field_pointers.get(value) or type_pointers.get(value)),
                                "native_artifact": None,
                                "native_pointer": None,
                                "native_value": None,
                                "role": "MANDATORY_GATE_FAILURE",
                            }
                            for value in defect_entities
                        ],
                        composite_identity=(f"{defect['code']}\x1f" + "\x1f".join(defect_entities)),
                        source_pointer=(
                            (field_pointers.get(defect_entities[-1]) or type_pointers.get(defect_entities[0]))
                            if defect_entities
                            else "/annotation_facts"
                        ),
                    )
                )

            _complete_mapping_metadata(failure_mappings, all_targets)

            if not entity_ids:
                primary_code = "DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT"
                primary_terminal = Terminal.UNSUPPORTED_MANDATORY_EVIDENCE
                primary_message = "No canonical type has an exact resolved explicit JPA Entity annotation."
                missing = ["exact resolved javax/jakarta.persistence.Entity type evidence"]
            else:
                priority = {
                    "DCP_TABLE_IDENTITY_NON_BIJECTIVE": 0,
                    "DCP_COLUMN_IDENTITY_NON_BIJECTIVE": 1,
                    "DCP_EXPLICIT_ORM_ENTITY_IDENTITY_NON_UNIQUE": 2,
                    "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT": 3,
                    "DCP_EXPLICIT_COLUMN_IDENTITY_ABSENT": 4,
                    "DCP_EXPLICIT_PK_IDENTITY_ABSENT": 5,
                }
                primary = min(
                    defects,
                    key=lambda row: (
                        priority.get(str(row["code"]), 99),
                        str(row.get("entity_id") or "").encode("utf-8"),
                        str(row.get("field_id") or "").encode("utf-8"),
                    ),
                )
                primary_code = str(primary["code"])
                primary_terminal = Terminal(str(primary["terminal"]))
                primary_message = (
                    f"Full explicit ORM evidence inventory found {len(defects)} mandatory gate defect(s); "
                    f"first deterministic defect: {primary['message']}"
                )
                missing = list(dict.fromkeys(str(row["requirement"]) for row in defects))

            partial_gates = [gate for gate in table_gates if gate["table_name"] is not None]
            partial_entities = [gate["entity"] for gate in partial_gates]
            return _failure_result(
                self,
                staging,
                subject_id=subject_id,
                terminal=primary_terminal,
                code=primary_code,
                message=primary_message,
                missing=missing,
                evidence=[
                    f"parser_type_entities={len(type_rows)}",
                    f"exact_orm_candidate_entities={len(entity_ids)}",
                    f"valid_explicit_table_identities={valid_table_count}",
                    "complete_treatment_entities=0",
                    f"evaluated_gate_defects={len(defects)}",
                    *[
                        (
                            f"gate_defect[{ordinal}]={row['code']}|entity={row.get('entity_id')}|"
                            f"field={row.get('field_id')}|requirement={row['requirement']}"
                        )
                        for ordinal, row in enumerate(defects)
                    ],
                ],
                inventory=inventory,
                mappings=failure_mappings,
                losses=_dcp_loss_entries(
                    self,
                    subject_id=subject_id,
                    terminal=primary_terminal,
                    default_annotation_ids=default_annotation_ids,
                    default_member_count=default_member_count,
                    total_member_count=total_member_count,
                    relationship_fact_ids=relationship_fact_ids,
                    primary_key_names=primary_key_names,
                    primary_key_fact_ids=primary_key_fact_ids,
                    alias_overlap_count=len(alias_overlap_records),
                    join_name_count=len(relationship_fact_ids),
                ),
                parser_type_count=len(type_rows),
                orm_candidate_count=len(entity_ids),
                partially_covered_entities=partial_entities,
            )

        data: dict[str, dict[str, Any]] = {}
        mappings: list[dict[str, Any]] = list(evidence_mappings)
        emitted_types: list[EntityRecord] = []
        for gate_ordinal, gate in enumerate(table_gates):
            entity = gate["entity"]
            table_name = str(gate["table_name"])
            table_annotation = gate["table_annotation"]
            table_member = gate["table_member"]
            if not isinstance(table_annotation, Mapping) or not isinstance(table_member, Mapping):
                raise AssertionError("complete DCP gate lost its exact Table evidence")
            columns = gate["columns"]
            foreign_keys = gate["foreign_keys"]
            primary_keys = gate["primary_keys"]
            primary_names = [str(name) for name, *_ in primary_keys]
            data[table_name] = {
                "columns": [name for name, *_ in columns],
                "primaryKey": primary_names[0] if len(primary_names) == 1 else primary_names,
                "foreignKeys": [name for name, *_ in foreign_keys],
            }
            table_pointer = f"/{_json_pointer_token(table_name)}"
            inventory_gates[gate_ordinal]["native_target"] = table_pointer
            entity_annotation = gate["entity_annotations"][0]
            entity_pointer = type_pointers[entity.canonical_id]
            evidence_ref = f"{_EVIDENCE_ARTIFACT}#/gates/{gate_ordinal}"
            mappings.append(
                mapping_entry(
                    [entity.canonical_id],
                    [str(entity_annotation["id"])],
                    "data.json",
                    table_pointer,
                    evidence_refs=[evidence_ref],
                    spans=[entity.span, dict(entity_annotation.get("span", {}))],
                    canonical_kinds=["TYPE"],
                    native_pointer=table_pointer,
                    roles=["ENTITY"],
                    output_ordinal=gate_ordinal,
                    transformation_ids=[_ORM_TRANSFORMATION_ID],
                    contributors=contributors_for(
                        entity_annotation,
                        entity,
                        entity_pointer,
                        "ENTITY",
                        native_artifact="data.json",
                        native_pointer=table_pointer,
                    ),
                    composite_identity=f"{entity.canonical_id}\x1f{entity.semantic_key}",
                    source_pointer=entity_pointer,
                )
            )
            mappings.append(
                mapping_entry(
                    [entity.canonical_id],
                    [str(table_annotation["id"])],
                    "data.json",
                    table_pointer,
                    evidence_refs=[evidence_ref],
                    spans=[entity.span, dict(table_annotation.get("span", {}))],
                    canonical_kinds=["TYPE"],
                    native_pointer=table_pointer,
                    roles=["TABLE"],
                    output_ordinal=gate_ordinal,
                    transformation_ids=[_ORM_TRANSFORMATION_ID],
                    contributors=contributors_for(
                        table_annotation,
                        entity,
                        entity_pointer,
                        "TABLE",
                        native_artifact="data.json",
                        native_pointer=table_pointer,
                        exact_member=table_member,
                    ),
                    composite_identity=f"{entity.canonical_id}\x1f{entity.semantic_key}\x1f{table_name}",
                    source_pointer=member_pointers[(id(table_annotation), id(table_member))],
                )
            )
            column_pointer_by_field: dict[str, str] = {}
            for ordinal, (_name, field, annotation, member, _id_rows) in enumerate(columns):
                native_pointer = f"{table_pointer}/columns/{ordinal}"
                column_pointer_by_field[field.canonical_id] = native_pointer
                mappings.append(
                    mapping_entry(
                        [entity.canonical_id, field.canonical_id],
                        [str(annotation["id"])],
                        "data.json",
                        native_pointer,
                        evidence_refs=[evidence_ref],
                        spans=[field.span, dict(annotation.get("span", {}))],
                        canonical_kinds=["TYPE", "FIELD"],
                        native_pointer=native_pointer,
                        roles=["FIELD", "COLUMN"],
                        output_ordinal=ordinal,
                        transformation_ids=[_ORM_TRANSFORMATION_ID],
                        contributors=contributors_for(
                            annotation,
                            field,
                            field_pointers[field.canonical_id],
                            "COLUMN",
                            native_artifact="data.json",
                            native_pointer=native_pointer,
                            exact_member=member,
                        ),
                        composite_identity=f"{entity.canonical_id}\x1f{field.canonical_id}\x1f{field.semantic_key}",
                        source_pointer=member_pointers[(id(annotation), id(member))],
                    )
                )
            for pk_ordinal, (name, field, id_annotation, column_annotation, column_member) in enumerate(primary_keys):
                native_pointer = (
                    f"{table_pointer}/primaryKey"
                    if len(primary_keys) == 1
                    else f"{table_pointer}/primaryKey/{pk_ordinal}"
                )
                mappings.append(
                    mapping_entry(
                        [entity.canonical_id, field.canonical_id],
                        [str(id_annotation["id"]), str(column_annotation["id"])],
                        "data.json",
                        native_pointer,
                        evidence_refs=[evidence_ref, f"data.json#{column_pointer_by_field[field.canonical_id]}"],
                        spans=[
                            field.span,
                            dict(id_annotation.get("span", {})),
                            dict(column_annotation.get("span", {})),
                        ],
                        canonical_kinds=["TYPE", "FIELD"],
                        native_pointer=native_pointer,
                        roles=["PRIMARY_KEY"],
                        output_ordinal=pk_ordinal,
                        transformation_ids=[_ORM_TRANSFORMATION_ID],
                        contributors=[
                            *contributors_for(
                                id_annotation,
                                field,
                                field_pointers[field.canonical_id],
                                "PRIMARY_KEY",
                                native_artifact="data.json",
                                native_pointer=native_pointer,
                            ),
                            *contributors_for(
                                column_annotation,
                                field,
                                field_pointers[field.canonical_id],
                                "PRIMARY_KEY_NAME",
                                native_artifact="data.json",
                                native_pointer=native_pointer,
                                exact_member=column_member,
                            ),
                        ],
                        composite_identity=f"{entity.canonical_id}\x1f{field.canonical_id}\x1f{name}",
                        source_pointer=annotation_pointers[id(id_annotation)],
                    )
                )
            for ordinal, (_name, field, annotation, member) in enumerate(foreign_keys):
                native_pointer = f"{table_pointer}/foreignKeys/{ordinal}"
                mappings.append(
                    mapping_entry(
                        [entity.canonical_id, field.canonical_id],
                        [str(annotation["id"])],
                        "data.json",
                        native_pointer,
                        evidence_refs=[evidence_ref],
                        spans=[field.span, dict(annotation.get("span", {}))],
                        canonical_kinds=["TYPE", "FIELD"],
                        native_pointer=native_pointer,
                        roles=["FIELD", "FOREIGN_KEY"],
                        output_ordinal=ordinal,
                        transformation_ids=[_ORM_TRANSFORMATION_ID],
                        contributors=contributors_for(
                            annotation,
                            field,
                            field_pointers[field.canonical_id],
                            "FOREIGN_KEY",
                            native_artifact="data.json",
                            native_pointer=native_pointer,
                            exact_member=member,
                        ),
                        composite_identity=f"{entity.canonical_id}\x1f{field.canonical_id}\x1f{field.semantic_key}",
                        source_pointer=member_pointers[(id(annotation), id(member))],
                    )
                )
            for field_ordinal, field_gate in enumerate(gate["field_gates"]):
                field_id = field_gate["field"].canonical_id
                native_targets = [
                    row["native_pointer"]
                    for row in mappings
                    if field_id in row["canonical_ids"]
                    and row["native_artifact"] == "data.json"
                    and str(row.get("native_pointer", "")).startswith(table_pointer + "/")
                ]
                inventory_gates[gate_ordinal]["fields"][field_ordinal]["native_targets"] = native_targets
            emitted_types.append(entity)

        if "k" in config:
            configured_k = config["k"]
            if isinstance(configured_k, bool) or not isinstance(configured_k, int):
                raise NativeShapeError("Data-Centric K must be an integer when explicitly supplied")
            if not 1 <= configured_k <= len(data):
                raise NativeShapeError(f"Data-Centric K must satisfy 1 <= K <= T ({len(data)})")
        write_ordered_json(staging / "data.json", data)

        source_rows = list(index.source_files(include_content=True))
        source_roots = {str(row["id"]): row.get("build_unit_id") for row in index.iter_family("source_roots")}
        scope_terminals = {
            str(row["path"]): str(row.get("inclusion_state", "UNKNOWN")) for row in index.iter_family("scope_decisions")
        }
        source_records = materialize_source_view(
            source_rows,
            staging / "governed-source-view",
            source_roots,
            scope_terminals,
        )
        write_json(
            staging / "source-view-manifest.json",
            {
                "schema_version": "m2m-source-view-manifest-v1",
                "subject_id": subject_id,
                "records": source_records,
            },
        )
        raw_sources = list(index.iter_family("source_files"))
        source_pointer_by_id = {
            str(row.get("id")): f"/source_files/{ordinal}"
            for ordinal, row in enumerate(raw_sources if raw_sources else source_rows)
        }
        source_by_id = {str(row["id"]): row for row in source_rows}
        for source_ordinal, record in enumerate(source_records):
            file_id = str(record["canonical_file_id"])
            source_pointer = source_pointer_by_id[file_id]
            source_row = source_by_id[file_id]
            mappings.append(
                mapping_entry(
                    [file_id],
                    [file_id],
                    str(record["materialized_path"]),
                    "",
                    canonical_kinds=["FILE"],
                    native_pointer="",
                    roles=["GOVERNED_SOURCE_FILE"],
                    source_files=[str(source_row["path"])],
                    semantic_keys=[str(source_row["semantic_key"])] if source_row.get("semantic_key") else [],
                    output_ordinal=source_ordinal,
                    output_identity=file_id,
                    transformation_ids=["DCP-SOURCE-001"],
                    contributors=[
                        {
                            "canonical_id": file_id,
                            "entity_kind": "FILE",
                            "path": str(source_row["path"]),
                            "semantic_key": source_row.get("semantic_key"),
                            "source_pointer": source_pointer,
                            "native_artifact": str(record["materialized_path"]),
                            "native_pointer": "",
                            "role": "GOVERNED_SOURCE_FILE",
                        }
                    ],
                    source_pointer=source_pointer,
                    content_sha256=str(record["materialized_sha256"]),
                    content_utf8_byte_count=int(record["original_byte_length"]),
                )
            )

        inventory["terminal"] = Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT.value
        inventory["universes"]["treatment_eligible_tables"] = {
            "count": len(emitted_types),
            "canonical_ids": [entity.canonical_id for entity in emitted_types],
        }
        inventory["universes"]["emitted_tables"] = {
            "count": len(emitted_types),
            "canonical_ids": [entity.canonical_id for entity in emitted_types],
        }
        _complete_mapping_metadata(mappings, all_targets)
        write_json(staging / _EVIDENCE_ARTIFACT, inventory)

        return AdapterResult(
            terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            entity_kind="TYPE",
            entities=emitted_types,
            native_artifacts=[
                "data.json",
                _EVIDENCE_ARTIFACT,
                "source-view-manifest.json",
                *[str(row["materialized_path"]) for row in source_records],
            ],
            mapping_entries=mappings,
            loss_entries=losses,
            operations=[
                operation(
                    _EVIDENCE_TRANSFORMATION_ID,
                    "FULL_EXPLICIT_ORM_EVIDENCE_GATE",
                    ["annotation_facts", "entities", "fields"],
                    "inventory every exact JPA gate before deterministic terminal selection",
                    _EVIDENCE_ARTIFACT,
                ),
                operation(
                    _ORM_TRANSFORMATION_ID,
                    "EXPLICIT_ORM_PROJECTION",
                    ["annotation_facts", "entities", "fields"],
                    "exact resolved javax/jakarta ORM identities; explicit names only; complete fail-closed gate",
                    "data.json",
                ),
                operation(
                    "DCP-SOURCE-001",
                    "GOVERNED_SOURCE_MATERIALIZATION",
                    ["source_files", "source_roots", "scope_decisions"],
                    "byte-preserving admitted production files",
                    "governed-source-view",
                ),
            ],
            coverage_overrides={
                "parser_candidate_entities": len(entity_ids),
                "adapter_excluded_entities": 0,
                "dcp_parser_type_entities": len(type_rows),
                "dcp_orm_candidate_entities": len(entity_ids),
                "dcp_treatment_admitted_entities": len(emitted_types),
                "dcp_partially_covered_entities": len(emitted_types),
                "dcp_evidence_coverage_status": "FULLY_COVERED",
            },
            limitations=[
                "Foreign-key target table/key are intentionally absent because Parser evidence does not explicitly represent them.",
                "Observed JoinColumn names are not treated as authoritative database relationships.",
                "K remains runner configuration.",
            ],
            entity_ordering_rule=(
                "semantic_key:utf8-bytewise",
                "canonical_id:utf8-bytewise",
                "explicit_table_name:utf8-bytewise",
            ),
            preserve_entity_order=True,
        )
