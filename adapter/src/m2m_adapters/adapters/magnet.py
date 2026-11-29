from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Mapping
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, EntityRecord, Terminal
from ..core.profile import SCIENTIFIC_PROFILE_ID
from ..core.relations import DEFAULT_INVOCATION_KINDS, binary_symmetric_adjacency, local_invocation_occurrences
from ..core.serialization import write_adjacency_npz, write_csv, write_json, write_jsonl
from ..core.text import map_comment_facts_to_owners, map_lexical_facts_to_owners
from .base import BaseAdapter, SubjectIndexLike, loss_entry, mapping_entry, operation, stable_id
from .matrix_common import (
    carrier_facts,
    carrier_resolution_loss,
    isolated_count,
    isolated_entity_ids,
    owner_map,
)


def _raw_text(fact: dict[str, Any]) -> str:
    for name in ("exact_source_slice", "raw_text"):
        value = fact.get(name)
        if isinstance(value, str) and value:
            return value
    return ""


def _fact_id(fact: dict[str, Any]) -> str:
    for name in ("id", "entity_id", "canonical_id"):
        value = fact.get(name)
        if isinstance(value, str) and value:
            return value
    raise ValueError("MAGNET document component is missing Parser fact identity")


def _component(kind: str, fact_id: str, text: str, span: Any) -> dict[str, Any]:
    return {"kind": kind, "fact_id": fact_id, "text": text, "span": dict(span) if isinstance(span, dict) else {}}


def _base_fact_catalog(index: SubjectIndexLike, family: str) -> dict[str, dict[str, Any]]:
    """Index exact canonical-array pointers without retaining complete payload rows."""

    catalog: dict[str, dict[str, Any]] = {}
    for ordinal, raw in enumerate(index.iter_family(family)):
        if not isinstance(raw, Mapping):
            continue
        fact_id = next(
            (
                value
                for name in ("id", "entity_id", "canonical_id")
                if isinstance((value := raw.get(name)), str) and value
            ),
            None,
        )
        if fact_id is None:
            continue
        if fact_id in catalog:
            raise ValueError(f"duplicate {family} identity while building MAGNET pointers: {fact_id}")
        catalog[fact_id] = {
            "source_pointer": f"/{family}/{ordinal}",
            "semantic_key": raw.get("semantic_key"),
            "span": dict(raw["span"]) if isinstance(raw.get("span"), Mapping) else {},
        }
    return catalog


def _extension_fact_catalog(index: SubjectIndexLike, family: str) -> dict[str, dict[str, Any]]:
    """Index pointers into the real extension-wrapper array when that API is available."""

    catalog: dict[str, dict[str, Any]] = {}
    payload_iterator = getattr(index, "iter_extension_payloads", None)
    if callable(payload_iterator):
        for wrapper_ordinal, wrapper in enumerate(payload_iterator()):
            payload = wrapper.get("payload") if isinstance(wrapper, Mapping) else None
            rows = payload.get(family) if isinstance(payload, Mapping) else None
            if not isinstance(rows, list):
                continue
            for ordinal, raw in enumerate(rows):
                if not isinstance(raw, Mapping):
                    continue
                fact_id = next(
                    (
                        value
                        for name in ("id", "entity_id", "canonical_id")
                        if isinstance((value := raw.get(name)), str) and value
                    ),
                    None,
                )
                if fact_id is None:
                    continue
                if fact_id in catalog:
                    raise ValueError(f"duplicate {family} extension identity: {fact_id}")
                catalog[fact_id] = {
                    "source_pointer": f"/extensions/{wrapper_ordinal}/payload/{family}/{ordinal}",
                    "semantic_key": raw.get("semantic_key"),
                    "span": dict(raw["span"]) if isinstance(raw.get("span"), Mapping) else {},
                }
        return catalog

    # Minimal protocol fixtures do not expose wrapper records. This fallback is
    # deterministic; production SubjectIndex always takes the exact branch above.
    for ordinal, raw in enumerate(index.iter_extension_family(family)):
        if not isinstance(raw, Mapping):
            continue
        fact_id = raw.get("id")
        if isinstance(fact_id, str) and fact_id:
            catalog[fact_id] = {
                "source_pointer": f"/extensions/0/payload/{family}/{ordinal}",
                "semantic_key": raw.get("semantic_key"),
                "span": dict(raw["span"]) if isinstance(raw.get("span"), Mapping) else {},
            }
    return catalog


def _entity_contributor(
    entity: EntityRecord,
    source_pointer: str,
    role: str,
    **positions: Any,
) -> dict[str, Any]:
    contributor: dict[str, Any] = {
        "canonical_id": entity.canonical_id,
        "entity_kind": entity.entity_kind or "EXECUTABLE",
        "semantic_key": entity.semantic_key,
        "source_pointer": source_pointer,
        "span": entity.span,
        "path": entity.path,
        "role": role,
        "owner_id": entity.owner_id,
        "signature": entity.signature,
    }
    contributor.update(positions)
    return contributor


def _fact_contributor(
    fact_id: str,
    evidence: Mapping[str, Any],
    role: str,
    **positions: Any,
) -> dict[str, Any]:
    raw_span = evidence.get("span")
    span = dict(raw_span) if isinstance(raw_span, Mapping) else {}
    contributor: dict[str, Any] = {
        "parser_fact_id": fact_id,
        "semantic_key": evidence.get("semantic_key"),
        "source_pointer": evidence.get("source_pointer"),
        "span": span,
        "file_id": span.get("file_id"),
        "path": evidence.get("path"),
        "role": role,
    }
    contributor.update(positions)
    return contributor


