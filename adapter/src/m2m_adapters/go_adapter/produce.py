"""Seven bounded Go writers. No method, model or database execution."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..core.serialization import write_adjacency_npz, write_csv, write_json, write_jsonl, write_npy, write_parquet
from ..core.text import rldec_similarity
from .contracts import ARTIFACTS, COMMON, EMITTED, NUMERIC, OPERATIONS, SETTINGS, UNSUPPORTED, envelope
from .governance import consumer, loss_records, package_manifest, requirements
from .projection import Projection


def unit_rows(p: Projection, method: str, emitted: bool) -> list[dict[str, Any]]:
    order = {key: i for i, key in enumerate(p.ids(method))}
    rows = []
    candidates = (
        list(p.files.values())
        if method != "magnet"
        else [r for r in p.declarations.values() if r["data"]["kind"] in OPERATIONS]
    )
    for row in candidates:
        d, key = row["data"], row["id"]
        fid = key if row["family"] == "file" else d["file"]["id"]
        f = p.files[fid]["data"]
        ordinal = order.get(key)
        rows.append(
            {
                "unit_id": key,
                "source_pointer": row["pointer"],
                "entity_kind": "GO_OPERATION" if method == "magnet" else "GO_SOURCE_FILE",
                "file_id": fid,
                "path": f["path"],
                "package": f.get("package"),
                "span": d.get("span", {"file": {"scope": "LOCAL", "id": fid}, "start": 0, "end": f["byte_length"]}),
                "native_kind": d.get("kind", "FILE"),
                "owner": d.get("owner"),
                "receiver": d.get("receiver"),
                "body_state": d.get("body_state"),
                "display_label": d.get("display_name", f["path"]),
                "source_sha256": f["sha256"],
                "admission_reasons": p.file_reasons[fid],
                "scope_predicates": {
                    k: f[k] for k in ("origin", "role", "membership", "semantic_inclusion", "parse_status")
                },
                "ordinal": ordinal,
                "alias": f"u{ordinal:06d}" if ordinal is not None else None,
                "emitted": emitted and key in order,
                "population_role": "ADMITTED" if emitted and key in order else "CANDIDATE_NOT_EMITTED",
            }
        )
    return rows


def entity_rows(p: Projection, method: str, emitted: bool) -> Iterator[dict[str, Any]]:
    for row in p.declarations.values():
        d = row["data"]
        fid = d["file"]["id"]
        key = row["id"] if method == "magnet" else fid
        admitted = key in (p.operations if method == "magnet" else p.admitted)
        yield {
            "native_id": row["id"],
            "pointer": row["pointer"],
            "kind": d["kind"],
            "file_id": fid,
            "owner": d["owner"],
            "unit_id": key if admitted else None,
            "emitted_unit_id": key if admitted and emitted else None,
            "mapping_role": "DECLARATION_TO_PHYSICAL_FILE" if method != "magnet" else "OPERATION_IDENTITY_OR_CONTEXT",
            "reason": "ADMITTED"
            if admitted
            else p.file_reasons[fid][0]
            if p.file_reasons[fid]
            else "NON_OPERATION_CONTEXT",
        }


def observations(p: Projection, method: str, emitted: bool, fact_counts: Counter[str]) -> dict[str, Any]:
    ids = p.ids(method)
    calls = [] if method in {"data-centric", "monoembed"} else p.op_calls if method == "magnet" else p.calls
    pairs = {
        (min(r["source_unit_id"], r["target_unit_id"]), max(r["source_unit_id"], r["target_unit_id"]))
        for r in calls
        if r["source_unit_id"] != r["target_unit_id"]
    }
    active = {k for r in calls for k in (r["source_unit_id"], r["target_unit_id"])}
    graph_active = {k for pair in pairs for k in pair}
    n, v = len(p.file_units), len(p.tfidf.vocabulary)
    dcount = sum(1 for d in p.declarations.values() if d["data"]["file"]["id"] in p.admitted)
    return {
        "input_member_count": 4,
        "record_count": sum(p.raw.universe["families"].values()),
        "file_count": len(p.files),
        "file_unit_count": n,
        "selected_source_file_count": sum(r["data"]["semantic_inclusion"] == "SELECTED" for r in p.files.values()),
        "file_primary_exclusions": dict(Counter(x[0] for x in p.file_reasons.values() if x)),
        "file_role_origin_populations": dict(
            Counter(r["data"]["origin"] + "/" + r["data"]["role"] for r in p.files.values())
        ),
        "declaration_count": len(p.declarations),
        "file_mapped_declaration_count": dcount,
        "operation_unit_count": len(p.operation_units),
        "candidate_unit_count": len(ids),
        "emitted_unit_count": len(ids) if emitted else 0,
        "raw_call_count": p.raw.universe["variants"].get("occurrence/CALL", 0),
        "file_call_candidate_sites": len(p.calls),
        "method_call_sites": len(calls),
        "call_basis_counts": dict(Counter(r["edge_basis"] for r in calls)),
        "call_mode_counts": dict(Counter(r["call_mode"] for r in calls)),
        "self_call_sites": sum(r["source_unit_id"] == r["target_unit_id"] for r in calls),
        "self_pair_count": len({r["source_unit_id"] for r in calls if r["source_unit_id"] == r["target_unit_id"]}),
        "undirected_pair_count": len(pairs),
        "call_isolate_ids": [i for i in ids if i not in active],
        "graph_isolate_ids": [i for i in ids if i not in graph_active],
        "type_use_contributions": len(p.types),
        "implements_pair_count": len(p.implements),
        "implements_witness_count": sum(len(g["contributors"]) for g in p.implements.values()),
        "rldec_interaction_sum": len(p.calls) + len(p.types) + len(p.implements),
        "vocabulary_size": v,
        "tfidf_cell_population": n * v,
        "lexical_token_count": sum(sum(c.values()) for c in p.tokens.values()),
        "lexical_zero_unit_ids": [k for k, values in p.tokens.items() if not values],
        "source_byte_population": sum(p.files[fid]["data"]["byte_length"] for fid in p.file_units),
        "fact_population": sum(fact_counts.values()),
        "fact_dispositions": dict(fact_counts),
        "raw_tag_count": len(p.tags),
        "raw_import_count": len(p.imports),
        "database_table_count": None,
        "database_relationship_count": None,
        "runtime_call_count": None,
        "native_entity_count": None,
        "native_feature_count": None,
        "unknown_population_reason": "NOT_ESTABLISHED_BY_STATIC_NATIVE_CONTRACT;NOT_ZERO",
    }


def dcp_inventory(p: Projection) -> dict[str, Any]:
    return {
        "capability": "NATIVE_ONLY_RAW_PERSISTENCE_EVIDENCE",
        "schema_carrier_present": False,
        "database_interpretation": "NOT_IMPLEMENTED",
        "supplement_mode": "DISABLED_NOT_IMPLEMENTED",
        "source_evidence_present": bool(p.file_units),
        "source_inventory": p.persistence_source_inventory(),
        "raw_tag_count": len(p.tags),
        "tags": p.tags,
        "imports": p.imports,
        "lexical_persistence_candidate_tag_ids": [
            r["id"] for r in p.tags if any(text in r["source_text"] for text in ("gorm:", "xorm:", "db:", "bun:"))
        ],
        "candidate_definition": "RAW_LITERAL_TAG_MARKERS_ONLY;NOT_TABLES_OR_COMPLETE_ORM_COVERAGE",
        "known_tables": None,
        "known_columns": None,
        "known_primary_keys": None,
        "known_foreign_keys": None,
        "table_to_file_mapping": None,
        "unknown_reason": "NO_VALIDATED_STRUCTURED_DATABASE_INTERPRETATION",
        "failed_gates": p.failures("data-centric"),
        "parser_defect": False,
        "code_candidate_unit_ids": p.file_units,
        "native_record_families": p.raw.universe["families"],
    }


def vocabulary(p: Projection) -> dict[str, Any]:
    return {
        "ordered_tokens": list(p.tfidf.vocabulary),
        "document_count": len(p.file_units),
        "document_frequencies": list(p.tfidf.document_frequencies),
        "idf": list(p.tfidf.inverse_document_frequencies),
        "raw_token_counts_by_unit": {k: dict(v) for k, v in p.tokens.items()},
        "zero_unit_ids": [k for k, v in p.tokens.items() if not v],
        "rldec_retained_columns": [
            i for i, df in enumerate(p.tfidf.document_frequencies) if df <= len(p.file_units) // 2
        ],
        "settings": SETTINGS,
    }


def with_cells(rows: list[dict[str, Any]], ids: list[str], artifact: str) -> Iterator[dict[str, Any]]:
    order = {key: i for i, key in enumerate(ids)}
    for row in rows:
        yield {
            **row,
            "output_artifact": artifact,
            "row": order[row["source_unit_id"]],
            "column": order[row["target_unit_id"]],
        }


def write_package(
    p: Projection, method: str, subject: str, destination: Path, identity: dict[str, Any]
) -> dict[str, Any]:
    destination.mkdir(parents=True, exist_ok=False)
    failures = p.failures(method)
    emitted = not failures
    terminal = EMITTED if emitted else UNSUPPORTED
    ids = p.ids(method)

    def out(name: str, role: str, data: dict[str, Any]) -> None:
        write_json(destination / name, envelope(role, subject, method, data))

    out("units.json", "units", {"records": unit_rows(p, method, emitted)})
    out(
        "entity-order-manifest.json",
        "entity-order",
        {
            "candidate_unit_ids": ids,
            "emitted_unit_ids": ids if emitted else [],
            "aliases": {key: f"u{i:06d}" for i, key in enumerate(ids)},
            "ordering": "MODULE_PATH_SPAN_KIND_ID_UTF8" if method == "magnet" else "MODULE_PATH_ID_UTF8",
            "mapping_cardinality": "OPERATION_IDENTITY"
            if method == "magnet"
            else "MANY_DECLARATIONS_TO_ONE_PHYSICAL_FILE",
        },
    )
    write_jsonl(destination / "entity-to-unit.jsonl", entity_rows(p, method, emitted))
    dispositions: Counter[str] = Counter()

    def facts() -> Iterator[dict[str, Any]]:
        for row in p.fact_rows(method, emitted):
            dispositions[row["disposition"]] += 1
            yield row

    write_jsonl(destination / "fact-dispositions.jsonl", facts())
    measured = observations(p, method, emitted, dispositions)
    out("coverage-summary.json", "coverage", measured)
    out("requirement-status.json", "requirements", {"entries": requirements(method, measured, terminal)})
    out("adapter-loss-ledger.json", "loss", {"entries": loss_records(method, measured, terminal)})
    source_mappings = []
    graph_mapping: dict[str, Any] | None = None
    if emitted:
        if method in NUMERIC:
            out("vocabulary-manifest.json", "vocabulary", vocabulary(p))
        if method == "rldec":
            write_parquet(destination / "file_interactions.parquet", p.r, ids, ids)
            write_parquet(destination / "file_tfidf.parquet", p.tfidf.matrix, ids, p.tfidf.vocabulary)
            write_parquet(destination / "file_semantic_similarity.parquet", rldec_similarity(p.tfidf), ids, ids)
            write_jsonl(
                destination / "relation-contributions.jsonl",
                with_cells([*p.calls, *p.types, *p.implements.values()], ids, "file_interactions.parquet"),
            )
        if method in {"msextractor", "mo2om"}:
            write_parquet(destination / "file_calls.parquet", p.c, ids, ids)
        if method == "msextractor":
            write_parquet(destination / "file_tfidf.parquet", p.tfidf.matrix, ids, p.tfidf.vocabulary)
        if method == "hierdec":
            write_npy(destination / "structural/file_calls.npy", p.c)
            write_npy(destination / "semantic/file_tfidf.npy", p.tfidf.matrix)
            write_json(destination / "structural/file_names.json", ids)
            write_json(destination / "semantic/file_names.json", ids)
        if method in {"mo2om", "msextractor", "hierdec"}:
            write_jsonl(
                destination / "call-contributions.jsonl",
                with_cells(p.calls, ids, "structural/file_calls.npy" if method == "hierdec" else "file_calls.parquet"),
            )
        if method in {"monoembed", "mo2om"}:
            write_jsonl(destination / "unit-documents.jsonl", p.file_documents())
            source_mappings = [
                {
                    "unit_id": key,
                    "native_pointer": p.files[key]["pointer"],
                    "source_file_id": key,
                    "input_start": 0,
                    "input_end": p.files[key]["data"]["byte_length"],
                    "output_artifact": "unit-documents.jsonl",
                    "output_row": i,
                    "output_field": "content",
                }
                for i, key in enumerate(ids)
            ]
        if method == "magnet":
            positions = {key: i for i, key in enumerate(ids)}
            grouped: dict[tuple[str, str], list[str]] = {}
            removed: dict[str, list[str]] = {}
            for call in p.op_calls:
                a, b = call["source_unit_id"], call["target_unit_id"]
                if a == b:
                    removed.setdefault(a, []).append(call["contribution_id"])
                else:
                    grouped.setdefault(tuple(sorted((a, b))), []).append(call["contribution_id"])
            graph_mapping = {
                "removed_self_sites": removed,
                "edges": [
                    {
                        "units": list(pair),
                        "row": positions[pair[0]],
                        "column": positions[pair[1]],
                        "symmetric_cells": True,
                        "site_ids": sites,
                    }
                    for pair, sites in sorted(grouped.items())
                ],
                "directed_site_evidence": "occurrences.csv",
            }
            nodes = []
            for i, key in enumerate(ids):
                d = p.declarations[key]["data"]
                nodes.append(
                    {
                        "ordinal": i,
                        "unit_id": key,
                        "alias": f"u{i:06d}",
                        "operation_kind": d["kind"],
                        "file_id": d["file"]["id"],
                        "path": p.files[d["file"]["id"]]["data"]["path"],
                        "start": d["span"]["start"],
                        "end": d["span"]["end"],
                        "owner_id": d["owner"]["id"],
                        "body_state": d.get("body_state", "NOT_APPLICABLE"),
                    }
                )
            write_csv(
                destination / "nodes.csv",
                nodes,
                fieldnames=[
                    "ordinal",
                    "unit_id",
                    "alias",
                    "operation_kind",
                    "file_id",
                    "path",
                    "start",
                    "end",
                    "owner_id",
                    "body_state",
                ],
            )
            calls = [
                {
                    "site_id": r["contribution_id"],
                    **{
                        k: r[k]
                        for k in (
                            "source_unit_id",
                            "target_unit_id",
                            "edge_basis",
                            "call_mode",
                            "file_id",
                            "start",
                            "end",
                        )
                    },
                }
                for r in p.op_calls
            ]
            write_csv(
                destination / "occurrences.csv",
                calls,
                fieldnames=[
                    "site_id",
                    "source_unit_id",
                    "target_unit_id",
                    "edge_basis",
                    "call_mode",
                    "file_id",
                    "start",
                    "end",
                ],
            )
            write_adjacency_npz(destination / "adjacency.npz", p.adjacency())
            write_jsonl(destination / "operation-documents.jsonl", p.operation_documents())
            source_mappings = [
                {
                    "unit_id": key,
                    "native_pointer": p.declarations[key]["pointer"],
                    "output_artifact": "operation-documents.jsonl",
                    "output_row": i,
                    "output_field": "segments",
                    "rule": "EACH_SEGMENT_EXACT_INPUT_SPAN;EXPLICIT_LF_SEPARATORS",
                }
                for i, key in enumerate(ids)
            ]
        if method in {"mo2om", "hierdec", "magnet", "monoembed"}:
            out(f"{method}-input.json", "method-input", consumer(method, ids, True))
    if method == "data-centric":
        out("dcp-evidence-inventory.json", "dcp-inventory", dcp_inventory(p))
    if failures:
        out(
            "structured-failure.json",
            "failure",
            {
                "terminal": terminal,
                "failed_gates": failures,
                "observed_evidence": "coverage-summary.json",
                "unknown_populations_are_not_zero": True,
            },
        )
    out(
        "parser-native-mapping-ledger.json",
        "mapping",
        {
            "input_native_sha256": p.raw.inputs["native.json"]["sha256"],
            "declaration_mapping": {
                "artifact": "entity-to-unit.jsonl",
                "input_pointer_field": "pointer",
                "identity_field": "native_id",
            },
            "fact_mapping": {
                "artifact": "fact-dispositions.jsonl",
                "input_pointer_field": "pointer",
                "identity_field": "id",
                "omissions": "EVERY_NONCONTRIBUTOR_HAS_PRIMARY_REASON_AND_NATIVE_DIMENSIONS",
            },
            "lexical_mapping": {
                "artifact": "fact-dispositions.jsonl",
                "unit_field": "lexical_unit_id",
                "count_field": "token_counts",
                "column_order": "vocabulary-manifest.json:data.ordered_tokens",
                "rule": "RAW_COUNTS_THEN_DECLARED_TFIDF",
            }
            if method in NUMERIC and emitted
            else None,
            "contribution_mapping": "relation-contributions.jsonl"
            if method == "rldec" and emitted
            else "call-contributions.jsonl"
            if method in {"mo2om", "msextractor", "hierdec"} and emitted
            else "occurrences.csv"
            if method == "magnet" and emitted
            else None,
            "source_documents": source_mappings,
            "graph_mapping": graph_mapping,
            "unit_population": "entity-order-manifest.json",
        },
    )
    out(
        "transformation-manifest.json",
        "transformation",
        {
            "settings": SETTINGS,
            "input_bindings": p.raw.inputs,
            "analysis": p.raw.analysis,
            "input_context": p.raw.input,
            "implementation_sha256": identity["sha256"],
            "native_validator": identity["validator"],
            "method_input_files": list(ARTIFACTS[method]) if emitted else [],
        },
    )
    out("consumer-input-contract.json", "consumer", consumer(method, ids, emitted))
    out(
        "execution-record.json",
        "execution",
        {
            "command": "m2m_adapters.go_adapter",
            "method_execution": "NOT_RUN",
            "models": "NOT_RUN",
            "runtime": identity["runtime"],
            "timings": "SUBJECT_EXECUTION_LOG_OUTSIDE_SCIENTIFIC_PACKAGE",
        },
    )
    paths = list(COMMON) + (
        list(ARTIFACTS[method])
        if emitted
        else ["structured-failure.json"] + (["dcp-evidence-inventory.json"] if method == "data-centric" else [])
    )
    out("run-manifest.json", "run", package_manifest(subject, method, terminal, p.raw.inputs, identity, paths))
    return {"terminal": terminal, "observations": measured, "paths": sorted(paths), "failed_gates": failures}
