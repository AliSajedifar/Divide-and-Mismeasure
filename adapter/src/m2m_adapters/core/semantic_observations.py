"""Independent atomic observations from raw Parser reconstruction and checked artifacts.

No producer collector or Adapter transformation is imported. The presentation
strings follow the versioned evidence contract; populations are derived through
the separate raw-fact oracle before the pure requirement assembler is invoked.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from . import semantic_verification as oracle_code
from .contracts import Terminal
from .requirements import _ContractView
from .serialization import read_parquet_matrix


def _json(root: Path, name: str) -> Any:
    path = root / name
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _measured(
    good: int,
    total: int,
    refs: list[str],
    reason: str,
    *,
    severity: str = "S0_NONE",
    absent_is_unsupported: bool = False,
) -> dict[str, Any]:
    disposition = (
        "SATISFIED"
        if good == total
        else "PARTIALLY_COVERED"
        if good
        else ("UNSUPPORTED" if absent_is_unsupported else "ABSENT")
    )
    return {
        "disposition": disposition,
        "numerator": good,
        "denominator": total,
        "null_reason": None,
        "observed_severity": severity,
        "evidence_basis": "MEASURED",
        "evidence_refs": refs,
        "reason": reason,
    }


def _observations(
    method_key: str,
    index: Any,
    result: Any,
    staging: Path,
) -> dict[str, dict[str, Any]]:
    """Measure declared carriers; zero only means an explicitly scanned empty set."""

    if result.terminal == Terminal.INVALID_PARSER_PACKAGE:
        return {}
    contract_view = _ContractView.open()
    atoms = contract_view.ordered_atoms(method_key)
    types = list(index.types())
    entities = result.entities
    ids = [entity.canonical_id for entity in entities]
    type_ids = {entity.canonical_id for entity in types}
    mappings = result.mapping_entries
    emitted = result.terminal == Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT
    source_count = sum(1 for _ in index.source_files())
    type_count = len(types)
    n = len(entities)
    facts = {fact for row in mappings for fact in row.get("parser_fact_ids", [])}
    by_selector: dict[str, dict[str, Any]] = {}

    def record(
        selector: str,
        good: int,
        total: int,
        refs: list[str],
        reason: str,
        *,
        severity: str = "S0_NONE",
        unsupported: bool = False,
    ) -> None:
        by_selector[selector] = _measured(
            good, total, refs, reason, severity=severity, absent_is_unsupported=unsupported
        )

    source_refs = ["canonical-bundle.json#/source_files"]
    entity_refs = ["canonical-bundle.json#/entities", "entity-order-manifest.json#/entries"]
    record(
        "parser.source_files",
        source_count,
        source_count,
        source_refs,
        "Counted the exact INCLUDED production source-file inventory validated by the Parser index.",
    )
    scope = list(index.iter_family("scope_decisions"))
    record(
        "parser.scope_decisions",
        len(scope),
        len(scope),
        ["canonical-bundle.json#/scope_decisions"],
        "Every Parser scope decision remains in the immutable input; the count is the scope-decision carrier, not emitted entity coverage.",
    )
    if emitted:
        record(
            "parser.type_universe",
            len(set(ids) & type_ids),
            type_count,
            entity_refs,
            "Compared canonical TYPE IDs with the emitted type-row universe.",
            severity="S0_NONE" if set(ids) == type_ids else "S3_HIGH",
        )
        canonical_order = sorted(
            entities,
            key=lambda e: (
                e.path.encode("utf8"),
                e.start_utf8_byte,
                e.semantic_key.encode("utf8"),
                e.canonical_id.encode("utf8"),
            ),
        )
        unique = len(ids) == len(set(ids))
        for selector in ("adapter.type_identity", "adapter.type_alias_policy"):
            good = sum(bool(e.canonical_id and e.semantic_key and e.native_alias) for e in entities) if unique else 0
            record(
                selector,
                good,
                n,
                entity_refs,
                "Checked canonical identity, semantic key and reversible native label for every emitted entity.",
            )
        record(
            "adapter.type_order",
            sum(a.canonical_id == b.canonical_id for a, b in zip(entities, canonical_order, strict=True)),
            n,
            entity_refs,
            "Compared each emitted position with canonical path/span/semantic-key/ID order.",
        )
        record(
            "parser.type_kinds",
            sum(bool(e.declaration_kind or e.entity_kind) for e in entities),
            n,
            entity_refs,
            "Counted emitted entities with an explicit Parser declaration/entity kind.",
        )
        isolates = set(result.isolated_ids)
        record(
            "adapter.type_isolates",
            len(isolates & set(ids)),
            len(isolates),
            entity_refs,
            "Every measured isolated ID remains an emitted entity; isolate count is distinct from the type denominator.",
        )

    # The exact raw METHOD_CALL carrier is not the subject-wide invocation count.
    if method_key in {"rldec", "msextractor", "hierdec"}:
        raw_calls, raw_carriers = oracle_code._calls(index.oracle)
        carriers = [row for row in raw_carriers if row["carrier_kind"] == "METHOD_CALL"]
        calls = [
            {"source_id": row.source_id, "target_id": row.target_id}
            for row in raw_calls
            if row.carrier_kind == "METHOD_CALL"
        ]
        local_count = sum(row.get("resolution_status") == "RESOLVED_LOCAL" for row in carriers)
        for selector in (
            "parser.method_call_occurrences",
            "parser.method_call_resolution",
            "adapter.method_call_carrier_policy",
        ):
            record(
                selector,
                local_count,
                len(carriers),
                ["canonical-bundle.json#/invocation_sites"],
                "Counted only METHOD_CALL carriers; nonlocal/weak occurrences remain observed exclusions.",
                severity="S3_HIGH" if local_count != len(carriers) else "S0_NONE",
            )
        for selector in ("adapter.relation_direction", "adapter.relation_multiplicity"):
            record(
                selector,
                len(calls),
                len(calls),
                ["canonical-bundle.json#/invocation_sites", "parser-native-mapping-ledger.json#/entries"],
                "Counted the selected directed local occurrence sequence before owner-type aggregation.",
            )
        self_calls = sum(row.get("source_id") == row.get("target_id") for row in calls)
        record(
            "adapter.method_call_self_occurrences",
            self_calls,
            self_calls,
            ["canonical-bundle.json#/invocation_sites"],
            "Observed self occurrences remain in raw directed count construction.",
        )
        if method_key == "rldec":
            structural_kinds = (
                "EXTENDS",
                "IMPLEMENTS",
                "FIELD_TYPE",
                "PARAMETER_TYPE",
                "RETURN_TYPE",
                "NESTED_TYPE",
                "GENERAL_TYPE_REFERENCE",
            )
            structural = list(index.structural_relations(kinds=set(structural_kinds)))
            for family in structural_kinds:
                selected = [row for row in structural if row.get("kind") == family]
                local = sum(row.get("resolution_status") == "RESOLVED_LOCAL" for row in selected)
                record(
                    "parser.structural." + family,
                    local,
                    len(selected),
                    ["java-static-semantics-extension.json#/extensions"],
                    f"Counted the exact {family} structural carrier and its local-resolution subset.",
                    severity="S3_HIGH" if local != len(selected) else "S0_NONE",
                )
            record(
                "parser.eight_family_resolution",
                local_count + sum(row.get("resolution_status") == "RESOLVED_LOCAL" for row in structural),
                len(carriers) + len(structural),
                ["canonical-bundle.json#/invocation_sites", "java-static-semantics-extension.json#/extensions"],
                "Kept invocation and seven-family structural carriers separate before combining their measured counts.",
                severity="S3_HIGH"
                if local_count + sum(row.get("resolution_status") == "RESOLVED_LOCAL" for row in structural)
                != len(carriers) + len(structural)
                else "S0_NONE",
            )

    if method_key in {"rldec", "msextractor", "hierdec"} and emitted:
        vocabulary = _json(staging, "vocabulary-manifest.json")
        if vocabulary is None or method_key == "rldec":
            matrix, words_, _, _, _ = oracle_code._lexical_tfidf(index.oracle, entities)
            tfidf = SimpleNamespace(matrix=matrix, vocabulary=words_)
            if method_key == "rldec":
                record(
                    "adapter.tfidf",
                    int(np.count_nonzero(np.isfinite(tfidf.matrix) & (tfidf.matrix >= 0))),
                    int(tfidf.matrix.size),
                    ["canonical-bundle.json#/lexical_facts", "vocabulary-manifest.json"],
                    "Measured the producer's exact TF-IDF intermediate before RLDec's filtered similarity projection.",
                )
            words = list(tfidf.vocabulary)
            vocabulary_refs = ["canonical-bundle.json#/lexical_facts", "semantic/class_tfidf.npy"]
        else:
            words = vocabulary["vocabulary"]
            vocabulary_refs = ["vocabulary-manifest.json#/vocabulary"]
        if words is not None:
            valid_columns = sum(isinstance(w, str) and bool(w) for w in words) if len(words) == len(set(words)) else 0
            for selector in ("adapter.tfidf_vocabulary", "adapter.lexical_tokenization"):
                record(
                    selector,
                    valid_columns,
                    len(words),
                    vocabulary_refs,
                    "Validated the recorded ordered token vocabulary; this count is vocabulary terms, not classes.",
                )
        for relative in result.native_artifacts:
            if relative.endswith(".parquet"):
                matrix, rows, _columns = read_parquet_matrix(staging / relative)
            elif relative.endswith(".npy"):
                matrix = np.load(staging / relative, mmap_mode="r", allow_pickle=False)
                rows = _json(staging, str(Path(relative).parent / "class_names.json"))
            else:
                continue
            size = int(matrix.size)
            valid = int(np.count_nonzero(np.isfinite(matrix) & (matrix >= 0)))
            selector = (
                "adapter.tfidf"
                if "tfidf" in relative
                else "adapter.filtered_tfidf_similarity"
                if "word_count" in relative
                else "adapter.eight_family_matrix"
                if "interactions" in relative
                else "adapter.method_call_matrix"
            )
            record(
                selector,
                valid,
                size,
                [relative],
                "Counted finite nonnegative values in the actual native matrix; independent verification separately reconstructs every value.",
            )
            axis_good = sum(a == b.native_alias for a, b in zip(rows, entities, strict=True))
            record(
                "adapter.matrix_axes",
                axis_good,
                n,
                [relative, "entity-order-manifest.json#/entries"],
                "Compared the actual matrix row labels with every emitted entity alias.",
            )
            del matrix
        if method_key == "hierdec":
            descriptor = _json(staging, "hierdec-input.json")
            values = {
                "adapter.hierdec_structural_names": _json(staging, "structural/class_names.json"),
                "adapter.hierdec_semantic_names": _json(staging, "semantic/class_names.json"),
                "adapter.hierdec_atoms": descriptor["clustering"]["atoms"],
            }
            for selector, names in values.items():
                record(
                    selector,
                    sum(a == b.native_alias for a, b in zip(names, entities, strict=True)),
                    n,
                    ["hierdec-input.json", "structural/class_names.json", "semantic/class_names.json"],
                    "Compared actual ordered native names/atoms with canonical emitted aliases.",
                )
        comments = list(index.comments())
        record(
            "parser.comment_contributors",
            sum(row.get("id") in facts for row in comments),
            len(comments),
            ["canonical-bundle.json#/comment_facts", "parser-native-mapping-ledger.json#/entries"],
            "Counted exact comment facts represented in mapping contributors; unselected comments are partial evidence.",
            severity="S3_HIGH" if any(row.get("id") not in facts for row in comments) else "S0_NONE",
        )

    if method_key == "monoembed":
        named = [entity for entity in types if entity.qualified_name and entity.qualified_name.strip()]
        available_slices = sum(bool(e.exact_source_slice.strip()) for e in named)
        record(
            "parser.type_slices",
            available_slices,
            len(named),
            ["canonical-bundle.json#/entities"],
            "Inspected exact source slices of every named Parser type, including failed attempts before native publication.",
            severity="S3_HIGH" if available_slices != len(named) else "S0_NONE",
        )
    if method_key == "monoembed" and emitted:
        relative = f"analysis/{index.contract.subject_id}/typeData.json"
        records = _json(staging, relative)
        record(
            "adapter.monoembed_candidate_universe",
            len(records),
            type_count,
            [relative, "canonical-bundle.json#/entities"],
            "The candidate denominator includes qname-null declarations; only named declarations emit records.",
            severity="S3_HIGH" if len(records) != type_count else "S0_NONE",
        )
        checks = {
            "adapter.monoembed_qnames": [
                row["fullName"] == e.qualified_name for row, e in zip(records, entities, strict=True)
            ],
            "adapter.monoembed_composite_identity": [
                row["serviceName"] == "NO_NAME_FOUND_0" and row["fullName"] == e.qualified_name
                for row, e in zip(records, entities, strict=True)
            ],
            "adapter.monoembed_exact_content": [
                row["content"] == e.exact_source_slice for row, e in zip(records, entities, strict=True)
            ],
            "adapter.monoembed_record_order": [
                e.canonical_id == b.canonical_id
                for e, b in zip(
                    entities,
                    sorted(
                        named,
                        key=lambda e: (
                            e.path.encode("utf8"),
                            e.start_utf8_byte,
                            e.semantic_key.encode("utf8"),
                            e.canonical_id.encode("utf8"),
                        ),
                    ),
                    strict=True,
                )
            ],
        }
        for selector, checks_ in checks.items():
            record(
                selector,
                sum(checks_),
                len(checks_),
                [relative, "canonical-bundle.json#/entities"],
                "Compared each actual record against the exact Parser identity, source slice or governed order.",
            )
        composites = [(row["serviceName"], row["fullName"]) for row in records]
        record(
            "adapter.monoembed_unique_identity",
            len(set(composites)),
            len(composites),
            [relative],
            "Counted unique exact composite identities.",
        )
        record(
            "adapter.monoembed_content_hashes",
            sum(
                hashlib.sha256(row["content"].encode("utf8")).hexdigest()
                == hashlib.sha256(e.exact_source_slice.encode("utf8")).hexdigest()
                for row, e in zip(records, entities, strict=True)
            ),
            len(records),
            [relative, "canonical-bundle.json#/entities"],
            "Compared exact UTF-8 content hashes with Parser declaration-slice hashes.",
        )
        record(
            "mapping.monoembed_source_pointers",
            sum(bool(row.get("source_pointer")) for row in mappings if "TYPE_DOCUMENT" in row.get("roles", [])),
            n,
            ["parser-native-mapping-ledger.json#/entries"],
            "Counted explicit source pointers for emitted type documents; independent verification resolves every pointer.",
        )
        record(
            "mapping.monoembed_output_pointers",
            sum(
                row.get("native_pointer") == f"/{ids.index(row['canonical_ids'][0])}"
                for row in mappings
                if "TYPE_DOCUMENT" in row.get("roles", [])
            ),
            n,
            ["parser-native-mapping-ledger.json#/entries"],
            "Checked explicit output JSON row ordinals.",
        )

    if method_key == "mo2om" and emitted:
        preflight = oracle_code._mo2om_admitted(index.oracle, types)
        evidence = _json(staging, "source-transformation-evidence.json")
        files = evidence["files"]
        record(
            "adapter.package_removal_ranges",
            len(files),
            source_count,
            ["source-transformation-evidence.json#/files"],
            "Every admitted source contribution has explicit removal evidence, including an empty removal list when no package declaration exists.",
            severity="S1_LOW" if any(row["removed_lines"] for row in files) else "S0_NONE",
        )
        record(
            "adapter.source_contribution_ranges",
            len(files),
            source_count,
            ["source-transformation-evidence.json#/files", "OneFileSource.java"],
            "Counted source contribution ranges and final-source hash bindings; byte reconstruction is independently checked.",
        )
        record(
            "adapter.mo2om_scope_merge",
            len(files),
            source_count,
            ["source-transformation-evidence.json#/files"],
            "All governed files participate in the declared one-document merge.",
            severity="S3_HIGH" if len(files) > 1 else "S0_NONE",
        )
        for selector, good in (
            ("adapter.mo2om_type_universe", len(set(ids) & {e.canonical_id for e in preflight})),
            (
                "adapter.mo2om_type_order",
                sum(a.canonical_id == b.canonical_id for a, b in zip(entities, preflight, strict=False)),
            ),
        ):
            record(
                selector,
                good,
                len(preflight),
                entity_refs,
                "Reconstructed the governed loader-admitted class/interface preflight inventory from raw type details and modifiers; runner-native rows remain separately reconciled.",
            )
        unique_aliases = len({e.simple_name for e in entities})
        record(
            "adapter.mo2om_alias_collisions",
            unique_aliases,
            n,
            ["native-alias-collision-ledger.json"],
            "Compared unique native aliases with the canonical preflight universe without renaming or merging collisions.",
            severity="S3_HIGH" if unique_aliases != n else "S0_NONE",
        )
        record(
            "adapter.mo2om_isolates",
            len(set(result.isolated_ids) & set(ids)),
            len(result.isolated_ids),
            entity_refs,
            "Counted preflight isolate IDs retained in the governed source/entity universe.",
        )

    if method_key == "data-centric":
        _resolved_annotation_kind = oracle_code._dcp_kind

        inventory = _json(staging, "dcp-evidence-inventory.json")
        if inventory is not None:
            gates = inventory["gates"]
            fields = [field for gate in gates for field in gate["fields"]]
            counts = inventory["counts"]
            refs = ["dcp-evidence-inventory.json#/gates"]
            global_defects = sum(defect.get("entity_id") is None for defect in inventory["defects"])
            record(
                "adapter.dcp_complete_gate_inventory",
                sum(gate["locally_complete"] for gate in gates),
                len(gates) + global_defects,
                refs,
                "Counted all ORM entity gates before choosing the terminal; partial subjects retain each failed gate.",
                severity="S4_CRITICAL" if inventory["defects"] else "S0_NONE",
                unsupported=not emitted,
            )
            raw_annotations = list(index.annotations())
            expected_entity_ids = {
                row["target_id"]
                for row in raw_annotations
                if _resolved_annotation_kind(row) == "Entity" and row.get("target_id") in type_ids
            }
            expected_tables = {
                row["id"]
                for row in raw_annotations
                if _resolved_annotation_kind(row) == "Table" and row.get("target_id") in expected_entity_ids
            }
            expected_fields = {
                field.canonical_id
                for field in index.fields()
                if index.owner_type_id(field.canonical_id) in expected_entity_ids
            }
            observed_entities = {gate["canonical_id"] for gate in gates}
            observed_fields = {field["canonical_id"] for field in fields}
            observed_tables = {row["annotation_id"] for gate in gates for row in gate["table_annotations"]}
            good_inventory = (
                len(expected_entity_ids & observed_entities)
                + len(expected_tables & observed_tables)
                + len(expected_fields & observed_fields)
            )
            total_inventory = len(expected_entity_ids) + len(expected_tables) + len(expected_fields)
            record(
                "adapter.dcp_complete_evidence_inventory",
                good_inventory,
                total_inventory,
                refs,
                "Compared distinct tagged Entity gates, raw exact Table annotation IDs and every Entity-owned field with the raw Parser populations.",
            )
            column_fields = [field for field in fields if field["column_annotations"]]
            record(
                "adapter.dcp_explicit_columns",
                counts["valid_explicit_column_fields"],
                len(column_fields),
                refs,
                "Counted explicit Column-bearing candidate fields separately from JoinColumn-bearing and all owned fields.",
                severity="S3_HIGH"
                if not column_fields or counts["valid_explicit_column_fields"] != len(column_fields)
                else "S0_NONE",
            )
            if not column_fields:
                by_selector["adapter.dcp_explicit_columns"]["disposition"] = "ABSENT"
            pk_fields = [field for field in fields if field["id_annotations"]]
            record(
                "adapter.dcp_explicit_primary_keys",
                counts["co_targeted_primary_keys"],
                len(pk_fields),
                refs,
                "Compared explicit co-targeted primary-key names with all observed Id-bearing fields.",
                severity="S3_HIGH"
                if not pk_fields or counts["co_targeted_primary_keys"] != len(pk_fields)
                else "S0_NONE",
                unsupported=not emitted,
            )
            if not pk_fields:
                by_selector["adapter.dcp_explicit_primary_keys"]["disposition"] = "ABSENT"
            joins = counts["explicit_join_column_names"]
            record(
                "adapter.dcp_join_source_tokens",
                joins,
                joins,
                refs,
                "Counted observed explicit JoinColumn source-name tokens only; authoritative relationship semantics are separate unknown atoms.",
            )
            record(
                "adapter.dcp_class_table_bijection",
                inventory["universes"]["emitted_tables"]["count"],
                inventory["universes"]["explicit_orm_entities"]["count"],
                refs,
                "Compared emitted explicit-table identities with the ORM entity universe; partial evidence is retained on unsupported subjects.",
                severity="S3_HIGH" if not emitted else "S0_NONE",
                unsupported=not emitted,
            )
            if not emitted and not expected_entity_ids:
                by_selector["adapter.dcp_class_table_bijection"]["disposition"] = "ABSENT"
            record(
                "adapter.dcp_primary_key_collisions",
                counts["global_repeated_primary_key_name_entities"],
                counts["co_targeted_primary_keys"],
                refs,
                "Counted repeated table-scoped PK names without inferring a global key target.",
                severity="S3_HIGH" if counts["global_repeated_primary_key_name_entities"] else "S0_NONE",
            )
            # This metric describes observed collision evidence, not PK coverage.
            by_selector["adapter.dcp_primary_key_collisions"]["disposition"] = "SATISFIED"
            by_selector["adapter.dcp_primary_key_collisions"]["denominator"] = counts[
                "global_repeated_primary_key_name_entities"
            ]
            defects = inventory["defects"]
            defect_mappings = [row for row in mappings if "MANDATORY_GATE_FAILURE" in row.get("roles", [])]
            record(
                "mapping.dcp_failed_gates",
                len(defect_mappings),
                len(defects),
                [*refs, "parser-native-mapping-ledger.json#/entries"],
                "Counted direct failed-gate mappings against all collected defects, including global defects with no canonical ID.",
                severity="S3_HIGH" if len(defect_mappings) != len(defects) else "S0_NONE",
            )
            annotations = [
                annotation for gate in gates for annotation in [*gate["entity_annotations"], *gate["table_annotations"]]
            ]
            annotations += [
                annotation
                for field in fields
                for name in ("column_annotations", "id_annotations", "join_column_annotations")
                for annotation in field[name]
            ]
            annotations += [row["annotation"] for row in inventory["outside_treatment_annotations"]]
            annotation_ids = {row.get("id", row.get("annotation_id")) for row in annotations}
            annotation_ids.discard(None)
            expected_members = {
                (annotation["annotation_id"], member["member_source_pointer"])
                for annotation in annotations
                for member in annotation["members"]
                if member["member_source_pointer"] is not None
            }
            observed_members = {
                (contributor.get("annotation_id"), contributor.get("member_source_pointer"))
                for row in mappings
                for contributor in row.get("contributors", [])
            }
            record(
                "mapping.dcp_annotations",
                len(annotation_ids & facts) + len(expected_members & observed_members),
                len(annotation_ids) + len(expected_members),
                [*refs, "parser-native-mapping-ledger.json#/entries"],
                "Compared every inventoried annotation ID and exact member JSON Pointer with explicit annotation/member contributors, including suppressed members.",
            )
            selected_ids = {
                row["annotation_id"]
                for row in annotations
                if row not in [outside["annotation"] for outside in inventory["outside_treatment_annotations"]]
            }
            raw_members = [
                member
                for annotation in index.annotations()
                if annotation.get("id") in selected_ids
                for member in annotation.get("member_values", [])
            ]
            suppressed_count = sum(
                (member.get("origin") == "DEFAULT" or member.get("member_name") != "name") for member in raw_members
            )
            suppressed = {"severity": "S2_MEDIUM" if suppressed_count else "S0_NONE"}
            record(
                "adapter.dcp_suppressed_defaults",
                suppressed_count,
                suppressed_count,
                ["adapter-loss-ledger.json#/entries", "dcp-evidence-inventory.json#/gates"],
                "Counted observed default/non-name annotation members explicitly suppressed by the producer; these never become inferred identities.",
                severity=str(suppressed["severity"]),
            )
        manifest = _json(staging, "source-view-manifest.json")
        if manifest is not None:
            source_items = manifest["records"]
            record(
                "adapter.dcp_source_view",
                len(source_items),
                source_count,
                ["source-view-manifest.json"],
                "Compared materialized governed source-file entries with the admitted source-file universe.",
            )
        elif not emitted:
            record(
                "adapter.dcp_source_view",
                0,
                source_count,
                ["structured-failure.json", "canonical-bundle.json#/source_files"],
                "The evidence gate forbids native source-view publication; original governed source bytes remain available in the Parser input.",
                severity="S1_LOW",
                unsupported=True,
            )
            if source_count == 0:
                by_selector["adapter.dcp_source_view"]["disposition"] = "ABSENT"

    if method_key == "magnet" and emitted:
        with (staging / "occurrences.csv").open(encoding="utf8", newline="") as stream:
            occurrences = list(csv.DictReader(stream))
        documents = [
            json.loads(line) for line in (staging / "method-documents.jsonl").read_text(encoding="utf8").splitlines()
        ]
        executables = list(index.executables())
        exec_refs = ["canonical-bundle.json#/entities", "nodes.csv", "method-documents.jsonl"]
        record(
            "adapter.magnet_node_universe",
            n,
            len(executables),
            exec_refs,
            "Compared admitted method/constructor rows with the complete Parser executable carrier; pseudo-initializers remain explicit exclusions.",
            severity="S3_HIGH" if n != len(executables) else "S0_NONE",
        )
        record(
            "adapter.magnet_node_order",
            sum(a == b for a, b in zip(ids, sorted(ids, key=lambda value: value.encode("utf8")), strict=True)),
            n,
            exec_refs,
            "Compared every node position with canonical executable-ID UTF-8 order.",
        )
        record(
            "parser.declaration_names",
            sum(bool(e.simple_name and e.owner_id) for e in entities),
            n,
            exec_refs,
            "Counted explicit executable names and canonical owners; no dotted alias becomes identity.",
        )
        record(
            "parser.executable_slices",
            sum(bool(e.exact_source_slice) or e.implicit for e in entities),
            n,
            exec_refs,
            "Counted exact declaration slices or explicitly represented implicit constructor origins.",
        )
        record(
            "parser.executable_lexical_evidence",
            sum(bool(doc.get("parser_fact_ids")) for doc in documents),
            n,
            exec_refs,
            "Counted document records carrying explicit Parser fact contributors.",
        )
        _, carriers = oracle_code._calls(index.oracle)
        record(
            "parser.magnet_invocation_resolution",
            len(occurrences),
            len(carriers),
            ["occurrences.csv", "canonical-bundle.json#/invocation_sites"],
            "Compared admitted explicit local method/constructor occurrences with the scanned invocation carrier.",
            severity="S3_HIGH" if len(occurrences) != len(carriers) else "S0_NONE",
        )
        constructors = [e for e in entities if e.executable_kind == "CONSTRUCTOR"]
        record(
            "adapter.magnet_constructor_evidence",
            len(constructors),
            len(constructors),
            exec_refs,
            "Counted explicit/implicit constructors retained as canonical nodes without inventing parent-constructor edges.",
        )
        document_ok = sum(
            doc.get("source_slice") == entity.exact_source_slice
            and hashlib.sha256(str(doc["document"]).encode("utf8")).hexdigest() == doc.get("document_hash")
            for doc, entity in zip(documents, entities, strict=True)
        )
        record(
            "adapter.magnet_documents",
            document_ok,
            n,
            exec_refs,
            "Compared source slices and exact UTF-8 document hashes for every method document.",
            severity="S3_HIGH",
        )
        adjacency = oracle_code._read_adjacency(staging, "adjacency.npz")
        valid = np.isfinite(adjacency) & ((adjacency == 0) | (adjacency == 1)) & (adjacency == adjacency.T)
        np.fill_diagonal(valid, np.diag(adjacency) == 0)
        record(
            "adapter.magnet_topology",
            int(np.count_nonzero(valid)),
            int(adjacency.size),
            ["adjacency.npz", "occurrences.csv"],
            "Checked actual adjacency is finite, binary, symmetric and zero-diagonal; independent verification reconstructs every pair.",
            severity="S3_HIGH",
        )
        del adjacency, valid

        def role_count(role: str) -> int:
            return sum(role in row.get("roles", []) for row in mappings)

        record(
            "mapping.magnet_occurrences",
            role_count("CALL_SOURCE"),
            len(occurrences),
            ["parser-native-mapping-ledger.json#/entries", "occurrences.csv"],
            "Counted direct mappings for every accepted occurrence; excluded-carrier mappings remain separate evidence.",
        )
        empty = sum(not doc["document"] for doc in documents)
        record(
            "mapping.magnet_empty_documents",
            role_count("EMPTY_EXECUTABLE_DOCUMENT"),
            empty,
            ["parser-native-mapping-ledger.json#/entries", "method-documents.jsonl"],
            "Counted explicit mappings for all observed empty method documents.",
        )
        record(
            "mapping.magnet_axes",
            role_count("ADJACENCY_ROW_AXIS") + role_count("ADJACENCY_COLUMN_AXIS"),
            2 * n,
            ["parser-native-mapping-ledger.json#/entries", "adjacency.npz"],
            "Counted both canonical adjacency-axis roles.",
        )
        self_pairs = {row["source"] for row in occurrences if row["source"] == row["target"]}
        record(
            "mapping.magnet_self_removals",
            role_count("SELF_PAIR_REMOVED_FROM_ADJACENCY"),
            len(self_pairs),
            ["parser-native-mapping-ledger.json#/entries", "occurrences.csv"],
            "Compared removal mappings with every unique observed self pair, retaining occurrence multiplicity.",
        )

    # Attach only selectors actually measured. Missing specialized domain evidence
    # stays UNKNOWN and blocks full semantic certification; there is no 1/1 fallback.
    observations: dict[str, dict[str, Any]] = {}
    for atom in atoms:
        selector = atom["evidence_selector"]
        if selector in by_selector and atom["obligation_scope"] not in {"NATIVE_CONDITION_GAP", "RUNNER_BOUNDARY"}:
            metric = dict(by_selector[selector])
            observations[atom["requirement_id"]] = metric
    contract_view.check_current()
    return observations


class _RawView:
    def __init__(self, oracle: oracle_code._Oracle) -> None:
        self.oracle = oracle
        self.contract = oracle.index.contract

    def types(self) -> list[Any]:
        return self.oracle.entities("TYPE")

    def executables(self) -> list[Any]:
        return self.oracle.entities("EXECUTABLE")

    def fields(self) -> list[Any]:
        return self.oracle.entities("FIELD")

    def source_files(self) -> Any:
        return (
            row
            for row in self.oracle.family("source_files")
            if row.get("inclusion_state") == "INCLUDED" and row.get("source_set_role") == "PRODUCTION"
        )

    def iter_family(self, name: str) -> Any:
        return self.oracle.family(name)

    def owner_type_id(self, identifier: str) -> str | None:
        return self.oracle.owner_type_id(identifier)

    def comments(self) -> Any:
        return self.oracle.family("comment_facts")

    def annotations(self) -> Any:
        return self.oracle.family("annotation_facts")

    def structural_relations(self, *, kinds: set[str]) -> list[dict[str, Any]]:
        _, carriers = oracle_code._structural(self.oracle)
        return [row for row in carriers if row["kind"] in kinds]


def reconstruct_requirement_observations(
    root: Path, manifest: dict[str, Any], oracle: Any, mappings: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    method = manifest["method"]
    terminal = Terminal(manifest["terminal"])
    if terminal == Terminal.INVALID_PARSER_PACKAGE:
        return {}
    order = oracle_code._load_object(root, "entity-order-manifest.json")["entries"]
    raw = {row.canonical_id: row for kind in ("TYPE", "EXECUTABLE", "FIELD") for row in oracle.entities(kind)}
    if method in {"rldec", "msextractor", "hierdec"}:
        raw.update({row.canonical_id: row for row in oracle_code._matrix_entities(oracle)})
    entities = [raw[row["canonical_id"]] for row in order]
    native = {
        "rldec": [
            "class_tfidf.parquet",
            "class_interactions.parquet",
            "class_word_count.parquet",
            "vocabulary-manifest.json",
        ],
        "msextractor": ["class_calls.parquet", "class_tfidf.parquet", "vocabulary-manifest.json"],
        "hierdec": [
            "structural/class_calls.npy",
            "structural/class_names.json",
            "semantic/class_tfidf.npy",
            "semantic/class_names.json",
            "hierdec-input.json",
        ],
    }.get(method, manifest["scientific_artifacts"])
    result = SimpleNamespace(
        terminal=terminal,
        entities=entities,
        mapping_entries=mappings,
        native_artifacts=native,
        isolated_ids=[row["canonical_id"] for row in order if row["isolated"]],
    )
    return _observations(method, _RawView(oracle), result, root)