def _method_document(
    entity: EntityRecord,
    owner: EntityRecord | None,
    lexical: tuple[object, ...],
    comments: tuple[object, ...],
) -> dict[str, Any]:
    components: list[dict[str, Any]] = []
    parser_fact_ids: list[str] = [entity.canonical_id]
    if entity.exact_source_slice:
        components.append(_component("EXECUTABLE_SLICE", entity.canonical_id, entity.exact_source_slice, entity.span))
    for kind, rows in (("LEXICAL", lexical), ("COMMENT", comments)):
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            text = _raw_text(raw)
            if not text:
                continue
            fact_id = _fact_id(raw)
            components.append(_component(kind, fact_id, text, raw.get("span")))
            parser_fact_ids.append(fact_id)
    document = "\n".join(str(component["text"]) for component in components)
    owner_id = entity.owner_id or (owner.canonical_id if owner is not None else "")
    qualified_type = owner.qualified_name if owner is not None else None
    return {
        "canonical_id": entity.canonical_id,
        "qualified_type": qualified_type or (owner.native_alias if owner is not None else ""),
        "signature": entity.signature or entity.semantic_key,
        "owner_id": owner_id,
        "path": entity.path,
        "span": entity.span,
        "implicit": entity.implicit,
        "origin": entity.origin,
        "source_slice": entity.exact_source_slice,
        "document": document,
        "document_hash": hashlib.sha256(document.encode("utf-8")).hexdigest(),
        "parser_fact_ids": sorted(set(parser_fact_ids), key=lambda value: value.encode("utf-8")),
        "components": components,
    }


def _dotted_alias(entity: EntityRecord, owner: EntityRecord | None) -> str | None:
    """Display-only no-signature alias; absent owner names remain absent."""
    if owner is None or not owner.qualified_name or not entity.simple_name:
        return None
    return f"{owner.qualified_name}.{entity.simple_name}"


