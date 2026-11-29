from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, Terminal
from ..core.relations import METHOD_CALL_CARRIER_KINDS, RLDEC_STRUCTURAL_KINDS, combined_interaction_counts
from ..core.serialization import write_json, write_parquet
from ..core.text import rldec_similarity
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


class RLDecAdapter(BaseAdapter):
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        entities = matrix_types(index)
        ids = [row.canonical_id for row in entities]
        aliases = native_aliases(entities)
        tfidf, lexical_facts = class_tfidf(index, entities)
        calls = select_invocation_carriers(index.local_call_occurrences(), METHOD_CALL_CARRIER_KINDS)
        structural = list(index.structural_relations(local_only=False, kinds=set(RLDEC_STRUCTURAL_KINDS)))
        ownership = owner_map(index, [*calls, *structural])
        interactions = combined_interaction_counts(
            ids,
            calls,
            structural,
            owner_by_entity=ownership,
            invocation_kinds=None,
            structural_kinds=RLDEC_STRUCTURAL_KINDS,
        )
        semantic_similarity = rldec_similarity(tfidf)

        write_parquet(staging / "class_tfidf.parquet", tfidf.matrix, aliases, list(tfidf.vocabulary))
        write_parquet(staging / "class_interactions.parquet", interactions, aliases, aliases)
        write_parquet(staging / "class_word_count.parquet", semantic_similarity, aliases, aliases)
        write_json(staging / "vocabulary-manifest.json", vocabulary_manifest(tfidf, len(lexical_facts)))

        artifacts = [
            "class_tfidf.parquet",
            "class_interactions.parquet",
            "class_word_count.parquet",
            "vocabulary-manifest.json",
        ]
        invocation_carriers = carrier_facts(
            index,
            family="invocation",
            allowed_kinds=METHOD_CALL_CARRIER_KINDS,
        )
        structural_carriers = carrier_facts(index, family="structural", allowed_kinds=RLDEC_STRUCTURAL_KINDS)
        losses = [
            carrier_resolution_loss(
                self.spec,
                index.contract.subject_id,
                invocation_carriers,
                requirement="RL-C16-INVOCATION-CARRIER",
                source_family="invocation_sites/relations/invocation_details",
                native_target="class_interactions.parquet",
            ),
            carrier_resolution_loss(
                self.spec,
                index.contract.subject_id,
                structural_carriers,
                requirement="RL-C16-STRUCTURAL-CARRIER",
                source_family="structural_relations",
                native_target="class_interactions.parquet",
            ),
        ]
        losses.extend(
            preserved_requirement_rows(
                self.spec,
                index.contract.subject_id,
                ("RL-C02", "RL-C03", "RL-C05", "RL-P06", "RL-C18", "RL-C20", "RL-C22", "RL-P24"),
                source_family="entities/lexical_facts/relations",
                native_target="RLDec adapted matrices",
                entities=entities,
                tfidf=tfidf,
                calls=calls,
                carriers=invocation_carriers,
                isolate_ids=isolated_entity_ids(interactions, entities),
                lexical_facts=lexical_facts,
                index=index,
            )
        )
        high_df = sum(value > len(entities) // 2 for value in tfidf.document_frequencies)
        losses.append(
            loss_entry(
                self.spec,
                index.contract.subject_id,
                "RL-C23",
                "class_tfidf.parquet",
                "class_word_count.parquet",
                "HIGH_DOCUMENT_FREQUENCY_FEATURE_FILTER",
                "S2_MEDIUM" if high_df else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=high_df,
                denominator=len(tfidf.vocabulary),
                preserved="The pre-filter TF-IDF matrix and vocabulary remain separate governed artifacts.",
                missing="Features above floor(N/2) document frequency do not contribute to semantic similarity.",
                method_consequence="Similarity follows the controlled RLDec column filter without renormalization.",
                study_consequence="Filtered vocabulary loss is measured independently of call/structural resolution.",
                mapping_status="PARTIAL" if high_df else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            )
        )
        mappings = matrix_entity_mappings(entities, artifacts[:3])
        mappings.extend(relation_contribution_mappings(entities, calls, artifacts[1], endpoint_level="type"))
        mappings.extend(relation_contribution_mappings(entities, structural, artifacts[1], endpoint_level="type"))
        write_json(staging / "lexical-provenance.json", lexical_manifest(index, entities, tfidf, lexical_facts))
        artifacts.append("lexical-provenance.json")
        return AdapterResult(
            terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            entity_kind="TYPE",
            entities=entities,
            native_artifacts=artifacts,
            mapping_entries=mappings,
            loss_entries=losses,
            operations=[
                operation(
                    "RLDEC-TFIDF-001",
                    "LEXICAL_MATRIX",
                    ["entities", "lexical_facts"],
                    "raw TF, smoothed IDF, row L2 normalization, bytewise vocabulary",
                    "class_tfidf.parquet",
                ),
                operation(
                    "RLDEC-INTERACTIONS-001",
                    "LOCAL_RELATION_AGGREGATION",
                    ["invocation_sites", "relations", "structural_relations"],
                    "directed multiplicity for METHOD_CALL plus the seven frozen structural kinds; RESOLVED_LOCAL only",
                    "class_interactions.parquet",
                ),
                operation(
                    "RLDEC-SIMILARITY-001",
                    "SEMANTIC_SIMILARITY",
                    ["class_tfidf.parquet"],
                    "remove df > floor(N/2) columns after normalization, do not renormalize, then T*T^T",
                    "class_word_count.parquet",
                ),
            ],
            coverage_overrides={
                "isolated_entities": isolated_count(interactions),
            },
            limitations=[
                "This is the current CombSequential adapted input boundary; Ray/RLlib/DQN execution is runner-only.",
                "Static local evidence is not claimed to be a complete runtime interaction graph.",
            ],
            isolated_ids=isolated_entity_ids(interactions, entities),
        )
