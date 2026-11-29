"""Independent identity-to-pointer checks and complete DCP mapping populations."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def verify_pointer_bindings(oracle: Any, rows: Sequence[Mapping[str, Any]]) -> None:
    from .semantic_verification import _fail

    entities = oracle.entity_rows()
    files = oracle.file_rows()

    def anchor(pointer: str) -> Mapping[str, Any] | None:
        current = pointer
        while current:
            value = oracle.resolve_pointer(current)
            if isinstance(value, Mapping) and any(key in value for key in ("id", "entity_id", "annotation_id")):
                return value
            current = current.rsplit("/", 1)[0]
        return None

    for row in rows:
        ids = row["canonical_ids"]
        kinds = [entities[value]["kind"] if value in entities else "FILE" for value in ids]
        if row.get("canonical_kinds") != kinds:
            _fail("mapping canonical kinds do not bind its canonical IDs")
        pointer = row.get("source_pointer")
        if isinstance(pointer, str):
            value = anchor(pointer)
            if value is not None:
                identity = value.get("id", value.get("entity_id"))
                if identity not in [*ids, *row["parser_fact_ids"]]:
                    _fail("mapping source pointer resolves a different Parser identity")
        for ordinal, contributor in enumerate(row.get("contributors", [])):
            if contributor.get("contributor_ordinal") != ordinal:
                _fail("mapping contributor ordinal is not exact")
            canonical = contributor.get("canonical_id")
            raw_entity = entities.get(canonical, files.get(canonical))
            if canonical is not None and raw_entity is None:
                _fail("mapping contributor uses an unknown canonical ID")
            source = contributor.get("source_pointer")
            if isinstance(source, str):
                value = anchor(source)
                identity = value.get("id", value.get("entity_id")) if value is not None else None
                allowed = {
                    contributor.get("annotation_id"),
                    contributor.get("fact_id"),
                    contributor.get("parser_fact_id"),
                    canonical,
                }
                if identity is not None and identity not in allowed:
                    _fail(
                        f"contributor source pointer resolves a different Parser fact: {source!r} -> {identity!r}, expected {allowed!r}, role {contributor.get('role')!r}"
                    )
                semantic = value.get("semantic_key") if value is not None else None
                if (
                    contributor.get("annotation_id") is None
                    and "semantic_key" in contributor
                    and semantic is not None
                    and contributor["semantic_key"] != semantic
                ):
                    _fail("contributor semantic key contradicts its Parser pointer")
            if raw_entity is not None:
                for key in ("semantic_key", "qualified_name"):
                    if key in contributor and contributor[key] != raw_entity.get(key):
                        _fail(f"contributor {key} contradicts its canonical entity")
                if "entity_kind" in contributor and contributor["entity_kind"] != raw_entity.get("kind", "FILE"):
                    _fail("contributor kind contradicts its canonical entity")
                if "span" in contributor and contributor["span"] != (raw_entity.get("span") or {}):
                    _fail("contributor span contradicts its canonical entity")
                file = files.get(str(raw_entity.get("file_id")))
                if "path" in contributor and file is not None and contributor["path"] != file["path"]:
                    _fail("contributor path contradicts its canonical file")


def verify_dcp_mappings(
    root: Path, oracle: Any, rows: Sequence[Mapping[str, Any]], inventory: Mapping[str, Any]
) -> None:
    from .semantic_verification import _claim_mapping, _fail

    evidence = "dcp-evidence-inventory.json"
    emitted = inventory["terminal"] == "EMITTED_EXPLICIT_ADAPTED_INPUT"
    raw_entities = oracle.entity_rows()
    annotations = {row["id"]: row for row in oracle.family("annotation_facts")}
    expected: list[dict[str, Any]] = []

    def add(
        ids: list[str],
        facts: list[str],
        artifact: str,
        pointer: str,
        roles: list[str],
        ordinal: int,
        source: str,
        status: str,
        *,
        annotation_roles: Sequence[tuple[str, str, bool]] = (),
        **extra: Any,
    ) -> None:
        expected.append(
            {
                "canonical_ids": ids,
                "parser_fact_ids": facts,
                "native_artifact": artifact,
                "native_location": pointer,
                "native_pointer": pointer,
                "roles": roles,
                "output_ordinal": ordinal,
                "source_pointer": source,
                "mapping_status": status,
                "_annotation_roles": annotation_roles,
                **extra,
            }
        )

    for outside_ordinal, outside in enumerate(inventory["outside_treatment_annotations"]):
        ann = outside["annotation"]
        identifier = outside["target_canonical_id"]
        add(
            [identifier] if identifier in raw_entities else [],
            [ann["annotation_id"]],
            evidence,
            f"/outside_treatment_annotations/{outside_ordinal}/annotation",
            ["ANNOTATION_EVIDENCE", "OUTSIDE_TREATMENT"],
            outside_ordinal,
            ann["source_pointer"],
            "OMITTED",
            annotation_roles=[(ann["annotation_id"], "OUTSIDE_TREATMENT", False)],
            output_identity=ann["annotation_id"],
        )

    for gate_ordinal, gate in enumerate(inventory["gates"]):
        entity_id = gate["canonical_id"]
        table_pointer = gate["native_target"]
        base_pointer = f"/gates/{gate_ordinal}"
        targets: list[tuple[Any, str, tuple[tuple[str, str], ...]]] = [
            (gate, base_pointer, (("entity_annotations", "ENTITY"), ("table_annotations", "TABLE")))
        ]
        targets += [
            (
                field,
                f"{base_pointer}/fields/{ordinal}",
                (
                    ("column_annotations", "COLUMN"),
                    ("id_annotations", "PRIMARY_KEY"),
                    ("join_column_annotations", "FOREIGN_KEY"),
                ),
            )
            for ordinal, field in enumerate(gate["fields"])
        ]
        for target, target_pointer, families in targets:
            for family, _role in families:
                for annotation_ordinal, ann in enumerate(target[family]):
                    add(
                        [target["canonical_id"]],
                        [ann["annotation_id"]],
                        evidence,
                        f"{target_pointer}/{family}/{annotation_ordinal}",
                        ["ANNOTATION_EVIDENCE"],
                        annotation_ordinal,
                        ann["source_pointer"],
                        "FULL",
                        annotation_roles=[(ann["annotation_id"], "ANNOTATION_EVIDENCE", False)],
                        output_identity=ann["annotation_id"],
                    )
        for field_ordinal, field in enumerate(gate["fields"]):
            if field["evidence_status"] == "NO_EXPLICIT_COLUMN_JOIN_OR_ID":
                add(
                    [field["canonical_id"]],
                    [field["canonical_id"]],
                    evidence,
                    f"{base_pointer}/fields/{field_ordinal}",
                    ["FIELD_WITHOUT_EXPLICIT_ORM_IDENTITY"],
                    field_ordinal,
                    field["source_pointer"],
                    "OMITTED",
                    output_identity=field["canonical_id"],
                    candidate_denominator=inventory["counts"]["entity_owned_fields"],
                    omission_reason="NO_EXPLICIT_COLUMN_JOIN_OR_ID",
                    omission_severity="S3_HIGH",
                )
        if not emitted:
            for target, pointer, families in targets:
                ordinal = gate_ordinal if target is gate else gate["fields"].index(target)
                for family, role in families:
                    for ann in target[family]:
                        add(
                            [entity_id] if target is gate else [entity_id, target["canonical_id"]],
                            [ann["annotation_id"]],
                            evidence,
                            pointer,
                            [role] if target is gate else ["FIELD", role],
                            ordinal,
                            gate["source_pointer"] if role == "ENTITY" else ann["source_pointer"],
                            "UNSUPPORTED",
                            annotation_roles=[(ann["annotation_id"], role, False)],
                        )
            continue
        for role, family in (("ENTITY", "entity_annotations"), ("TABLE", "table_annotations")):
            ann = gate[family][0]
            source = (
                gate["source_pointer"]
                if role == "ENTITY"
                else next(
                    member["member_source_pointer"]
                    for member in ann["members"]
                    if member["member_name"] == "name" and member["member_origin"] == "EXPLICIT"
                )
            )
            add(
                [entity_id],
                [ann["annotation_id"]],
                "data.json",
                table_pointer,
                [role],
                gate_ordinal,
                source,
                "FULL",
                annotation_roles=[(ann["annotation_id"], role, role == "TABLE")],
            )
        for field in gate["fields"]:
            for pointer in field["native_targets"]:
                role = (
                    "COLUMN"
                    if "/columns/" in pointer
                    else "FOREIGN_KEY"
                    if "/foreignKeys/" in pointer
                    else "PRIMARY_KEY"
                )
                ordinal = int(pointer.rsplit("/", 1)[-1]) if pointer.rsplit("/", 1)[-1].isdigit() else 0
                family = {
                    "COLUMN": "column_annotations",
                    "FOREIGN_KEY": "join_column_annotations",
                    "PRIMARY_KEY": "id_annotations",
                }[role]
                ann = field[family][0]
                facts = [ann["annotation_id"]]
                specs = [(ann["annotation_id"], role, role != "PRIMARY_KEY")]
                if role == "PRIMARY_KEY":
                    facts.append(field["column_annotations"][0]["annotation_id"])
                    specs.append((facts[-1], "PRIMARY_KEY_NAME", True))
                    source = ann["source_pointer"]
                else:
                    source = next(
                        member["member_source_pointer"]
                        for member in ann["members"]
                        if member["member_name"] == "name" and member["member_origin"] == "EXPLICIT"
                    )
                add(
                    [entity_id, field["canonical_id"]],
                    facts,
                    "data.json",
                    pointer,
                    ["PRIMARY_KEY"] if role == "PRIMARY_KEY" else ["FIELD", role],
                    ordinal,
                    source,
                    "FULL",
                    annotation_roles=specs,
                )
    if not inventory["gates"]:
        for ordinal, entity in enumerate(inventory["universes"]["parser_types"]["entities"]):
            add(
                [entity["canonical_id"]],
                [],
                evidence,
                f"/universes/parser_types/entities/{ordinal}",
                ["ENTITY", "ORM_ENTITY_CANDIDATE_REJECTED"],
                ordinal,
                entity["source_pointer"],
                "OMITTED",
            )
    for ordinal, defect in enumerate(inventory["defects"]):
        ids = [value for value in (defect["entity_id"], defect["field_id"]) if value is not None]
        source = (
            "/annotation_facts"
            if not ids
            else next(f"/entities/{i}" for i, row in enumerate(oracle.family("entities")) if row["id"] == ids[-1])
        )
        add(
            ids,
            defect["parser_fact_ids"],
            evidence,
            f"/defects/{ordinal}",
            ["MANDATORY_GATE_FAILURE"],
            ordinal,
            source,
            "UNSUPPORTED",
        )

    actual = [row for row in rows if "GOVERNED_SOURCE_FILE" not in row.get("roles", [])]

    def key(row: Mapping[str, Any]) -> tuple[Any, ...]:
        return (
            row["native_artifact"],
            row["native_location"],
            tuple(row["roles"]),
            tuple(row["canonical_ids"]),
            tuple(row["parser_fact_ids"]),
        )

    if Counter(map(key, actual)) != Counter(map(key, expected)):
        _fail("DCP mapping multiset has missing, duplicate or extra evidence/native roles")
    lookup = {key(row): row for row in actual}
    for expected_row in expected:
        row = lookup[key(expected_row)]
        _claim_mapping(rows, row)
        specs = expected_row.pop("_annotation_roles")
        for field, value in expected_row.items():
            if row.get(field) != value:
                _fail(f"DCP mapping {field} contradicts the exact annotation/native binding")
        expected_members = []
        for ann_id, role, name_only in specs:
            ann = annotations[ann_id]
            members = ann.get("member_values", [])
            selected: list[tuple[int | None, Any]] = [
                (i, member)
                for i, member in enumerate(members)
                if not name_only or (member.get("member_name") == "name" and member.get("origin") == "EXPLICIT")
            ]
            if not selected:
                selected = [(None, None)]
            for ordinal, member in selected:
                expected_members.append((ann_id, role, ordinal, member))
        contributors = row.get("contributors", [])
        if specs and len(contributors) != len(expected_members):
            _fail("DCP mapping loses or adds an annotation member contributor")
        for contributor, (ann_id, role, member_ordinal, member) in zip(
            contributors, expected_members, strict=bool(specs)
        ):
            ann = annotations[ann_id]
            ann_pointer = next(
                f"/annotation_facts/{i}"
                for i, value in enumerate(oracle.family("annotation_facts"))
                if value["id"] == ann_id
            )
            member_pointer = f"{ann_pointer}/member_values/{member_ordinal}" if member_ordinal is not None else None
            normalized = member.get("normalized_value") if member else None
            resolution = member.get("resolution") if member else None
            exact = {
                "annotation_id": ann_id,
                "annotation_descriptor": ann["annotation_type"]["descriptor"],
                "annotation_resolution_status": ann["annotation_type"]["status"],
                "canonical_id": ann["target_id"],
                "annotation_source_pointer": ann_pointer,
                "member_source_pointer": member_pointer,
                "source_pointer": member_pointer or ann_pointer,
                "member_name": member.get("member_name") if member else None,
                "member_origin": member.get("origin") if member else None,
                "member_resolution_status": resolution.get("status") if isinstance(resolution, Mapping) else None,
                "raw_value": member.get("raw_value", member.get("raw_expression")) if member else None,
                "canonical_value": normalized.get("canonical_value") if isinstance(normalized, Mapping) else None,
                "role": role,
                "native_artifact": "data.json" if row["native_artifact"] == "data.json" else None,
                "native_pointer": row["native_pointer"] if row["native_artifact"] == "data.json" else None,
                "native_value": normalized.get("canonical_value")
                if row["native_artifact"] == "data.json" and isinstance(normalized, Mapping)
                else None,
            }
            if any(contributor.get(field) != value for field, value in exact.items()):
                _fail("DCP contributor contradicts exact raw annotation/member identity or value")


def verify_mo2om_contributors(oracle: Any, rows: Sequence[Mapping[str, Any]], admitted: Sequence[Any]) -> None:
    from .semantic_verification import _fail

    positions = {entity.canonical_id: ordinal for ordinal, entity in enumerate(admitted)}
    alias_counts = Counter(entity.simple_name for entity in admitted)
    types = {entity.canonical_id: entity for entity in oracle.entities("TYPE")}
    type_pointers = {
        str(row["entity_id"]): f"/java_types/{ordinal}" for ordinal, row in enumerate(oracle.family("java_types"))
    }
    modifiers: dict[str, list[dict[str, Any]]] = {}
    for wrapper_ordinal, wrapper in enumerate(oracle.extension_payloads()):
        for ordinal, raw in enumerate(wrapper.get("payload", {}).get("declarations", [])):
            if raw.get("kind") == "TYPE_DETAIL" and isinstance(raw.get("base_entity_id"), str):
                modifiers.setdefault(raw["base_entity_id"], []).append(
                    {
                        "parser_fact_id": raw.get("id"),
                        "source_pointer": f"/extensions/{wrapper_ordinal}/payload/declarations/{ordinal}",
                        "role": "NATIVE_DECLARATION_MODIFIER_EVIDENCE",
                        "modifiers": raw.get("modifiers", []),
                    }
                )
    for row in rows:
        if row.get("canonical_kinds") != ["TYPE"]:
            continue
        entity = types[row["canonical_ids"][0]]
        detail = oracle.details("TYPE")[entity.canonical_id]
        is_admitted = entity.canonical_id in positions
        expected = [
            {
                "canonical_id": entity.canonical_id,
                "entity_kind": "TYPE",
                "semantic_key": entity.semantic_key,
                "source_pointer": entity.source_pointer,
                "span": entity.span,
                "path": entity.path,
                "role": "NATIVE_DECLARATION_ADMITTED" if is_admitted else "NATIVE_DECLARATION_OMITTED",
                "native_record_ordinal": None,
                "native_alias": entity.simple_name,
                "declaration_kind": detail.get("declaration_kind"),
                "nesting_kind": detail.get("nesting_kind"),
            },
            {
                "canonical_id": entity.canonical_id,
                "source_pointer": type_pointers[entity.canonical_id],
                "role": "NATIVE_DECLARATION_KIND_EVIDENCE",
            },
            *[dict(item) for item in modifiers.get(entity.canonical_id, [])],
        ]
        if is_admitted:
            expected[0]["adapter_candidate_ordinal"] = positions[entity.canonical_id]
        for ordinal, item in enumerate(expected):
            item["contributor_ordinal"] = ordinal
        if row.get("contributors") != expected:
            _fail("Mo2oM declaration mapping loses exact admission/kind/modifier contributors")
        required = {
            "canonical_ids": [entity.canonical_id],
            "parser_fact_ids": [entity.canonical_id],
            "native_artifact": "OneFileSource.java",
            "native_location": f"native-alias:{entity.simple_name}"
            if is_admitted
            else "OMITTED_NATIVE_DECLARATION_KIND",
            "mapping_status": ("COLLISION" if alias_counts[entity.simple_name] > 1 else "PARTIAL")
            if is_admitted
            else "OMITTED",
            "roles": ["NATIVE_SIMPLE_NAME_ENTITY"] if is_admitted else ["OMITTED_DECLARATION_KIND"],
            "evidence_refs": [],
            "source_pointer": entity.source_pointer,
            "source_spans": [entity.span],
            "semantic_keys": [entity.semantic_key],
            "parser_family": "entities/java_types/declarations",
            "source_files": [entity.path],
            "output_identity": entity.canonical_id,
            "output_ordinal": None,
            "native_pointer": None,
            "transformation_ids": ["MO2OM-COLLISION-001"],
        }
        if not is_admitted:
            required.update(
                candidate_denominator=len(types),
                omission_reason="PINNED_CLASS_OR_INTERFACE_AND_NOT_INNER_CLASS_PREDICATE_REJECTED",
                omission_severity="S3_HIGH",
            )
        if any(row.get(field) != value for field, value in required.items()):
            _fail("Mo2oM declaration mapping metadata contradicts exact raw identity")


def verify_magnet_contributors(
    oracle: Any,
    rows: Sequence[Mapping[str, Any]],
    entities: Sequence[Any],
    documents: Sequence[Mapping[str, Any]],
    occurrences: Sequence[Any],
) -> None:
    from .semantic_verification import _catalog, _extension_catalog, _fail, _utf8

    by_id = {entity.canonical_id: entity for entity in oracle.entities("EXECUTABLE")}
    axes = {entity.canonical_id: ordinal for ordinal, entity in enumerate(entities)}
    owners = {entity.canonical_id: entity for entity in oracle.entities("TYPE")}
    catalogs = {}
    for family in ("entities", "lexical_facts", "comment_facts", "invocation_sites", "relations"):
        catalogs.update(_catalog(oracle, family))
    catalogs.update(_extension_catalog(oracle, "invocation_details"))

    def entity_part(identifier: str, role: str, **positions: Any) -> dict[str, Any]:
        entity = by_id[identifier]
        return {
            "canonical_id": identifier,
            "entity_kind": "EXECUTABLE",
            "semantic_key": entity.semantic_key,
            "source_pointer": entity.source_pointer,
            "span": entity.span,
            "path": entity.path,
            "role": role,
            "owner_id": entity.owner_id,
            "signature": entity.signature,
            **positions,
        }

    def fact_part(identifier: str, role: str, **positions: Any) -> dict[str, Any]:
        raw = catalogs[identifier]
        span = raw["span"]
        return {
            "parser_fact_id": identifier,
            "semantic_key": raw["semantic_key"],
            "source_pointer": raw["source_pointer"],
            "span": span,
            "file_id": span.get("file_id"),
            "path": oracle.file_rows().get(str(span.get("file_id")), {}).get("path"),
            "role": role,
            **positions,
        }

    for row in rows:
        roles = row["roles"]
        identifiers = row["canonical_ids"]
        identifier = identifiers[0]
        axis = axes.get(identifier)
        expected = []
        if roles == ["EXECUTABLE_NODE"]:
            entity = by_id[identifier]
            owner = owners.get(entity.owner_id or oracle.owner_type_id(identifier) or "")
            alias = (
                f"{owner.qualified_name}.{entity.simple_name}"
                if owner is not None and owner.qualified_name and entity.simple_name
                else None
            )
            expected = [
                entity_part(
                    identifier,
                    "EXECUTABLE_NODE",
                    native_row_ordinal=axis,
                    native_axis_ordinal=axis,
                    dotted_alias=alias,
                    alias_absence_reason="OWNER_QUALIFIED_NAME_OR_EXECUTABLE_NAME_ABSENT" if alias is None else None,
                )
            ]
        elif roles == ["EXECUTABLE_DOCUMENT"]:
            assert axis is not None
            for ordinal, part in enumerate(documents[axis]["components"]):
                import hashlib

                text = str(part["text"]).encode("utf8")
                expected.append(
                    fact_part(
                        part["fact_id"],
                        f"{part['kind']}_DOCUMENT_COMPONENT",
                        native_record_ordinal=axis,
                        component_ordinal=ordinal,
                        content_sha256=hashlib.sha256(text).hexdigest(),
                        content_utf8_byte_count=len(text),
                    )
                )
        elif roles == ["ADJACENCY_ROW_AXIS", "ADJACENCY_COLUMN_AXIS"]:
            expected = [
                entity_part(identifier, "ADJACENCY_AXIS", native_row_axis_ordinal=axis, native_column_axis_ordinal=axis)
            ]
        elif roles == ["KDM_NATIVE_TARGET_ABSENT"]:
            expected = [
                entity_part(
                    identifier,
                    "KDM_NATIVE_TARGET_ABSENT",
                    native_axis_ordinal=axis,
                    native_target=None,
                    null_reason="KDM_XMI_AND_SOURCE_TO_KDM_MAPPING_ABSENT_FROM_FROZEN_PARSER",
                )
            ]
        elif roles == ["EMPTY_EXECUTABLE_DOCUMENT"]:
            expected = [entity_part(identifier, "EMPTY_EXECUTABLE_DOCUMENT", native_record_ordinal=axis)]
        elif roles == ["DOTTED_ALIAS_COLLISION_GROUP"]:
            alias = str(row["native_location"]).removeprefix("dotted-alias-collision:")
            expected = [
                entity_part(value, "DOTTED_ALIAS_COLLISION_MEMBER", native_axis_ordinal=axes[value], dotted_alias=alias)
                for value in identifiers
            ]
        elif roles == ["IMPLICIT_METHOD_INITIALIZER_EXCLUSION"]:
            expected = [
                entity_part(
                    identifier,
                    "IMPLICIT_METHOD_INITIALIZER_EXCLUSION",
                    native_row_ordinal=None,
                    native_axis_ordinal=None,
                )
            ]
        elif roles == ["SYMMETRIC_NONZERO_ADJACENCY_PAIR"]:
            expected = [
                entity_part(value, "ADJACENCY_ENDPOINT", native_axis_ordinal=axes[value]) for value in identifiers
            ]
        elif roles == ["SELF_PAIR_REMOVED_FROM_ADJACENCY"]:
            expected = [
                entity_part(
                    identifier,
                    "SELF_PAIR_REMOVAL",
                    native_axis_ordinal=axis,
                    accepted_self_occurrence_count=sum(
                        c.source_id == identifier and c.target_id == identifier for c in occurrences
                    ),
                )
            ]
        elif roles in (["TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE"], ["NONSELECTED_INVOCATION_KIND"]):
            role = (
                "REJECTED_OCCURRENCE_ENDPOINT"
                if roles == ["TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE"]
                else "NONSELECTED_KIND_ENDPOINT"
            )
            expected = [
                entity_part(value, role, native_axis_ordinal=axes.get(value), native_occurrence_ordinal=None)
                for value in identifiers
            ]
        elif roles == ["CALL_SOURCE", "CALL_TARGET"]:
            ordinal = int(str(row["native_pointer"]).rsplit("/", 1)[1])
            call = occurrences[ordinal]
            expected = [
                entity_part(
                    call.source_id, "CALL_SOURCE", native_axis_ordinal=axes[call.source_id], occurrence_ordinal=ordinal
                ),
                entity_part(
                    call.target_id, "CALL_TARGET", native_axis_ordinal=axes[call.target_id], occurrence_ordinal=ordinal
                ),
            ]
            expected.extend(
                fact_part(value, "INVOCATION_PROVENANCE", occurrence_ordinal=ordinal)
                for value in sorted(set(call.parser_fact_ids), key=_utf8)
            )
        else:
            _fail(f"unknown MAGNET evidence contributor role: {roles}")
        for ordinal, item in enumerate(expected):
            item["contributor_ordinal"] = ordinal
        if row.get("contributors") != expected:
            _fail(f"MAGNET {roles} contributors contradict complete raw identity, provenance or native axes")
        if row.get("semantic_keys") != [by_id[value].semantic_key for value in identifiers] or row.get(
            "source_files"
        ) != list(dict.fromkeys(by_id[value].path for value in identifiers)):
            _fail("MAGNET mapping source metadata contradicts exact canonical endpoints")
