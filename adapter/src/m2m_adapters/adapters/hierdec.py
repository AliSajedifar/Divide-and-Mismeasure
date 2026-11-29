from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, Terminal
from ..core.relations import METHOD_CALL_CARRIER_KINDS, invocation_count_matrix
from ..core.serialization import write_json, write_npy
from .base import BaseAdapter, SubjectIndexLike, loss_entry, mapping_entry, operation
from .matrix_common import (
    carrier_facts,
    carrier_resolution_loss,
    class_tfidf,
    isolated_count,
    isolated_entity_ids,
    lexical_manifest,
    matrix_types,
    native_aliases,
    owner_map,
    preserved_requirement_rows,
    relation_contribution_mappings,
    select_invocation_carriers,
)


class HierDecAdapter(BaseAdapter):
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        entities = matrix_types(index)
        ids = [row.canonical_id for row in entities]
        aliases = native_aliases(entities)
        tfidf, lexical_facts = class_tfidf(index, entities)
        calls = select_invocation_carriers(index.local_call_occurrences(), METHOD_CALL_CARRIER_KINDS)
        call_matrix = invocation_count_matrix(
            ids,
            calls,
            endpoint_level="type",
            owner_by_entity=owner_map(index, calls),
            allowed_kinds=None,
        )
        write_npy(staging / "structural" / "class_calls.npy", call_matrix)
        write_json(staging / "structural" / "class_names.json", aliases)
        write_npy(staging / "semantic" / "class_tfidf.npy", tfidf.matrix)
        write_json(staging / "semantic" / "class_names.json", aliases)
        write_json(
            staging / "hierdec-input.json",
            {
                "approach": "hierDec",
                "granularity": "class",
                "structural": {
                    "features_path": "structural/class_calls.npy",
                    "atoms_path": "structural/class_names.json",
                    "similarity": "call",
                },
                "semantic": {
                    "features_path": "semantic/class_tfidf.npy",
                    "atoms_path": "semantic/class_names.json",
                    "aggregation": "mean",
                },
                "clustering": {"atoms": aliases},
            },
        )
        artifacts = [
            "structural/class_calls.npy",
            "structural/class_names.json",
            "semantic/class_tfidf.npy",
            "semantic/class_names.json",
            "hierdec-input.json",
        ]
        mappings: list[dict[str, Any]] = []
        for artifact in artifacts[:4]:
            for ordinal, entity in enumerate(entities):
                mappings.append(
                    mapping_entry(
                        [entity.canonical_id],
                        [entity.canonical_id],
                        artifact,
                        f"row-or-atom:{ordinal};alias:{entity.native_alias}",
                        spans=[entity.span],
                        canonical_kinds=["TYPE"],
                        native_pointer=f"/entity-axis/{ordinal}",
                        roles=["ENTITY_AXIS"],
                    )
                )
        mappings.extend(
            relation_contribution_mappings(
                entities,
                calls,
                "structural/class_calls.npy",
                endpoint_level="type",
            )
        )
        write_json(staging / "lexical-provenance.json", lexical_manifest(index, entities, tfidf, lexical_facts))
        artifacts.append("lexical-provenance.json")
        return AdapterResult(
            terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            entity_kind="TYPE",
            entities=entities,
            native_artifacts=artifacts,
            mapping_entries=mappings,
            loss_entries=[
                carrier_resolution_loss(
                    self.spec,
                    index.contract.subject_id,
                    carrier_facts(index, family="invocation", allowed_kinds=METHOD_CALL_CARRIER_KINDS),
                    requirement="HD-06",
                    source_family="invocation_sites/relations/invocation_details",
                    native_target="structural/class_calls.npy",
                ),
                *preserved_requirement_rows(
                    self.spec,
                    index.contract.subject_id,
                    ("HD-01", "HD-02", "HD-09", "HD-12"),
                    source_family="entities/invocations/lexical_facts",
                    native_target="HierDec static modalities",
                    entities=entities,
                    tfidf=tfidf,
                    calls=calls,
                    carriers=carrier_facts(index, family="invocation", allowed_kinds=METHOD_CALL_CARRIER_KINDS),
                    isolate_ids=isolated_entity_ids(call_matrix, entities),
                    lexical_facts=lexical_facts,
                    index=index,
                ),
                loss_entry(
                    self.spec,
                    index.contract.subject_id,
                    "HD-16",
                    "runtime traces",
                    "dynamic HierDec modality",
                    "DYNAMIC_MODALITY_ABSENT",
                    "S0_NONE",
                    "STRUCTURALLY_IMPLIED",
                    Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                    affected=None,
                    denominator=None,
                    null_reason="The frozen Parser profile contains no runtime-trace universe.",
                    preserved="The static structural and semantic modalities are explicit and aligned.",
                    missing="Dynamic invocation evidence required for a native full-modality condition.",
                    method_consequence="Only the registered static HierDec treatment can be executed.",
                    study_consequence="No full dynamic HierDec equivalence may be claimed.",
                    mapping_status="UNSUPPORTED",
                    loss_scope="PARSER_TO_TREATMENT_PROJECTION",
                ),
            ],
            operations=[
                operation(
                    "HIERDEC-CALLS-001",
                    "STATIC_LOCAL_CALL_MATRIX",
                    ["invocation_sites", "relations", "executables", "entities"],
                    "directed explicit RESOLVED_LOCAL METHOD_CALL carrier multiplicity; little-endian C-order float64",
                    "structural/class_calls.npy",
                ),
                operation(
                    "HIERDEC-TFIDF-001",
                    "STATIC_LEXICAL_MATRIX",
                    ["entities", "lexical_facts"],
                    "raw TF, smoothed IDF, row L2; little-endian C-order float64",
                    "semantic/class_tfidf.npy",
                ),
                operation(
                    "HIERDEC-ATOMS-001",
                    "IDENTITY_ALIGNMENT",
                    ["entities"],
                    "one byte-consistent authoritative alias list for both modalities and clustering.atoms",
                    "hierdec-input.json",
                ),
            ],
            coverage_overrides={
                "isolated_entities": isolated_count(call_matrix),
            },
            limitations=[
                "Dynamic evidence, DBSCAN, hierarchy extraction, and epsilon policy are outside this static Adapter."
            ],
            isolated_ids=isolated_entity_ids(call_matrix, entities),
        )
