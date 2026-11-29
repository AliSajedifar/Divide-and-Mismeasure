from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, MappingError, ParserPackageError, Terminal
from ..core.serialization import write_json
from .base import BaseAdapter, SubjectIndexLike, loss_entry, mapping_entry, operation
from .matrix_common import ordered_types


class MonoEmbedAdapter(BaseAdapter):
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        subject_id = index.contract.subject_id
        parser_types = ordered_types(index)
        entity_ordinals: dict[str, int] = {}
        for ordinal, raw in enumerate(index.iter_family("entities")):
            entity_id = raw.get("id") if isinstance(raw, dict) else None
            if isinstance(entity_id, str) and entity_id:
                if entity_id in entity_ordinals:
                    raise ParserPackageError(
                        f"duplicate canonical entity identity while indexing pointers: {entity_id}"
                    )
                entity_ordinals[entity_id] = ordinal
        if entity_ordinals:
            missing_ids = [entity.canonical_id for entity in parser_types if entity.canonical_id not in entity_ordinals]
            if missing_ids:
                raise ParserPackageError(f"canonical type identity is absent from the entities array: {missing_ids[0]}")
        else:
            # Minimal protocol fixtures do not carry the raw canonical array.
            entity_ordinals = {entity.canonical_id: ordinal for ordinal, entity in enumerate(parser_types)}
        admitted = []
        omitted = []
        records: list[dict[str, str]] = []
        seen: set[str] = set()
        mappings = []
        for entity in parser_types:
            entity_ordinal = entity_ordinals[entity.canonical_id]
            entity_source_pointer = f"/entities/{entity_ordinal}"
            if not entity.qualified_name or not entity.qualified_name.strip():
                omitted.append(entity)
                continue
            if not entity.exact_source_slice or not entity.exact_source_slice.strip():
                message = f"named canonical type {entity.canonical_id} has no exact nonempty declaration slice"
                error = ParserPackageError(
                    message,
                    diagnostics=[
                        {
                            "code": "MONOEMBED_TYPE_DOCUMENT_ABSENT",
                            "reason_code": "CANONICAL_TYPE_SLICE_ABSENT",
                            "source_id": entity.canonical_id,
                            "target_id": None,
                            "source_file": entity.path,
                            "source_document": index.contract.canonical_path.relative_to(
                                index.contract.root
                            ).as_posix(),
                            "parser_family": "entities",
                            "fact_id": entity.canonical_id,
                            "fact_kind": "TYPE",
                            "source_pointer": f"{entity_source_pointer}/exact_source_slice",
                            "resolution_status": None,
                            "endpoint_id": entity.canonical_id,
                            "expected_kind": "TYPE",
                            "observed_kind": "TYPE",
                            "source_span": entity.span,
                            "message": message,
                        }
                    ],
                )
                error.code = "MONOEMBED_TYPE_DOCUMENT_ABSENT"
                raise error
            composite = f"NO_NAME_FOUND_0\x1f{entity.qualified_name}"
            if composite in seen:
                raise MappingError(f"duplicate MonoEmbed composite identity: {entity.qualified_name}")
            seen.add(composite)
            admitted.append(entity)
            records.append(
                {
                    "serviceName": "NO_NAME_FOUND_0",
                    "fullName": entity.qualified_name,
                    "content": entity.exact_source_slice,
                }
            )
            mappings.append(
                mapping_entry(
                    [entity.canonical_id],
                    [entity.canonical_id],
                    f"analysis/{subject_id}/typeData.json",
                    f"record:{len(records) - 1}",
                    spans=[entity.span],
                    canonical_kinds=["TYPE"],
                    native_pointer=f"/{len(records) - 1}",
                    roles=["TYPE_DOCUMENT"],
                    transformation_ids=["MONOEMBED-TYPE-001"],
                    composite_identity=composite,
                    source_pointer=f"{entity_source_pointer}/exact_source_slice",
                    content_sha256=hashlib.sha256(entity.exact_source_slice.encode("utf-8")).hexdigest(),
                    source_slice_sha256=hashlib.sha256(entity.exact_source_slice.encode("utf-8")).hexdigest(),
                    content_utf8_byte_count=len(entity.exact_source_slice.encode("utf-8")),
                    semantic_keys=[entity.semantic_key],
                    parser_family="entities",
                    source_files=[entity.path],
                    output_ordinal=len(records) - 1,
                    output_identity=composite,
                    contributors=[
                        {
                            "canonical_id": entity.canonical_id,
                            "entity_kind": entity.entity_kind or "TYPE",
                            "nesting_kind": entity.nesting_kind,
                            "path": entity.path,
                            "role": "EXACT_TYPE_DECLARATION_SLICE",
                            "semantic_key": entity.semantic_key,
                            "span": entity.span,
                            "qualified_name": entity.qualified_name,
                            "contributor_ordinal": 0,
                            "source_pointer": f"{entity_source_pointer}/exact_source_slice",
                            "native_record_ordinal": len(records) - 1,
                        }
                    ],
                )
            )
        for entity in omitted:
            entity_source_pointer = f"/entities/{entity_ordinals[entity.canonical_id]}"
            mappings.append(
                mapping_entry(
                    [entity.canonical_id],
                    [entity.canonical_id],
                    f"analysis/{subject_id}/typeData.json",
                    "OMITTED_NULL_QUALIFIED_NAME",
                    "OMITTED",
                    spans=[entity.span],
                    canonical_kinds=["TYPE"],
                    roles=["QUALIFIED_NAME_ABSENT"],
                    transformation_ids=["MONOEMBED-TYPE-001"],
                    source_pointer=entity_source_pointer,
                    semantic_keys=[entity.semantic_key],
                    parser_family="entities",
                    source_files=[entity.path],
                    candidate_denominator=len(parser_types),
                    omission_reason="Canonical qualified_name is null, empty, or whitespace-only.",
                    omission_severity="S3_HIGH",
                    contributors=[
                        {
                            "canonical_id": entity.canonical_id,
                            "entity_kind": entity.entity_kind or "TYPE",
                            "nesting_kind": entity.nesting_kind,
                            "path": entity.path,
                            "role": "OMITTED_ANONYMOUS_OR_UNNAMED_TYPE",
                            "semantic_key": entity.semantic_key,
                            "span": entity.span,
                            "qualified_name": entity.qualified_name,
                            "contributor_ordinal": 0,
                            "source_pointer": entity_source_pointer,
                            "native_record_ordinal": None,
                        }
                    ],
                )
            )
        for mapping in mappings:
            mapping.setdefault("native_pointer", None)
            mapping.setdefault("output_ordinal", None)
            mapping.setdefault("output_identity", mapping["canonical_ids"][0])
        relative = Path("analysis") / subject_id / "typeData.json"
        write_json(staging / relative, records)
        losses = [
            loss_entry(
                self.spec,
                subject_id,
                "ME-R01",
                "entities/java_types",
                str(relative),
                "ANONYMOUS_OR_QUALIFIED_NAME_NULL_TYPE_EXCLUDED",
                "S3_HIGH" if omitted else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[row.canonical_id for row in omitted],
                affected=len(omitted),
                denominator=len(admitted) + len(omitted),
                preserved="Every omitted canonical ID, kind, nesting state, path, and span remains mapped.",
                missing="A non-null canonical qualified name required by the native composite identity.",
                method_consequence="Unnamed or anonymous declarations cannot form a native record.",
                study_consequence="The exclusion is S3_HIGH and remains in the Parser-type coverage denominator.",
                mapping_status="OMITTED" if omitted else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "ME-R02",
                "entities",
                str(relative),
                "COMPOSITE_IDENTITY_COLLISION",
                "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=0,
                denominator=len(admitted),
                preserved="The serviceName/fullName composite is unique for every emitted row.",
                missing="No identity information is lost after the explicit qualified-name gate.",
                method_consequence="Each row has a bijective native composite identity.",
                study_consequence="Rows can be joined back to one canonical type.",
                mapping_status="FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "ME-R03",
                "entities.exact_source_slice",
                str(relative),
                "TYPE_DOCUMENT_SLICE_LOSS",
                "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=0,
                denominator=len(admitted),
                preserved="Exact nonempty Parser declaration bytes, byte count, and SHA-256 are mapped per row.",
                missing="No admitted type document content is omitted.",
                method_consequence="A named type with absent content fails instead of being silently omitted.",
                study_consequence="Successful rows contain exact Parser declaration slices.",
                mapping_status="FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "ME-R08",
                "entities",
                str(relative),
                "TYPE_DOCUMENT_ORDER_LOSS",
                "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=0,
                denominator=len(admitted),
                preserved="The controlled canonical type order is reused for native rows and mapping pointers.",
                missing="No row-order identity is discarded.",
                method_consequence="Native row ordinals are deterministic.",
                study_consequence="Repeated adaptation yields the same row-to-type assignment.",
                mapping_status="FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "ME-R10",
                "Adapter treatment convention",
                str(relative),
                "SENTINEL_SERVICE_NAME_CONVENTION",
                "S2_MEDIUM",
                "STRUCTURALLY_IMPLIED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=len(admitted),
                denominator=len(admitted),
                preserved="The constant NO_NAME_FOUND_0 value is explicit and schema-enforced.",
                missing="Native or learned service membership is not available at Adapter time.",
                method_consequence="serviceName is a treatment sentinel, not a decomposition label.",
                study_consequence="Do not interpret the sentinel as recovered architecture.",
                mapping_status="PARTIAL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "ME-R11",
                "native tokenizer/embedding producer",
                "native MonoEmbed condition",
                "TOKENIZER_AND_EMBEDDING_PARITY_UNVERIFIED",
                "S3_HIGH",
                "NATIVE_PARITY_UNVERIFIED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=None,
                denominator=None,
                null_reason="The native tokenizer/model condition was not executed and has no comparable Adapter-row denominator.",
                preserved="Exact documents supplied to the future adapted runner.",
                missing="Tokenizer, model asset, and embedding parity with the pinned native producer.",
                method_consequence="The Adapter validates documents, not model embeddings.",
                study_consequence="Model-facing parity remains unverified.",
                mapping_status="UNVERIFIED",
                loss_scope="NATIVE_CONDITION_FIDELITY_GAP",
            ),
        ]
        return AdapterResult(
            terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            entity_kind="TYPE",
            entities=admitted,
            native_artifacts=[relative.as_posix()],
            mapping_entries=mappings,
            loss_entries=losses,
            operations=[
                operation(
                    "MONOEMBED-TYPE-001",
                    "DOCUMENT_PROJECTION",
                    ["entities", "source_files"],
                    "exact qualified name and exact nonempty type declaration slice",
                    relative.as_posix(),
                )
            ],
            coverage_overrides={
                "parser_candidate_entities": len(admitted) + len(omitted),
                "adapter_excluded_entities": len(omitted),
            },
            limitations=[
                "Sentinel service name identifies an explicit monolith adapted condition, not a native service label."
            ],
        )
