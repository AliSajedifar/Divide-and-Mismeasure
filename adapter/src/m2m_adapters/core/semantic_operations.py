"""Independent V3 operation provenance policy.

This literal policy describes the permitted transformations. It does not import
or invoke an Adapter, and raw-fact verification precedes its application.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

_OPERATIONS: dict[str, list[dict[str, Any]]] = {
    "rldec": [
        {
            "operation_id": "RLDEC-TFIDF-001",
            "kind": "LEXICAL_MATRIX",
            "input_families": ["entities", "lexical_facts"],
            "rule": "raw TF, smoothed IDF, row L2 normalization, bytewise vocabulary",
            "output": "class_tfidf.parquet",
        },
        {
            "operation_id": "RLDEC-INTERACTIONS-001",
            "kind": "LOCAL_RELATION_AGGREGATION",
            "input_families": ["invocation_sites", "relations", "structural_relations"],
            "rule": "directed multiplicity for METHOD_CALL plus the seven frozen structural kinds; RESOLVED_LOCAL only",
            "output": "class_interactions.parquet",
        },
        {
            "operation_id": "RLDEC-SIMILARITY-001",
            "kind": "SEMANTIC_SIMILARITY",
            "input_families": ["class_tfidf.parquet"],
            "rule": "remove df > floor(N/2) columns after normalization, do not renormalize, then T*T^T",
            "output": "class_word_count.parquet",
        },
    ],
    "mo2om": [
        {
            "operation_id": "MO2OM-SOURCE-001",
            "kind": "SOURCE_TRANSFORMATION",
            "input_families": ["source_files"],
            "rule": "deterministic path order and versioned lexical package-declaration-line removal",
            "output": "OneFileSource.java",
        },
        {
            "operation_id": "MO2OM-COLLISION-001",
            "kind": "COLLISION_ACCOUNTING",
            "input_families": ["entities", "java_types"],
            "rule": "group pinned-loader-admitted class/interface simple-name aliases without renaming",
            "output": "native-alias-collision-ledger.json",
        },
    ],
    "msextractor": [
        {
            "operation_id": "MSEX-CALLS-001",
            "kind": "LOCAL_CALL_MATRIX",
            "input_families": ["invocation_sites", "relations", "executables", "entities"],
            "rule": "directed explicit RESOLVED_LOCAL METHOD_CALL carrier multiplicity projected to owning types",
            "output": "class_calls.parquet",
        },
        {
            "operation_id": "MSEX-TFIDF-001",
            "kind": "LEXICAL_MATRIX",
            "input_families": ["entities", "lexical_facts"],
            "rule": "raw TF, smoothed IDF, row L2 normalization, authoritative class order",
            "output": "class_tfidf.parquet",
        },
    ],
    "hierdec": [
        {
            "operation_id": "HIERDEC-CALLS-001",
            "kind": "STATIC_LOCAL_CALL_MATRIX",
            "input_families": ["invocation_sites", "relations", "executables", "entities"],
            "rule": "directed explicit RESOLVED_LOCAL METHOD_CALL carrier multiplicity; little-endian C-order float64",
            "output": "structural/class_calls.npy",
        },
        {
            "operation_id": "HIERDEC-TFIDF-001",
            "kind": "STATIC_LEXICAL_MATRIX",
            "input_families": ["entities", "lexical_facts"],
            "rule": "raw TF, smoothed IDF, row L2; little-endian C-order float64",
            "output": "semantic/class_tfidf.npy",
        },
        {
            "operation_id": "HIERDEC-ATOMS-001",
            "kind": "IDENTITY_ALIGNMENT",
            "input_families": ["entities"],
            "rule": "one byte-consistent authoritative alias list for both modalities and clustering.atoms",
            "output": "hierdec-input.json",
        },
    ],
    "magnet": [
        {
            "operation_id": "MAGNET-NODES-001",
            "kind": "EXECUTABLE_NODE_PROJECTION",
            "input_families": ["entities", "executables", "declarations"],
            "rule": "canonical executable identity/order with explicit metadata and no KDM projection",
            "output": "nodes.csv",
        },
        {
            "operation_id": "MAGNET-OCCURRENCES-001",
            "kind": "LOCAL_INVOCATION_LEDGER",
            "input_families": ["invocation_sites", "relations", "invocation_details"],
            "rule": "explicit RESOLVED_LOCAL method/constructor occurrences between admitted executable nodes",
            "output": "occurrences.csv",
        },
        {
            "operation_id": "MAGNET-ADJACENCY-001",
            "kind": "BINARY_SYMMETRIC_COLLAPSE",
            "input_families": ["occurrences.csv"],
            "rule": "directed multiplicity collapses to binary symmetric zero-diagonal adjacency; self "
            "occurrences remain only in occurrences.csv",
            "output": "adjacency.npz",
        },
        {
            "operation_id": "MAGNET-DOCUMENTS-001",
            "kind": "EVIDENCE_DOCUMENT_ASSEMBLY",
            "input_families": ["executables", "lexical_facts", "comment_facts"],
            "rule": "LF-join explicit Parser source slices/facts in governed order; no semantic reparse",
            "output": "method-documents.jsonl",
        },
    ],
    "data-centric-failure": [
        {
            "operation_id": "DCP-EVIDENCE-GATE-001",
            "kind": "FULL_EXPLICIT_ORM_EVIDENCE_GATE",
            "input_families": ["annotation_facts", "entities", "fields"],
            "rule": "inventory every exact JPA gate before deterministic terminal selection",
            "output": "structured-failure.json",
        }
    ],
    "data-centric": [
        {
            "operation_id": "DCP-EVIDENCE-GATE-001",
            "kind": "FULL_EXPLICIT_ORM_EVIDENCE_GATE",
            "input_families": ["annotation_facts", "entities", "fields"],
            "rule": "inventory every exact JPA gate before deterministic terminal selection",
            "output": "dcp-evidence-inventory.json",
        },
        {
            "operation_id": "DCP-ORM-001",
            "kind": "EXPLICIT_ORM_PROJECTION",
            "input_families": ["annotation_facts", "entities", "fields"],
            "rule": "exact resolved javax/jakarta ORM identities; explicit names only; complete fail-closed gate",
            "output": "data.json",
        },
        {
            "operation_id": "DCP-SOURCE-001",
            "kind": "GOVERNED_SOURCE_MATERIALIZATION",
            "input_families": ["source_files", "source_roots", "scope_decisions"],
            "rule": "byte-preserving admitted production files",
            "output": "governed-source-view",
        },
    ],
    "monoembed": [
        {
            "operation_id": "MONOEMBED-TYPE-001",
            "kind": "DOCUMENT_PROJECTION",
            "input_families": ["entities", "source_files"],
            "rule": "exact qualified name and exact nonempty type declaration slice",
            "output": "analysis/{subject_id}/typeData.json",
        }
    ],
}


def verify_operation_policy(root: Path, manifest: Mapping[str, Any]) -> None:
    from .semantic_verification import _fail, _load_object

    method = str(manifest["method"])
    terminal = str(manifest["terminal"])
    emitted = terminal == "EMITTED_EXPLICIT_ADAPTED_INPUT"
    if emitted:
        expected = [dict(row) for row in _OPERATIONS[method]]
    elif method == "data-centric" and terminal in {"UNSUPPORTED_MANDATORY_EVIDENCE", "NON_BIJECTIVE_ENTITY_MAPPING"}:
        expected = [dict(row) for row in _OPERATIONS["data-centric-failure"]]
    else:
        expected = []
    if method == "monoembed":
        for row in expected:
            row["output"] = str(row["output"]).format(subject_id=manifest["subject"]["subject_id"])
    expected.sort(key=lambda row: str(row["operation_id"]).encode("utf8"))
    observed = _load_object(root, "transformation-manifest.json")
    if observed["operations"] != expected:
        _fail("transformation operation inventory, ordering or policy contradicts the independent method contract")
    expected_materialization = "GOVERNED" if emitted and method in {"mo2om", "data-centric"} else "NOT_USED"
    if observed["source_materialization"] != expected_materialization:
        _fail("source materialization policy contradicts the independently verified terminal")
    if observed["method_native_preprocessing"] != "RUNNER_PERMITTED":
        _fail("native preprocessing policy contradicts the registered runner boundary")
    if observed["semantic_reparse"] != "PROHIBITED_NOT_PERFORMED":
        _fail("semantic reparse is prohibited by the independent operation policy")
    allowed = {row["operation_id"] for row in expected}
    mappings = _load_object(root, "parser-native-mapping-ledger.json")["entries"]
    for row in mappings:
        if any(identifier not in allowed for identifier in row.get("transformation_ids", [])):
            _fail("mapping references an operation outside the verified method operation inventory")
