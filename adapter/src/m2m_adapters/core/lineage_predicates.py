"""Bounded scientific predicates for the authenticated failed-v1.1 transition.

Callers authenticate historical bytes and obtain an actual current FULL receipt
before supplying its independent observations here. These functions never grant
verification authority to a caller-authored observation dictionary.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import shutil
import tempfile
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast
from zipfile import ZipFile

import numpy as np
import numpy.typing as npt

from .profile import SCIENTIFIC_PROFILE_ID
from .serialization import canonical_json_bytes, read_parquet_matrix, update_digest_with_ndarray

_LEGACY_OCCURRENCE_FIELDS = frozenset(
    {"occurrence_id", "source", "target", "direction", "invocation_kind", "parser_fact_ids", "source_span"}
)
_NEW_OCCURRENCE_FIELDS = frozenset({"occurrence_ordinal", "source_axis_ordinal", "target_axis_ordinal"})
_RLDEC_STRUCTURAL_KINDS = frozenset(
    {"EXTENDS", "IMPLEMENTS", "FIELD_TYPE", "PARAMETER_TYPE", "RETURN_TYPE", "NESTED_TYPE", "GENERAL_TYPE_REFERENCE"}
)
_ADJACENCY_ADDITIONS = frozenset(
    {
        "diagonal_policy",
        "accepted_occurrence_count",
        "unique_directed_pair_count",
        "unique_undirected_nonself_pair_count",
        "repeated_occurrence_count",
        "self_occurrence_count",
        "unique_self_pair_count",
        "removed_diagonal_pair_count",
        "reciprocal_undirected_pair_count",
        "direction_collapse_count",
        "multiplicity_collapse_count",
        "axis_alias_collision_groups",
        "dotted_alias_policy",
        "dotted_alias_absent_canonical_ids",
    }
)
_OBSERVATION_FIELDS = (
    "parent_item_count",
    "current_item_count",
    "removed_item_count",
    "added_item_count",
    "changed_item_count",
    "parent_shape",
    "current_shape",
    "parent_logical_sha256",
    "current_logical_sha256",
    "parent_axis_sha256",
    "current_axis_sha256",
)


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(f"unexplained native lineage difference: {reason}")


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        _require(len(fields) == len(set(fields)), f"duplicate CSV columns: {path.name}")
        rows = list(reader)
    _require(all(None not in row and None not in row.values() for row in rows), f"malformed CSV: {path.name}")
    return rows


def _jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def _keyed(rows: list[dict[str, Any]], field: str) -> dict[str, dict[str, Any]]:
    keys = [str(row[field]) for row in rows]
    _require(len(keys) == len(set(keys)), f"duplicate native {field}")
    return dict(zip(keys, rows, strict=True))


def _axis_digest(ids: list[str]) -> str:
    return hashlib.sha256(b"M2M-CANONICAL-AXIS-V1\n" + canonical_json_bytes(ids)).hexdigest()


def _display_axis_digest(labels: list[str]) -> str:
    return hashlib.sha256(b"M2M-DISPLAY-LABEL-AXIS-V1\n" + canonical_json_bytes(labels)).hexdigest()


def _matrix_digest(array: npt.NDArray[np.float64], ids: list[str]) -> str:
    _require(array.dtype.str == "<f8", "matrix dtype must be little-endian float64")
    header = {"column_axis": ids, "dtype": "<f8", "order": "C", "row_axis": ids, "shape": list(array.shape)}
    digest = hashlib.sha256(b"M2M-TYPED-MATRIX-V1\n" + canonical_json_bytes(header))
    update_digest_with_ndarray(digest, np.ascontiguousarray(array))
    return digest.hexdigest()


def _array(path: Path) -> npt.NDArray[np.float64]:
    if path.suffix == ".npz":
        with ZipFile(path) as archive:
            _require(archive.namelist() == ["adjacency.npy"], "NPZ member inventory changed")
            with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as spool:
                with archive.open("adjacency.npy") as member:
                    shutil.copyfileobj(member, spool, length=1024 * 1024)
                spool.seek(0)
                array = np.load(spool, allow_pickle=False)
    else:
        array = np.load(path, allow_pickle=False, mmap_mode="r")
    _require(isinstance(array, np.ndarray) and array.dtype.str == "<f8", "native array dtype changed")
    _require(array.ndim == 2 and bool(np.isfinite(array).all()), "native array shape/finite-value contract changed")
    return cast(npt.NDArray[np.float64], array)


def logical_digest(path: Path) -> str:
    """Typed comparison that retains dtype, shape and associated ordered axes."""

    rows: list[str] | None
    columns: list[str] | None
    if path.suffix == ".parquet":
        array, rows, columns = read_parquet_matrix(path)
    elif path.suffix in {".npy", ".npz"}:
        array = _array(path)
        if path.suffix == ".npz":
            rows = [row["canonical_id"] for row in _csv(path.parent / "nodes.csv")]
            columns = list(rows)
        else:
            axis_path = path.parent / "class_names.json"
            rows = _json(axis_path) if axis_path.is_file() else None
            columns = rows if path.name == "class_calls.npy" else None
    else:
        raise ValueError(f"no typed native comparison for {path.suffix}")
    _require(bool(np.isfinite(array).all()), "non-finite logical matrix")
    digest = hashlib.sha256(
        b"M2M-NATIVE-LOGICAL-V1\n"
        + canonical_json_bytes({"dtype": array.dtype.str, "shape": list(array.shape), "rows": rows, "columns": columns})
    )
    update_digest_with_ndarray(digest, np.ascontiguousarray(array))
    return digest.hexdigest()


def _proof(predicate_id: str, *, details: Any, **values: Any) -> dict[str, Any]:
    _require(set(values) <= set(_OBSERVATION_FIELDS), "unknown predicate observation")
    return {
        "predicate_id": predicate_id,
        "evidence_sha256": hashlib.sha256(canonical_json_bytes(details)).hexdigest(),
        **{field: values.get(field) for field in _OBSERVATION_FIELDS},
    }


def _matrix_proof(method: str, parent: Path, current: Path, evidence: Mapping[str, Any]) -> dict[str, Any]:
    ids = list(evidence["ordered_canonical_ids"])
    if method == "msextractor":
        old, old_rows, old_columns = read_parquet_matrix(parent / "class_calls.parquet")
        new, new_rows, new_columns = read_parquet_matrix(current / "class_calls.parquet")
        _require(old_rows == old_columns == new_rows == new_columns, "owner-matrix displayed axes changed")
    else:
        old = _array(parent / "structural/class_calls.npy")
        new = _array(current / "structural/class_calls.npy")
        old_rows = _json(parent / "structural/class_names.json")
        new_rows = _json(current / "structural/class_names.json")
        _require(old_rows == new_rows, "HierDec TYPE row order changed")
    _require(
        _display_axis_digest(old_rows) == evidence["displayed_label_axis_sha256"],
        "TYPE labels differ from raw evidence",
    )
    _require(list(old.shape) == list(new.shape) == [len(ids), len(ids)], "TYPE universe or matrix shape changed")
    old_digest, new_digest = _matrix_digest(old, ids), _matrix_digest(new, ids)
    _require(
        old_digest == evidence["historical_broad"]["typed_matrix_sha256"],
        "parent matrix differs from raw broader calls",
    )
    _require(
        new_digest == evidence["current_method_call"]["typed_matrix_sha256"],
        "current matrix differs from raw METHOD_CALL",
    )
    _require(bool((old >= new).all()), "METHOD_CALL correction introduced a matrix value increase")
    old_count, new_count = int(old.sum()), int(new.sum())
    return _proof(
        "METHOD_CALL_ONLY_OWNER_COUNT_MATRIX",
        details={"historical": evidence["historical_broad"], "current": evidence["current_method_call"], "ids": ids},
        parent_item_count=old_count,
        current_item_count=new_count,
        removed_item_count=old_count - new_count,
        added_item_count=0,
        changed_item_count=int(np.count_nonzero(old != new)),
        parent_shape=list(old.shape),
        current_shape=list(new.shape),
        parent_logical_sha256=old_digest,
        current_logical_sha256=new_digest,
        parent_axis_sha256=_axis_digest(ids),
        current_axis_sha256=_axis_digest(ids),
    )


def _magnet_proofs(parent: Path, current: Path, evidence: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    old_nodes, new_nodes = _csv(parent / "nodes.csv"), _csv(current / "nodes.csv")
    old_by_id, new_by_id = _keyed(old_nodes, "canonical_id"), _keyed(new_nodes, "canonical_id")
    old_ids, ids = list(old_by_id), list(new_by_id)
    _require(
        ids == evidence["ordered_canonical_ids"] == sorted(ids, key=str.encode), "MAGNET canonical-ID order changed"
    )
    excluded = set(evidence["excluded_canonical_ids"])
    _require(
        set(old_ids) == set(ids) | excluded and not (set(ids) & excluded),
        "MAGNET node delta is not exactly pseudo-initializers",
    )
    _require(
        all(row == old_by_id[identifier] for identifier, row in new_by_id.items()),
        "retained MAGNET node metadata changed",
    )
    common = {
        "parent_item_count": len(old_ids),
        "current_item_count": len(ids),
        "removed_item_count": len(excluded),
        "added_item_count": 0,
        "parent_axis_sha256": _axis_digest(old_ids),
        "current_axis_sha256": _axis_digest(ids),
    }
    result: dict[str, dict[str, Any]] = {}
    result["MAGNET_CANONICAL_NODE_SUBSET_AND_ORDER"] = _proof(
        "MAGNET_CANONICAL_NODE_SUBSET_AND_ORDER", details={"parent": old_nodes, "current": new_nodes}, **common
    )
    old_documents = _keyed(_jsonl(parent / "method-documents.jsonl"), "canonical_id")
    new_documents = _keyed(_jsonl(current / "method-documents.jsonl"), "canonical_id")
    _require(list(old_documents) == old_ids and list(new_documents) == ids, "MAGNET document/node order differs")
    _require(
        all(row == old_documents[identifier] for identifier, row in new_documents.items()),
        "retained MAGNET document content changed",
    )
    result["MAGNET_RETAINED_DOCUMENT_CONTENT_AND_ORDER"] = _proof(
        "MAGNET_RETAINED_DOCUMENT_CONTENT_AND_ORDER",
        details={"parent": list(old_documents.values()), "current": list(new_documents.values())},
        **common,
    )
    old_occurrences, new_occurrences = _csv(parent / "occurrences.csv"), _csv(current / "occurrences.csv")
    _require(all(set(row) == _LEGACY_OCCURRENCE_FIELDS for row in old_occurrences), "parent occurrence fields changed")
    _require(
        all(set(row) == _LEGACY_OCCURRENCE_FIELDS | _NEW_OCCURRENCE_FIELDS for row in new_occurrences),
        "current occurrence fields changed",
    )
    old_occurrences_by_id = _keyed(old_occurrences, "occurrence_id")
    new_occurrences_by_id = _keyed(new_occurrences, "occurrence_id")
    admitted = set(ids)
    retained = {
        key: row
        for key, row in old_occurrences_by_id.items()
        if row["source"] in admitted and row["target"] in admitted
    }
    _require(
        set(new_occurrences_by_id) == set(retained), "MAGNET occurrence delta added facts or removed eligible facts"
    )
    ordinal_by_id = {identifier: ordinal for ordinal, identifier in enumerate(ids)}
    for ordinal, row in enumerate(new_occurrences):
        _require(
            {key: row[key] for key in _LEGACY_OCCURRENCE_FIELDS} == retained[row["occurrence_id"]],
            "retained occurrence fact/endpoints/span changed",
        )
        _require(
            (row["occurrence_ordinal"], row["source_axis_ordinal"], row["target_axis_ordinal"])
            == (str(ordinal), str(ordinal_by_id[row["source"]]), str(ordinal_by_id[row["target"]])),
            "MAGNET occurrence ordinal/axis mapping changed",
        )
    _require(new_occurrences == evidence["occurrences"], "MAGNET occurrence bytes differ from the verified receipt")
    removed = len(old_occurrences) - len(new_occurrences)
    _require(removed == evidence["counts"]["endpoint_excluded_occurrences"], "MAGNET endpoint exclusion count changed")
    result["MAGNET_RAW_FACT_OCCURRENCE_RECONCILIATION"] = _proof(
        "MAGNET_RAW_FACT_OCCURRENCE_RECONCILIATION",
        details={"parent": old_occurrences, "current": new_occurrences, "excluded": sorted(excluded)},
        parent_item_count=len(old_occurrences),
        current_item_count=len(new_occurrences),
        removed_item_count=removed,
        added_item_count=0,
        parent_axis_sha256=_axis_digest(old_ids),
        current_axis_sha256=_axis_digest(ids),
    )
    old_adjacency, new_adjacency = _array(parent / "adjacency.npz"), _array(current / "adjacency.npz")
    _require(old_adjacency.shape == (len(old_ids), len(old_ids)), "parent graph/node shape changed")
    _require(new_adjacency.shape == (len(ids), len(ids)), "current graph/node shape changed")
    old_position = {identifier: ordinal for ordinal, identifier in enumerate(old_ids)}
    positions = [old_position[identifier] for identifier in ids]
    removed_diagonal = 0
    for ordinal, position in enumerate(positions):
        expected = np.array(old_adjacency[position, positions], copy=True)
        removed_diagonal += int(expected[ordinal] != 0)
        expected[ordinal] = 0
        _require(
            bool(np.array_equal(expected, new_adjacency[ordinal])),
            "MAGNET topology is not the eligible induced graph with zero diagonal",
        )
    _require(removed_diagonal == evidence["counts"]["removed_diagonal_pair_count"], "self-pair removal count changed")
    result["MAGNET_BINARY_SYMMETRIC_ZERO_DIAGONAL_TOPOLOGY"] = _proof(
        "MAGNET_BINARY_SYMMETRIC_ZERO_DIAGONAL_TOPOLOGY",
        details={"excluded": sorted(excluded), "removed_diagonal": removed_diagonal, "counts": evidence["counts"]},
        parent_item_count=int(np.count_nonzero(old_adjacency)),
        current_item_count=int(np.count_nonzero(new_adjacency)),
        removed_item_count=int(np.count_nonzero(old_adjacency) - np.count_nonzero(new_adjacency)),
        added_item_count=0,
        changed_item_count=removed_diagonal,
        parent_shape=list(old_adjacency.shape),
        current_shape=list(new_adjacency.shape),
        parent_logical_sha256=_matrix_digest(old_adjacency, old_ids),
        current_logical_sha256=_matrix_digest(new_adjacency, ids),
        parent_axis_sha256=_axis_digest(old_ids),
        current_axis_sha256=_axis_digest(ids),
    )
    old_contract, new_contract = (
        _json(parent / "adapted-runner-contract.json"),
        _json(current / "adapted-runner-contract.json"),
    )
    _require(
        old_contract["schema_version"] == "magnet-parser-frdg-runner-contract-v1",
        "parent MAGNET runner version changed",
    )
    expected_contract = copy.deepcopy(old_contract)
    expected_contract["schema_version"] = "magnet-parser-frdg-runner-contract-v3"
    expected_contract["scientific_profile_id"] = SCIENTIFIC_PROFILE_ID
    expected_contract["adjacency_contract"].update(shape=[len(ids), len(ids)], self_occurrence_diagonal_retained=False)
    expected_contract["adjacency_contract"].update(
        {key: new_contract["adjacency_contract"][key] for key in _ADJACENCY_ADDITIONS}
    )
    expected_contract["document_contract"].update(
        document_count=len(ids), empty_document_count=sum(not row["document"] for row in new_documents.values())
    )
    _require(expected_contract == new_contract, "unaffected MAGNET runner responsibility/contract field changed")
    result["MAGNET_V3_RUNNER_CONTRACT_EXACT_DELTA"] = _proof(
        "MAGNET_V3_RUNNER_CONTRACT_EXACT_DELTA", details={"parent": old_contract, "current": new_contract}, **common
    )
    return result


def _dcp_proof(parent: Path, current: Path, evidence: Mapping[str, Any]) -> dict[str, Any]:
    old, new = _json(parent / "data.json"), _json(current / "data.json")
    _require(new == evidence["tables"], "DCP values differ from independently verified explicit annotations")
    _require(set(old) == set(new), "DCP table names changed outside the ordering correction")
    changed = sum(left != right for left, right in zip(old, new, strict=True))
    for table, value in new.items():
        original = old[table]
        _require(set(original) == set(value) == {"columns", "foreignKeys", "primaryKey"}, "DCP native fields changed")
        _require(original["primaryKey"] == value["primaryKey"], "DCP primary-key values or component order changed")
        for field in ("columns", "foreignKeys"):
            _require(Counter(original[field]) == Counter(value[field]), f"DCP inferred or removed {field} values")
            changed += sum(left != right for left, right in zip(original[field], value[field], strict=True))
    return _proof(
        "DCP_EXACT_EXPLICIT_ORM_DOCUMENT_RECONSTRUCTION",
        details={"old_table_order": list(old), "new_table_order": list(new), "old": old, "new": new},
        parent_item_count=len(old),
        current_item_count=len(new),
        removed_item_count=0,
        added_item_count=0,
        changed_item_count=changed,
    )


def prove_native_repairs(
    *, method: str, parent_root: Path, current_root: Path, evidence: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """Prove the whole coupled method transition before classifying any artifact."""

    if method == "rldec":
        witnesses = evidence.get("invalid_witness")
        _require(
            evidence["terminal"] == "INVALID_PARSER_PACKAGE"
            and isinstance(witnesses, list)
            and len(witnesses) == 1
            and isinstance(witnesses[0], dict),
            "RLDec failure lacks its reproduced exact witness",
        )
        witness = cast(list[dict[str, Any]], witnesses)[0]
        target_first = witness.get("expected_kind") == "TYPE" and witness.get("endpoint_id") == witness.get("target_id")
        source_first = witness.get("expected_kind") is None and witness.get("endpoint_id") == witness.get("source_id")
        _require(
            witness.get("resolution_status") == "RESOLVED_LOCAL"
            and "expected_kind" in witness
            and "observed_kind" in witness
            and (target_first or source_first)
            and witness.get("observed_kind") is None
            and witness.get("reason_code") == "CANONICAL_ENDPOINT_ABSENT"
            and witness.get("parser_family") == "java_extension.structural_relations"
            and witness.get("fact_kind") in _RLDEC_STRUCTURAL_KINDS
            and bool(witness.get("source_document"))
            and bool(witness.get("source_file"))
            and bool(witness.get("source_pointer")),
            "RLDec failure is not the pinned dangling structural TYPE-target defect",
        )
        _require(
            all(
                isinstance(witness.get(field), str) and witness[field]
                for field in ("fact_id", "source_id", "target_id")
            ),
            "RLDec invalid witness lacks exact endpoints",
        )
        target_evidence = evidence.get("structural_target_evidence")
        _require(
            isinstance(target_evidence, Mapping)
            and target_evidence.get("expected_kind") == "TYPE"
            and type(target_evidence.get("canonical_target_count")) is int
            and target_evidence.get("canonical_target_count") == 0
            and all(
                target_evidence.get(field) == witness.get(field)
                for field in (
                    "fact_id",
                    "fact_kind",
                    "source_id",
                    "target_id",
                    "parser_family",
                    "source_document",
                    "source_file",
                    "source_pointer",
                    "source_span",
                    "resolution_status",
                )
            ),
            "RLDec failure lacks independently reconstructed same-fact dangling TYPE-target evidence",
        )
        return {
            "RLDEC_EXACT_CONSUMED_REFERENCE_FAILURE": _proof(
                "RLDEC_EXACT_CONSUMED_REFERENCE_FAILURE",
                details={"first_invalid_witness": witness, "structural_target_evidence": target_evidence},
                parent_item_count=1,
                current_item_count=0,
                removed_item_count=1,
                added_item_count=0,
            )
        }
    if method in {"msextractor", "hierdec"}:
        proof = _matrix_proof(method, parent_root, current_root, evidence)
        return {str(proof["predicate_id"]): proof}
    if method == "magnet":
        return _magnet_proofs(parent_root, current_root, evidence)
    if method == "data-centric" and evidence["terminal"] == "EMITTED_EXPLICIT_ADAPTED_INPUT":
        proof = _dcp_proof(parent_root, current_root, evidence)
        return {str(proof["predicate_id"]): proof}
    return {}
