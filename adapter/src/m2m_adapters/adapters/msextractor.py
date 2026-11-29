from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, Terminal
from ..core.relations import METHOD_CALL_CARRIER_KINDS, invocation_count_matrix
from ..core.serialization import write_json, write_parquet
from .base import BaseAdapter, SubjectIndexLike, loss_entry, operation
from .matrix_common import (
    carrier_facts,
    carrier_resolution_loss,
    class_tfidf,
    isolated_count,
    isolated_entity_ids,
    lexical_manifest,
    matrix_entity_mappings,
    matrix_types,
    native_aliases,
    owner_map,
    preserved_requirement_rows,
    relation_contribution_mappings,
    select_invocation_carriers,
    vocabulary_manifest,
)


class MSExtractorAdapter(BaseAdapter):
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
        write_parquet(staging / "class_calls.parquet", call_matrix, aliases, aliases)
        write_parquet(staging / "class_tfidf.parquet", tfidf.matrix, aliases, list(tfidf.vocabulary))
        write_json(staging / "vocabulary-manifest.json", vocabulary_manifest(tfidf, len(lexical_facts)))
        artifacts = ["class_calls.parquet", "class_tfidf.parquet", "vocabulary-manifest.json"]
        carriers = carrier_facts(index, family="invocation", allowed_kinds=METHOD_CALL_CARRIER_KINDS)
        mappings = matrix_entity_mappings(entities, artifacts[:2])
        mappings.extend(relation_contribution_mappings(entities, calls, artifacts[0], endpoint_level="type"))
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
                    carriers,
                    requirement="MSE-C13",
                    source_family="invocation_sites/relations/invocation_details",
                    native_target="class_calls.parquet",
                ),
                *preserved_requirement_rows(
                    self.spec,
                    index.contract.subject_id,
                    ("MSE-C02", "MSE-C03", "MSE-C05", "MSE-P07", "MSE-C16", "MSE-C18", "MSE-C19"),
                    source_family="entities/invocations/lexical_facts",
                    native_target="MSExtractor adapted matrices",
                    entities=entities,
                    tfidf=tfidf,
                    calls=calls,
                    carriers=carriers,
                    isolate_ids=isolated_entity_ids(call_matrix, entities),
                    lexical_facts=lexical_facts,
                    index=index,
                ),
                loss_entry(
                    self.spec,
                    index.contract.subject_id,
                    "MSE-CURRENT-PUBLIC-INTERFACE",
                    "pinned current repository versus paper specification",
                    "future adapted runner",
                    "CURRENT_VERSUS_PAPER_PUBLIC_INTERFACE_BEHAVIOR",
                    "S3_HIGH",
                    "STRUCTURALLY_IMPLIED",
                    Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                    affected=None,
                    denominator=None,
                    null_reason="Current all-ones public/interface behavior has no Parser-entity denominator.",
                    preserved="The current-repository adapted input boundary is named explicitly.",
                    missing="Equivalence to the paper-era public/interface behavior.",
                    method_consequence="The runner must use the registered current treatment only.",
                    study_consequence="Do not conflate current-repository and paper-era conditions.",
                    mapping_status="UNVERIFIED",
                    loss_scope="PARSER_TO_TREATMENT_PROJECTION",
                ),
            ],
            operations=[
                operation(
                    "MSEX-CALLS-001",
                    "LOCAL_CALL_MATRIX",
                    ["invocation_sites", "relations", "executables", "entities"],
                    "directed explicit RESOLVED_LOCAL METHOD_CALL carrier multiplicity projected to owning types",
                    "class_calls.parquet",
                ),
                operation(
                    "MSEX-TFIDF-001",
                    "LEXICAL_MATRIX",
                    ["entities", "lexical_facts"],
                    "raw TF, smoothed IDF, row L2 normalization, authoritative class order",
                    "class_tfidf.parquet",
                ),
            ],
            coverage_overrides={
                "isolated_entities": isolated_count(call_matrix),
            },
            limitations=["Evolutionary search and Pareto/output selection are runner-only."],
            isolated_ids=isolated_entity_ids(call_matrix, entities),
        )