class MagnetAdapter(BaseAdapter):
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        scope = getattr(index, "neutral_families", None)
        if callable(scope):
            # Preserve the original identity/admission validation boundary first.
            index.executables()
        operation_scope = (
            scope(
                ("entities", "relations", "invocation_sites", "lexical_facts", "comment_facts"),
                role="writer:magnet",
                configuration=config,
            )
            if callable(scope)
            else nullcontext()
        )
        with operation_scope:
            return self._adapt(index, staging, config)

    def _adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        parser_executables = list(index.executables())
        entity_catalog = _base_fact_catalog(index, "entities")
        relation_catalog = _base_fact_catalog(index, "relations")
        invocation_site_catalog = _base_fact_catalog(index, "invocation_sites")
        lexical_catalog = _base_fact_catalog(index, "lexical_facts")
        comment_catalog = _base_fact_catalog(index, "comment_facts")
        invocation_detail_catalog = _extension_fact_catalog(index, "invocation_details")
        entities = [
            row
            for row in parser_executables
            if row.executable_kind == "CONSTRUCTOR" or (row.executable_kind in {None, "METHOD"} and not row.implicit)
        ]
        entities.sort(key=lambda row: row.canonical_id.encode("utf-8"))
        admitted_ids = {row.canonical_id for row in entities}
        excluded_initializers = [row for row in parser_executables if row.canonical_id not in admitted_ids]
        ids = [row.canonical_id for row in entities]
        axis_by_id = {canonical_id: ordinal for ordinal, canonical_id in enumerate(ids)}
        fallback_entities = [*index.types(), *parser_executables, *index.fields()]
        path_by_file_id = {entity.file_id: entity.path for entity in fallback_entities}
        for catalog in (
            entity_catalog,
            relation_catalog,
            invocation_site_catalog,
            lexical_catalog,
            comment_catalog,
            invocation_detail_catalog,
        ):
            for catalog_row in catalog.values():
                catalog_row["path"] = path_by_file_id.get(catalog_row["span"].get("file_id"))
        for ordinal, entity in enumerate(fallback_entities):
            entity_catalog.setdefault(
                entity.canonical_id,
                {
                    "source_pointer": f"/entities/{ordinal}",
                    "semantic_key": entity.semantic_key,
                    "span": entity.span,
                },
            )
        type_by_id = {row.canonical_id: row for row in index.types()}
        dotted_alias_by_id = {
            entity.canonical_id: _dotted_alias(
                entity, type_by_id.get(entity.owner_id or index.owner_type_id(entity.canonical_id) or "")
            )
            for entity in entities
        }
        lexical_facts = list(index.lexical())
        comment_facts = list(index.comments())
        ownership = owner_map(index, [*lexical_facts, *comment_facts])
        lexical_by_owner = map_lexical_facts_to_owners(ids, lexical_facts, ownership)
        comments_by_owner = map_comment_facts_to_owners(ids, comment_facts, ownership)
        documents = [
            _method_document(
                entity,
                type_by_id.get(entity.owner_id or index.owner_type_id(entity.canonical_id) or ""),
                lexical_by_owner[entity.canonical_id],
                comments_by_owner[entity.canonical_id],
            )
            for entity in entities
        ]
        empty_documents = [row for row in documents if not row["document"]]
        document_hashes = {row["canonical_id"]: row["document_hash"] for row in documents}
        node_rows = [
            {
                "canonical_id": entity.canonical_id,
                "qualified_type": document["qualified_type"],
                "signature": document["signature"],
                "owner_id": document["owner_id"],
                "path": entity.path,
                "start_utf8_byte": entity.span.get("start_utf8_byte", entity.start_utf8_byte),
                "end_utf8_byte": entity.span.get("end_utf8_byte", entity.start_utf8_byte),
                "implicit": str(entity.implicit).lower(),
                "origin": entity.origin,
                "document_hash": document_hashes[entity.canonical_id],
            }
            for entity, document in zip(entities, documents, strict=True)
        ]
        raw_calls = list(index.local_call_occurrences())
        excluded_endpoint_calls = [
            row
            for row in raw_calls
            if row.get("kind") in DEFAULT_INVOCATION_KINDS
            and (row.get("source_id") not in admitted_ids or row.get("target_id") not in admitted_ids)
        ]
        excluded_kind_calls = [row for row in raw_calls if row.get("kind") not in DEFAULT_INVOCATION_KINDS]
        occurrences = [
            row
            for row in local_invocation_occurrences(raw_calls, endpoint_level="executable")
            if row.source_id in admitted_ids and row.target_id in admitted_ids
        ]
        raw_call_by_fact_id: dict[str, dict[str, Any]] = {}
        for row in raw_calls:
            raw_fact_ids = {
                value
                for value in [
                    row.get("id"),
                    row.get("relation_id"),
                    row.get("site_id"),
                    *(row.get("parser_fact_ids", []) if isinstance(row.get("parser_fact_ids"), list) else []),
                ]
                if isinstance(value, str) and value
            }
            for fact_id in raw_fact_ids:
                raw_call_by_fact_id.setdefault(fact_id, row)
        fact_catalog = {**relation_catalog, **invocation_site_catalog, **invocation_detail_catalog}
        occurrence_rows: list[dict[str, Any]] = []
        occurrence_mappings: list[dict[str, Any]] = []
        for occurrence_ordinal, occurrence in enumerate(occurrences):
            occurrence_id = stable_id(
                "occurrence",
                occurrence.source_id,
                occurrence.target_id,
                occurrence.kind,
                *occurrence.parser_fact_ids,
                json.dumps(occurrence.span or {}, sort_keys=True, separators=(",", ":")),
            )
            source_axis = axis_by_id[occurrence.source_id]
            target_axis = axis_by_id[occurrence.target_id]
            occurrence_rows.append(
                {
                    "occurrence_ordinal": occurrence_ordinal,
                    "occurrence_id": occurrence_id,
                    "source": occurrence.source_id,
                    "target": occurrence.target_id,
                    "source_axis_ordinal": source_axis,
                    "target_axis_ordinal": target_axis,
                    "direction": "DIRECTED_SOURCE_TO_TARGET",
                    "invocation_kind": occurrence.kind,
                    "parser_fact_ids": json.dumps(
                        list(occurrence.parser_fact_ids), ensure_ascii=False, separators=(",", ":")
                    ),
                    "source_span": json.dumps(
                        occurrence.span or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                    ),
                }
            )
            raw_call = next(
                (
                    raw_call_by_fact_id[fact_id]
                    for fact_id in occurrence.parser_fact_ids
                    if fact_id in raw_call_by_fact_id
                ),
                {},
            )
            fact_contributors: list[dict[str, Any]] = []
            for fact_id in occurrence.parser_fact_ids:
                evidence = fact_catalog.get(fact_id)
                if evidence is None:
                    nested = next(
                        (
                            candidate
                            for name in ("relation", "site", "invocation_detail")
                            if isinstance((candidate := raw_call.get(name)), Mapping) and candidate.get("id") == fact_id
                        ),
                        {},
                    )
                    evidence = {
                        "source_pointer": f"/relations/{occurrence_ordinal}",
                        "semantic_key": nested.get("semantic_key"),
                        "span": nested.get("span", occurrence.span or {}),
                    }
                fact_contributors.append(
                    _fact_contributor(
                        fact_id,
                        evidence,
                        "INVOCATION_PROVENANCE",
                        occurrence_ordinal=occurrence_ordinal,
                    )
                )
            primary_source_pointer = next(
                (
                    str(relation_catalog[fact_id]["source_pointer"])
                    for fact_id in occurrence.parser_fact_ids
                    if fact_id in relation_catalog
                ),
                next(
                    (
                        str(fact_catalog[fact_id]["source_pointer"])
                        for fact_id in occurrence.parser_fact_ids
                        if fact_id in fact_catalog
                    ),
                    f"/relations/{occurrence_ordinal}",
                ),
            )
            occurrence_mappings.append(
                mapping_entry(
                    [occurrence.source_id, occurrence.target_id],
                    list(occurrence.parser_fact_ids),
                    "occurrences.csv",
                    f"row:{occurrence_ordinal};source-axis:{source_axis};target-axis:{target_axis}",
                    spans=[dict(occurrence.span)] if occurrence.span is not None else [],
                    canonical_kinds=["EXECUTABLE", "EXECUTABLE"],
                    native_pointer=f"/occurrences/{occurrence_ordinal}",
                    roles=["CALL_SOURCE", "CALL_TARGET"],
                    transformation_ids=["MAGNET-OCCURRENCES-001", "MAGNET-ADJACENCY-001"],
                    source_pointer=primary_source_pointer,
                    contributors=[
                        _entity_contributor(
                            entities[source_axis],
                            str(entity_catalog[occurrence.source_id]["source_pointer"]),
                            "CALL_SOURCE",
                            native_axis_ordinal=source_axis,
                            occurrence_ordinal=occurrence_ordinal,
                        ),
                        _entity_contributor(
                            entities[target_axis],
                            str(entity_catalog[occurrence.target_id]["source_pointer"]),
                            "CALL_TARGET",
                            native_axis_ordinal=target_axis,
                            occurrence_ordinal=occurrence_ordinal,
                        ),
                        *fact_contributors,
                    ],
                )
            )
        adjacency = binary_symmetric_adjacency(ids, occurrences)
        for ordinal in range(len(ids)):
            adjacency[ordinal, ordinal] = 0.0
        directed_pair_counts = Counter((row.source_id, row.target_id) for row in occurrences)
        directed_nonself_pairs = {
            (row.source_id, row.target_id) for row in occurrences if row.source_id != row.target_id
        }
        undirected_nonself_pairs = {
            tuple(sorted((row.source_id, row.target_id), key=lambda value: value.encode("utf-8")))
            for row in occurrences
            if row.source_id != row.target_id
        }
        repeated_occurrence_count = sum(count - 1 for count in directed_pair_counts.values())
        self_occurrences = [row for row in occurrences if row.source_id == row.target_id]
        unique_self_pairs = {row.source_id for row in self_occurrences}
        reciprocal_pairs = {
            tuple(sorted((source, target), key=lambda value: value.encode("utf-8")))
            for source, target in directed_nonself_pairs
            if (target, source) in directed_nonself_pairs
        }
        direction_collapse_count = len(reciprocal_pairs)
        multiplicity_collapse_count = sum(
            count - 1 for (source, target), count in directed_pair_counts.items() if source != target
        )
        alias_members: dict[str, list[tuple[int, EntityRecord]]] = defaultdict(list)
        for ordinal, entity in enumerate(entities):
            alias = dotted_alias_by_id[entity.canonical_id]
            if alias is not None:
                alias_members[alias].append((ordinal, entity))
        dotted_alias_collisions = [
            {
                "dotted_alias": alias,
                "canonical_ids": [entity.canonical_id for _, entity in members],
                "native_axis_ordinals": [ordinal for ordinal, _ in members],
            }
            for alias, members in sorted(alias_members.items(), key=lambda item: item[0].encode("utf-8"))
            if len(members) > 1
        ]
        write_csv(
            staging / "nodes.csv",
            node_rows,
            [
                "canonical_id",
                "qualified_type",
                "signature",
                "owner_id",
                "path",
                "start_utf8_byte",
                "end_utf8_byte",
                "implicit",
                "origin",
                "document_hash",
            ],
        )
        write_csv(
            staging / "occurrences.csv",
            occurrence_rows,
            [
                "occurrence_ordinal",
                "occurrence_id",
                "source",
                "target",
                "source_axis_ordinal",
                "target_axis_ordinal",
                "direction",
                "invocation_kind",
                "parser_fact_ids",
                "source_span",
            ],
        )
        write_jsonl(staging / "method-documents.jsonl", documents)
        write_adjacency_npz(staging / "adjacency.npz", adjacency)
        write_json(
            staging / "adapted-runner-contract.json",
            {
                "schema_version": "magnet-parser-frdg-runner-contract-v3",
                "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
                "treatment_id": "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1",
                "node_identity": "canonical executable ID",
                "artifacts": {
                    "nodes": "nodes.csv",
                    "occurrences": "occurrences.csv",
                    "documents": "method-documents.jsonl",
                    "adjacency": "adjacency.npz",
                },
                "adjacency_contract": {
                    "shape": [len(ids), len(ids)],
                    "dtype": "little-endian float64",
                    "values": [0, 1],
                    "symmetric": True,
                    "self_occurrence_diagonal_retained": False,
                    "diagonal_policy": "ZERO_DIAGONAL_SELF_OCCURRENCES_RETAINED_ONLY_IN_OCCURRENCE_LEDGER",
                    "npz_members": ["adjacency.npy"],
                    "accepted_occurrence_count": len(occurrences),
                    "unique_directed_pair_count": len(directed_pair_counts),
                    "unique_undirected_nonself_pair_count": len(undirected_nonself_pairs),
                    "repeated_occurrence_count": repeated_occurrence_count,
                    "self_occurrence_count": len(self_occurrences),
                    "unique_self_pair_count": len(unique_self_pairs),
                    "removed_diagonal_pair_count": len(unique_self_pairs),
                    "reciprocal_undirected_pair_count": len(reciprocal_pairs),
                    "direction_collapse_count": direction_collapse_count,
                    "multiplicity_collapse_count": multiplicity_collapse_count,
                    "axis_alias_collision_groups": dotted_alias_collisions,
                    "dotted_alias_policy": "OWNER_QUALIFIED_NAME_DOT_EXECUTABLE_SIMPLE_NAME_NO_SIGNATURE_DISPLAY_ONLY",
                    "dotted_alias_absent_canonical_ids": [
                        entity.canonical_id for entity in entities if dotted_alias_by_id[entity.canonical_id] is None
                    ],
                },
                "document_contract": {
                    "ordering": "nodes.csv canonical executable order",
                    "sources": ["explicit executable source slice", "linked lexical facts", "linked comment facts"],
                    "hash": "sha256 of UTF-8 LF-joined component text",
                    "document_count": len(documents),
                    "empty_document_count": len(empty_documents),
                },
                "runner_responsibilities": [
                    "tokenizer/model execution",
                    "Word2Vec or other feature construction",
                    "N-by-100 feature matrix and graph_data.npz assembly",
                    "DMoN training, K candidates, selection, decomposition output, and metrics",
                ],
                "prohibited_adapter_outputs": [
                    "KDM/XMI",
                    "fabricated feature matrix",
                    "graph_data.npz",
                    "trained model",
                ],
            },
        )
        node_mappings: list[dict[str, Any]] = []
        for ordinal, entity in enumerate(entities):
            entity_source_pointer = str(entity_catalog[entity.canonical_id]["source_pointer"])
            document_contributors: list[dict[str, Any]] = []
            for component_ordinal, component in enumerate(documents[ordinal]["components"]):
                fact_id = str(component["fact_id"])
                evidence = (
                    entity_catalog.get(fact_id)
                    or lexical_catalog.get(fact_id)
                    or comment_catalog.get(fact_id)
                    or {
                        "source_pointer": entity_source_pointer,
                        "semantic_key": entity.semantic_key,
                        "span": component["span"],
                    }
                )
                document_contributors.append(
                    _fact_contributor(
                        fact_id,
                        evidence,
                        f"{component['kind']}_DOCUMENT_COMPONENT",
                        native_record_ordinal=ordinal,
                        component_ordinal=component_ordinal,
                        content_sha256=hashlib.sha256(str(component["text"]).encode("utf-8")).hexdigest(),
                        content_utf8_byte_count=len(str(component["text"]).encode("utf-8")),
                    )
                )
            node_mappings.extend(
                [
                    mapping_entry(
                        [entity.canonical_id],
                        [entity.canonical_id],
                        "nodes.csv",
                        f"row:{ordinal}",
                        spans=[entity.span],
                        canonical_kinds=["EXECUTABLE"],
                        native_pointer=f"/nodes/{ordinal}",
                        roles=["EXECUTABLE_NODE"],
                        transformation_ids=["MAGNET-NODES-001"],
                        source_pointer=entity_source_pointer,
                        contributors=[
                            _entity_contributor(
                                entity,
                                entity_source_pointer,
                                "EXECUTABLE_NODE",
                                native_row_ordinal=ordinal,
                                native_axis_ordinal=ordinal,
                                dotted_alias=dotted_alias_by_id[entity.canonical_id],
                                alias_absence_reason=(
                                    "OWNER_QUALIFIED_NAME_OR_EXECUTABLE_NAME_ABSENT"
                                    if dotted_alias_by_id[entity.canonical_id] is None
                                    else None
                                ),
                            )
                        ],
                    ),
                    mapping_entry(
                        [entity.canonical_id],
                        documents[ordinal]["parser_fact_ids"],
                        "method-documents.jsonl",
                        f"record:{ordinal}",
                        spans=[entity.span],
                        canonical_kinds=["EXECUTABLE"],
                        native_pointer=f"/records/{ordinal}",
                        roles=["EXECUTABLE_DOCUMENT"],
                        transformation_ids=["MAGNET-DOCUMENTS-001"],
                        source_pointer=entity_source_pointer,
                        content_sha256=str(documents[ordinal]["document_hash"]),
                        content_utf8_byte_count=len(str(documents[ordinal]["document"]).encode("utf-8")),
                        contributors=document_contributors,
                    ),
                    mapping_entry(
                        [entity.canonical_id],
                        [entity.canonical_id],
                        "adjacency.npz",
                        f"axis:{ordinal};row-and-column",
                        spans=[entity.span],
                        canonical_kinds=["EXECUTABLE"],
                        roles=["ADJACENCY_ROW_AXIS", "ADJACENCY_COLUMN_AXIS"],
                        transformation_ids=["MAGNET-ADJACENCY-001"],
                        source_pointer=entity_source_pointer,
                        semantic_keys=[entity.semantic_key],
                        parser_family="entities",
                        source_files=[entity.path],
                        output_ordinal=ordinal,
                        output_identity=entity.canonical_id,
                        contributors=[
                            _entity_contributor(
                                entity,
                                entity_source_pointer,
                                "ADJACENCY_AXIS",
                                native_row_axis_ordinal=ordinal,
                                native_column_axis_ordinal=ordinal,
                            )
                        ],
                    ),
                    mapping_entry(
                        [entity.canonical_id],
                        [entity.canonical_id],
                        "adapted-runner-contract.json",
                        f"kdm-native-target:null;axis:{ordinal}",
                        "UNSUPPORTED",
                        spans=[entity.span],
                        canonical_kinds=["EXECUTABLE"],
                        roles=["KDM_NATIVE_TARGET_ABSENT"],
                        transformation_ids=["MAGNET-NODES-001"],
                        source_pointer=entity_source_pointer,
                        contributors=[
                            _entity_contributor(
                                entity,
                                entity_source_pointer,
                                "KDM_NATIVE_TARGET_ABSENT",
                                native_axis_ordinal=ordinal,
                                native_target=None,
                                null_reason="KDM_XMI_AND_SOURCE_TO_KDM_MAPPING_ABSENT_FROM_FROZEN_PARSER",
                            )
                        ],
                    ),
                ]
            )
            if not documents[ordinal]["document"]:
                node_mappings.append(
                    mapping_entry(
                        [entity.canonical_id],
                        documents[ordinal]["parser_fact_ids"],
                        "method-documents.jsonl",
                        f"empty-record:{ordinal}",
                        "PARTIAL",
                        spans=[entity.span],
                        canonical_kinds=["EXECUTABLE"],
                        roles=["EMPTY_EXECUTABLE_DOCUMENT"],
                        transformation_ids=["MAGNET-DOCUMENTS-001"],
                        source_pointer=entity_source_pointer,
                        semantic_keys=[entity.semantic_key],
                        parser_family="entities/lexical_facts/comment_facts",
                        source_files=[entity.path],
                        output_ordinal=ordinal,
                        output_identity=entity.canonical_id,
                        contributors=[
                            _entity_contributor(
                                entity,
                                entity_source_pointer,
                                "EMPTY_EXECUTABLE_DOCUMENT",
                                native_record_ordinal=ordinal,
                            )
                        ],
                    )
                )

        occurrences_by_pair: dict[tuple[str, str], list[Any]] = defaultdict(list)
        for occurrence in occurrences:
            if occurrence.source_id == occurrence.target_id:
                continue
            pair_ids = sorted(
                (occurrence.source_id, occurrence.target_id),
                key=lambda value: value.encode("utf-8"),
            )
            pair = (pair_ids[0], pair_ids[1])
            occurrences_by_pair[pair].append(occurrence)
        for pair_ordinal, pair in enumerate(
            sorted(
                occurrences_by_pair,
                key=lambda value: (value[0].encode("utf-8"), value[1].encode("utf-8")),
            )
        ):
            pair_occurrences = occurrences_by_pair[pair]
            first_axis, second_axis = axis_by_id[pair[0]], axis_by_id[pair[1]]
            fact_ids = sorted(
                {fact_id for occurrence in pair_occurrences for fact_id in occurrence.parser_fact_ids},
                key=lambda value: value.encode("utf-8"),
            )
            primary_pointer = next(
                (str(fact_catalog[fact_id]["source_pointer"]) for fact_id in fact_ids if fact_id in fact_catalog),
                str(entity_catalog[pair[0]]["source_pointer"]),
            )
            node_mappings.append(
                mapping_entry(
                    [pair[0], pair[1]],
                    fact_ids,
                    "adjacency.npz",
                    f"cells:{first_axis},{second_axis};{second_axis},{first_axis}",
                    "PARTIAL",
                    spans=[dict(row.span) for row in pair_occurrences if row.span is not None],
                    canonical_kinds=["EXECUTABLE", "EXECUTABLE"],
                    roles=["SYMMETRIC_NONZERO_ADJACENCY_PAIR"],
                    transformation_ids=["MAGNET-ADJACENCY-001"],
                    source_pointer=primary_pointer,
                    semantic_keys=[
                        entities[first_axis].semantic_key,
                        entities[second_axis].semantic_key,
                    ],
                    parser_family="relations/invocation_sites/invocation_details",
                    source_files=list(dict.fromkeys([entities[first_axis].path, entities[second_axis].path])),
                    output_ordinal=pair_ordinal,
                    output_identity=f"{pair[0]}\x1f{pair[1]}",
                    contributors=[
                        _entity_contributor(
                            entities[first_axis],
                            str(entity_catalog[pair[0]]["source_pointer"]),
                            "ADJACENCY_ENDPOINT",
                            native_axis_ordinal=first_axis,
                        ),
                        _entity_contributor(
                            entities[second_axis],
                            str(entity_catalog[pair[1]]["source_pointer"]),
                            "ADJACENCY_ENDPOINT",
                            native_axis_ordinal=second_axis,
                        ),
                    ],
                )
            )

        self_by_id: dict[str, list[Any]] = defaultdict(list)
        for occurrence in self_occurrences:
            self_by_id[occurrence.source_id].append(occurrence)
        for canonical_id in sorted(self_by_id, key=lambda value: value.encode("utf-8")):
            axis = axis_by_id[canonical_id]
            rows = self_by_id[canonical_id]
            fact_ids = sorted(
                {fact_id for row in rows for fact_id in row.parser_fact_ids},
                key=lambda value: value.encode("utf-8"),
            )
            node_mappings.append(
                mapping_entry(
                    [canonical_id],
                    fact_ids,
                    "adjacency.npz",
                    f"removed-diagonal-cell:{axis},{axis}",
                    "OMITTED",
                    spans=[dict(row.span) for row in rows if row.span is not None],
                    canonical_kinds=["EXECUTABLE"],
                    roles=["SELF_PAIR_REMOVED_FROM_ADJACENCY"],
                    transformation_ids=["MAGNET-ADJACENCY-001"],
                    source_pointer=next(
                        (
                            str(fact_catalog[fact_id]["source_pointer"])
                            for fact_id in fact_ids
                            if fact_id in fact_catalog
                        ),
                        str(entity_catalog[canonical_id]["source_pointer"]),
                    ),
                    semantic_keys=[entities[axis].semantic_key],
                    parser_family="relations/invocation_sites/invocation_details",
                    source_files=[entities[axis].path],
                    output_ordinal=axis,
                    output_identity=canonical_id,
                    contributors=[
                        _entity_contributor(
                            entities[axis],
                            str(entity_catalog[canonical_id]["source_pointer"]),
                            "SELF_PAIR_REMOVAL",
                            native_axis_ordinal=axis,
                            accepted_self_occurrence_count=len(rows),
                        )
                    ],
                )
            )
        for collision in dotted_alias_collisions:
            collision_ids = [str(value) for value in collision["canonical_ids"]]
            collision_entities = [entities[axis_by_id[canonical_id]] for canonical_id in collision_ids]
            node_mappings.append(
                mapping_entry(
                    collision_ids,
                    collision_ids,
                    "nodes.csv",
                    f"dotted-alias-collision:{collision['dotted_alias']}",
                    "COLLISION",
                    spans=[entity.span for entity in collision_entities],
                    canonical_kinds=["EXECUTABLE"] * len(collision_ids),
                    roles=["DOTTED_ALIAS_COLLISION_GROUP"],
                    transformation_ids=["MAGNET-NODES-001"],
                    source_pointer=str(entity_catalog[collision_ids[0]]["source_pointer"]),
                    contributors=[
                        _entity_contributor(
                            entity,
                            str(entity_catalog[entity.canonical_id]["source_pointer"]),
                            "DOTTED_ALIAS_COLLISION_MEMBER",
                            native_axis_ordinal=axis_by_id[entity.canonical_id],
                            dotted_alias=collision["dotted_alias"],
                        )
                        for entity in collision_entities
                    ],
                )
            )
        for entity in excluded_initializers:
            entity_source_pointer = str(entity_catalog[entity.canonical_id]["source_pointer"])
            node_mappings.append(
                mapping_entry(
                    [entity.canonical_id],
                    [entity.canonical_id],
                    "nodes.csv",
                    "OMITTED_IMPLICIT_METHOD_INITIALIZER",
                    "OMITTED",
                    spans=[entity.span],
                    canonical_kinds=["EXECUTABLE"],
                    roles=["IMPLICIT_METHOD_INITIALIZER_EXCLUSION"],
                    transformation_ids=["MAGNET-NODES-001"],
                    source_pointer=entity_source_pointer,
                    contributors=[
                        _entity_contributor(
                            entity,
                            entity_source_pointer,
                            "IMPLICIT_METHOD_INITIALIZER_EXCLUSION",
                            native_row_ordinal=None,
                            native_axis_ordinal=None,
                        )
                    ],
                )
            )
        all_executables = {entity.canonical_id: entity for entity in parser_executables}
        for omitted_ordinal, raw_call in enumerate(
            sorted(excluded_endpoint_calls, key=lambda row: str(row.get("id", "")).encode("utf-8"))
        ):
            canonical_ids = list(
                dict.fromkeys(
                    value
                    for value in (raw_call.get("source_id"), raw_call.get("target_id"))
                    if isinstance(value, str) and value in all_executables
                )
            )
            if not canonical_ids:
                continue
            parser_fact_ids = sorted(
                {
                    value
                    for value in [
                        raw_call.get("id"),
                        raw_call.get("relation_id"),
                        raw_call.get("site_id"),
                        *(
                            raw_call.get("parser_fact_ids", [])
                            if isinstance(raw_call.get("parser_fact_ids"), list)
                            else []
                        ),
                    ]
                    if isinstance(value, str) and value
                },
                key=lambda value: value.encode("utf-8"),
            )
            primary_pointer = next(
                (
                    str(relation_catalog[fact_id]["source_pointer"])
                    for fact_id in parser_fact_ids
                    if fact_id in relation_catalog
                ),
                next(
                    (
                        str(fact_catalog[fact_id]["source_pointer"])
                        for fact_id in parser_fact_ids
                        if fact_id in fact_catalog
                    ),
                    f"/relations/{omitted_ordinal}",
                ),
            )
            node_mappings.append(
                mapping_entry(
                    canonical_ids,
                    parser_fact_ids,
                    "occurrences.csv",
                    f"omitted-endpoint-outside-node-universe:{omitted_ordinal}",
                    "OMITTED",
                    spans=[dict(raw_call["span"])] if isinstance(raw_call.get("span"), Mapping) else [],
                    canonical_kinds=["EXECUTABLE"] * len(canonical_ids),
                    roles=["TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE"],
                    transformation_ids=["MAGNET-OCCURRENCES-001", "MAGNET-ADJACENCY-001"],
                    source_pointer=primary_pointer,
                    contributors=[
                        _entity_contributor(
                            all_executables[canonical_id],
                            str(entity_catalog[canonical_id]["source_pointer"]),
                            "REJECTED_OCCURRENCE_ENDPOINT",
                            native_axis_ordinal=axis_by_id.get(canonical_id),
                            native_occurrence_ordinal=None,
                        )
                        for canonical_id in canonical_ids
                    ],
                )
            )
        for omitted_ordinal, raw_call in enumerate(
            sorted(excluded_kind_calls, key=lambda row: str(row.get("id", "")).encode("utf-8"))
        ):
            canonical_ids = list(
                dict.fromkeys(
                    value
                    for value in (raw_call.get("source_id"), raw_call.get("target_id"))
                    if isinstance(value, str) and value in all_executables
                )
            )
            if not canonical_ids:
                continue
            parser_fact_ids = sorted(
                {
                    value
                    for value in [
                        raw_call.get("id"),
                        raw_call.get("relation_id"),
                        raw_call.get("site_id"),
                        *(
                            raw_call.get("parser_fact_ids", [])
                            if isinstance(raw_call.get("parser_fact_ids"), list)
                            else []
                        ),
                    ]
                    if isinstance(value, str) and value
                },
                key=lambda value: value.encode("utf-8"),
            )
            primary_pointer = next(
                (
                    str(relation_catalog[fact_id]["source_pointer"])
                    for fact_id in parser_fact_ids
                    if fact_id in relation_catalog
                ),
                next(
                    (
                        str(fact_catalog[fact_id]["source_pointer"])
                        for fact_id in parser_fact_ids
                        if fact_id in fact_catalog
                    ),
                    f"/relations/{omitted_ordinal}",
                ),
            )
            node_mappings.append(
                mapping_entry(
                    canonical_ids,
                    parser_fact_ids,
                    "occurrences.csv",
                    f"omitted-nonselected-invocation-kind:{omitted_ordinal}",
                    "OMITTED",
                    spans=[dict(raw_call["span"])] if isinstance(raw_call.get("span"), Mapping) else [],
                    canonical_kinds=["EXECUTABLE"] * len(canonical_ids),
                    roles=["NONSELECTED_INVOCATION_KIND"],
                    transformation_ids=["MAGNET-OCCURRENCES-001", "MAGNET-ADJACENCY-001"],
                    source_pointer=primary_pointer,
                    contributors=[
                        _entity_contributor(
                            all_executables[canonical_id],
                            str(entity_catalog[canonical_id]["source_pointer"]),
                            "NONSELECTED_KIND_ENDPOINT",
                            native_axis_ordinal=axis_by_id.get(canonical_id),
                            native_occurrence_ordinal=None,
                        )
                        for canonical_id in canonical_ids
                    ],
                )
            )
        losses = [
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-CARRIER-KIND-EXCLUSION",
                "invocation_sites/relations/invocation_details",
                "occurrences.csv/adjacency.npz",
                "NONSELECTED_INVOCATION_KIND",
                "S3_HIGH" if excluded_kind_calls else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[str(row["id"]) for row in excluded_kind_calls],
                affected=len(excluded_kind_calls),
                denominator=len(raw_calls),
                preserved="Exact reference carriers remain available with explicit kind-exclusion mappings.",
                missing="Method and constructor references do not represent selected invocation occurrences.",
                method_consequence="Only the declared method/constructor invocation kinds enter the graph.",
                study_consequence="Kind exclusions are separate from nonlocal resolution and endpoint exclusions.",
                mapping_status="OMITTED" if excluded_kind_calls else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            carrier_resolution_loss(
                self.spec,
                index.contract.subject_id,
                carrier_facts(index, family="invocation"),
                requirement="MAGNET-ENDPOINT-REJECTION-WEAK",
                source_family="invocation_sites/relations/invocation_details",
                native_target="occurrences.csv/adjacency.npz",
            ),
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-ENDPOINT-REJECTION-UNIVERSE",
                "RESOLVED_LOCAL invocation relations",
                "occurrences.csv/adjacency.npz",
                "TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE",
                "S3_HIGH" if excluded_endpoint_calls else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[str(row["id"]) for row in excluded_endpoint_calls],
                affected=len(excluded_endpoint_calls),
                denominator=len(raw_calls),
                preserved="Every accepted occurrence has two endpoints in the exact admitted node universe.",
                missing="Occurrences touching excluded implicit METHOD pseudo-initializers are rejected.",
                method_consequence="No dangling or out-of-universe endpoint reaches adjacency construction.",
                study_consequence="Endpoint rejection is measured separately from resolution-state exclusion.",
                mapping_status="OMITTED" if excluded_endpoint_calls else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-INITIALIZER-EXCLUSION",
                "executables",
                "nodes.csv/method-documents.jsonl/adjacency.npz",
                "IMPLICIT_METHOD_INITIALIZER_EXCLUDED",
                "S3_HIGH" if excluded_initializers else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[row.canonical_id for row in excluded_initializers],
                affected=len(excluded_initializers),
                denominator=len(parser_executables),
                preserved="Every explicit method and every explicit or implicit constructor remains admitted.",
                missing="Language-implicit METHOD pseudo-initializers are intentionally outside the MAGNET node universe.",
                method_consequence="Excluded pseudo-initializers cannot become nodes, documents, occurrence endpoints, or adjacency axes.",
                study_consequence="Coverage reports the exact executable-universe contraction.",
                mapping_status="OMITTED" if excluded_initializers else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-DIRECTION-MULTIPLICITY-COLLAPSE",
                "occurrences.csv",
                "adjacency.npz",
                "DIRECTION_AND_MULTIPLICITY_COLLAPSE",
                "S3_HIGH" if occurrences else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=sorted(
                    {fact_id for occurrence in occurrences for fact_id in occurrence.parser_fact_ids},
                    key=lambda value: value.encode("utf-8"),
                ),
                affected=len(occurrences),
                denominator=len(occurrences),
                preserved=(
                    "Every directed occurrence, Parser fact, occurrence ordinal, endpoint axis ordinal, and repeated "
                    "occurrence remains in occurrences.csv."
                ),
                missing="Directed multiplicity in the binary symmetric adjacency projection.",
                method_consequence=(
                    "The adjacency is an explicit undirected binary projection, not an occurrence-count graph; "
                    f"{len(occurrences)} occurrences form {len(directed_pair_counts)} unique directed pairs, with "
                    f"{repeated_occurrence_count} repeated occurrences and "
                    f"{len(undirected_nonself_pairs)} unique undirected non-self pairs."
                ),
                study_consequence="MAGNET projection loss is S3_HIGH as required by the controlling closure.",
                mapping_status="PARTIAL" if occurrences else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-IMPLICIT-CHAIN-ABSENCE",
                "invocation relations",
                "occurrences.csv",
                "IMPLICIT_CONSTRUCTOR_CHAIN_EVIDENCE_ABSENT",
                "S3_HIGH",
                "STRUCTURALLY_IMPLIED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=None,
                denominator=None,
                null_reason="The Parser carrier has no separately authoritative complete implicit-constructor-chain universe.",
                preserved="Explicit resolved invocation occurrences and implicit constructor nodes are retained.",
                missing="Completeness of implicit constructor-chain edges.",
                method_consequence="The graph must not infer missing implicit edges.",
                study_consequence="Static graph completeness remains bounded by explicit Parser carriers.",
                mapping_status="UNVERIFIED",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-SELF-OCCURRENCE-POLICY",
                "occurrences.csv",
                "adjacency.npz diagonal",
                "SELF_OCCURRENCE_COLLAPSE",
                "S3_HIGH" if self_occurrences else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=sorted(
                    {fact_id for occurrence in self_occurrences for fact_id in occurrence.parser_fact_ids},
                    key=lambda value: value.encode("utf-8"),
                ),
                affected=len(self_occurrences),
                denominator=len(occurrences),
                preserved="Every directed self occurrence and its complete Parser provenance remains in occurrences.csv.",
                missing="Self pairs are deliberately removed from the adapted adjacency diagonal.",
                method_consequence=(
                    f"The adjacency diagonal is exactly zero; {len(self_occurrences)} self occurrence(s) remain "
                    "available only in the lossless occurrence ledger."
                ),
                study_consequence="Zero-diagonal graph topology and self-call evidence remain explicitly separable.",
                mapping_status="PARTIAL" if self_occurrences else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
        ]
        losses.append(
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "MAGNET-DOCUMENT-NATIVE-EMBEDDING-PARITY",
                "executables/invocation_sites/lexical_facts/comment_facts",
                "adjacency.npz and method-documents.jsonl",
                "DOCUMENT_NATIVE_EMBEDDING_PARITY_UNVERIFIED",
                "S3_HIGH",
                "NATIVE_PARITY_UNVERIFIED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[str(row["canonical_id"]) for row in empty_documents],
                affected=len(empty_documents),
                denominator=len(documents),
                preserved="Canonical executable nodes, explicit directed occurrences, source spans, documents, and isolates.",
                missing="KDM/XMI semantics and the native/model-derived feature matrix; empty documents are measured explicitly.",
                method_consequence=(
                    "The native MAGNET graph_data loader cannot consume adjacency.npz alone; an adapted runner is "
                    f"required, and {len(empty_documents)} of {len(documents)} adapted documents are empty."
                ),
                study_consequence="Results belong only to the named Parser-FRDG static ablation and cannot be claimed as KDM-equivalent MAGNET.",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            )
        )
        complete_mappings = [*node_mappings, *occurrence_mappings]
        all_records = {entity.canonical_id: entity for entity in parser_executables}
        for row in complete_mappings:
            selected = [all_records[canonical_id] for canonical_id in row["canonical_ids"]]
            row.setdefault("semantic_keys", [entity.semantic_key for entity in selected])
            row.setdefault("source_files", list(dict.fromkeys(entity.path for entity in selected)))
            pointer = str(row.get("source_pointer") or "")
            row.setdefault("parser_family", pointer.split("/")[1] if pointer.startswith("/") else None)
            row.setdefault("native_pointer", None)
            row.setdefault("output_identity", "\x1f".join(row["canonical_ids"]))
            native_pointer = row.get("native_pointer")
            if isinstance(native_pointer, str) and native_pointer.rsplit("/", 1)[-1].isdigit():
                row.setdefault("output_ordinal", int(native_pointer.rsplit("/", 1)[-1]))
            row.setdefault("output_ordinal", None)
            for contributor_ordinal, contributor in enumerate(row.get("contributors", [])):
                contributor["contributor_ordinal"] = contributor_ordinal
        return AdapterResult(
            terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            entity_kind="EXECUTABLE",
            entities=entities,
            native_artifacts=[
                "nodes.csv",
                "occurrences.csv",
                "method-documents.jsonl",
                "adjacency.npz",
                "adapted-runner-contract.json",
            ],
            mapping_entries=complete_mappings,
            loss_entries=losses,
            operations=[
                operation(
                    "MAGNET-NODES-001",
                    "EXECUTABLE_NODE_PROJECTION",
                    ["entities", "executables", "declarations"],
                    "canonical executable identity/order with explicit metadata and no KDM projection",
                    "nodes.csv",
                ),
                operation(
                    "MAGNET-OCCURRENCES-001",
                    "LOCAL_INVOCATION_LEDGER",
                    ["invocation_sites", "relations", "invocation_details"],
                    "explicit RESOLVED_LOCAL method/constructor occurrences between admitted executable nodes",
                    "occurrences.csv",
                ),
                operation(
                    "MAGNET-ADJACENCY-001",
                    "BINARY_SYMMETRIC_COLLAPSE",
                    ["occurrences.csv"],
                    "directed multiplicity collapses to binary symmetric zero-diagonal adjacency; self occurrences remain only in occurrences.csv",
                    "adjacency.npz",
                ),
                operation(
                    "MAGNET-DOCUMENTS-001",
                    "EVIDENCE_DOCUMENT_ASSEMBLY",
                    ["executables", "lexical_facts", "comment_facts"],
                    "LF-join explicit Parser source slices/facts in governed order; no semantic reparse",
                    "method-documents.jsonl",
                ),
            ],
            coverage_overrides={
                "isolated_entities": isolated_count(adjacency),
            },
            limitations=[
                "This is the explicit MAGNET_PARSER_FRDG_STATIC_ABLATION_V1 condition, never KDM/native equivalence.",
                "Features, graph_data.npz assembly, DMoN, training, selection, and metrics are runner responsibilities.",
            ],
            isolated_ids=isolated_entity_ids(adjacency, entities),
            entity_ordering_rule=("canonical_id:utf8-bytewise",),
            preserve_entity_order=True,
        )
