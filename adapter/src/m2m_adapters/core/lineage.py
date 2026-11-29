"""Historical and current campaign lineage without contract reinterpretation.

The v1/v2 helpers in this module exist solely to replay the immutable historical
packages under their original archival contract.  New campaigns use the v3
helpers and are deliberately rooted in a separately supplied historical store.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import numpy as np

from .contracts import EXPORT_GATE, PARSER_GATE, PROFILE_ID
from .custody import EXPECTED_MONOLITHS, EXPORT_ID
from .governance import relative_artifact_path, validate_document
from .profile import (
    ADAPTER_SEMANTIC_VERSION,
    CAMPAIGN_LINEAGE_CONTRACT,
    RUN_LINEAGE_CONTRACT,
    scientific_profile_sha256,
)
from .profile import (
    SCIENTIFIC_PROFILE_ID as _SCIENTIFIC_PROFILE_ID,
)
from .publication import VerificationReceipt
from .requirements import (
    ACTIVE_METHOD_ORDER,
)
from .serialization import (
    canonical_json_bytes,
    read_adjacency_npz,
    read_parquet_matrix,
    update_digest_with_ndarray,
    utf8_sort_key,
)

BASELINE_CAMPAIGN_ID = "4521789f00726404387819c6aa268fe5149d26d1ddda2bb653702a8b335d2d23"
BASELINE_VERSION = "v1.0.2"
NEW_VERSION = "v1.1.0"
PARENT_CAMPAIGN_ID = "cce40276370624f525c6148d045a8e2959a8dff13a76b77536b77296527e1be3"
CURRENT_ADAPTER_VERSION = ADAPTER_SEMANTIC_VERSION
SCIENTIFIC_PROFILE_ID = _SCIENTIFIC_PROFILE_ID
AUTHORITY_STATUS = "NON_AUTHORITATIVE_PARSER_V1_PREINTEGRATION"
FAILED_PARENT_READINESS_STATUS = "FAILED_INDEPENDENT_ADAPTER_READINESS_AUDIT"
BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256 = "f854914469aac6d97bfbb679608ddc50dcf7dc787ea127c1ff830c6a427109aa"

# These files explain a scientific payload or terminal, but are not themselves
# consumed as method-native input. Their v2 bytes are expected to change.
_NON_NATIVE_SCIENTIFIC_SIDECARS = {
    "dcp-evidence-inventory.json",
    "source-transformation-evidence.json",
    "structured-failure.json",
}
_INTENDED_CELL = ("mo2om", "foodfrenzy")
_EMITTED_TERMINALS = frozenset({"EMITTED_VALIDATED_INPUT", "EMITTED_EXPLICIT_ADAPTED_INPUT"})
_EXPECTED_PAIRS = tuple((method, subject_id) for subject_id in EXPECTED_MONOLITHS for method in ACTIVE_METHOD_ORDER)
_PARSER_V1_FAIL_CLOSED_CELLS = frozenset(("rldec", subject_id) for subject_id in EXPECTED_MONOLITHS)
DIFFERENCE_CLASSIFICATIONS = (
    "EXPECTED_REPAIR_CHANGE",
    "GOVERNANCE_ONLY_CHANGE",
    "NATIVE_ARTIFACT_CORRECTION",
    "PARSER_V1_FAIL_CLOSED",
    "UNEXPECTED_DIFFERENCE",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _logical_digest(path: Path) -> str:
    digest = hashlib.sha256()
    if path.suffix == ".parquet":
        matrix, rows, columns = read_parquet_matrix(path)
        array = np.asarray(matrix, dtype="<f8", order="C")
        digest.update(
            canonical_json_bytes(
                {
                    "columns": columns,
                    "dtype": "<f8",
                    "rows": rows,
                    "shape": list(array.shape),
                }
            )
        )
        update_digest_with_ndarray(digest, array)
        return digest.hexdigest()
    if path.suffix == ".npz":
        array = np.asarray(read_adjacency_npz(path), dtype="<f8", order="C")
        digest.update(canonical_json_bytes({"dtype": "<f8", "shape": list(array.shape)}))
        update_digest_with_ndarray(digest, array)
        return digest.hexdigest()
    raise ValueError(f"no logical comparison profile for {path.name}")


def _native_paths(cell: Mapping[str, Any]) -> tuple[str, ...]:
    paths = {
        relative_artifact_path(str(path))
        for path in cell["artifacts"]
        if Path(str(path)).name not in _NON_NATIVE_SCIENTIFIC_SIDECARS
    }
    return tuple(sorted(paths, key=utf8_sort_key))


def _cell_root(output_root: Path, cell: Mapping[str, Any]) -> Path:
    return output_root / "runs" / str(cell["method"]) / str(cell["subject_id"]) / str(cell["run_id"])


def _compare_artifact(
    *,
    relative: str,
    baseline_root: Path,
    new_root: Path,
    intended_change: bool,
) -> dict[str, Any]:
    old_path = baseline_root / Path(*relative.split("/"))
    new_path = new_root / Path(*relative.split("/"))
    for path in (old_path, new_path):
        if path.exists() and (not path.is_file() or path.is_symlink()):
            raise ValueError(f"native lineage artifact must be a regular non-linked file: {path}")
    old_sha = _sha256_file(old_path) if old_path.is_file() else None
    new_sha = _sha256_file(new_path) if new_path.is_file() else None
    if old_sha is None and new_sha is None:
        comparison = "ABSENT_BOTH"
    elif old_sha == new_sha:
        comparison = "BYTE_IDENTICAL"
    elif old_sha is not None and new_sha is not None and old_path.suffix in {".parquet", ".npz"}:
        comparison = (
            "LOGICALLY_IDENTICAL"
            if _logical_digest(old_path) == _logical_digest(new_path)
            else "INTENDED_COMPATIBILITY_CHANGE"
            if intended_change
            else "UNEXPECTED_DIFFERENCE"
        )
    elif intended_change:
        comparison = "INTENDED_COMPATIBILITY_CHANGE"
    else:
        comparison = "UNEXPECTED_DIFFERENCE"
    return {
        "path": relative,
        "baseline_sha256": old_sha,
        "new_sha256": new_sha,
        "comparison": comparison,
    }


def _expected_pairs() -> tuple[tuple[str, str], ...]:
    # Never derive historical interpretation from the mutable current registry.
    return _EXPECTED_PAIRS


def _validate_exact_cells(cells: Sequence[Mapping[str, Any]], *, label: str) -> tuple[tuple[str, str], ...]:
    pairs = tuple((str(cell.get("method")), str(cell.get("subject_id"))) for cell in cells)
    if len(cells) != 35 or pairs != _expected_pairs() or len(set(pairs)) != 35:
        raise ValueError(f"{label} must contain the exact ordered 7x5 logical cells without duplicates")
    run_ids = [str(cell.get("run_id")) for cell in cells]
    if len(set(run_ids)) != 35:
        raise ValueError(f"{label} run IDs must be unique")
    return pairs


def _validate_artifact_comparisons(cell: Mapping[str, Any]) -> None:
    artifacts = cell.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise ValueError("run lineage cell must contain at least one artifact comparison")
    paths = [str(record.get("path")) for record in artifacts]
    if len(paths) != len(set(paths)):
        raise ValueError("run lineage artifact paths must be unique within a cell")
    comparisons: set[str] = set()
    for record in artifacts:
        comparison = str(record.get("comparison"))
        comparisons.add(comparison)
        old_sha = record.get("baseline_sha256")
        new_sha = record.get("new_sha256")
        if comparison == "ABSENT_BOTH" and (old_sha is not None or new_sha is not None):
            raise ValueError("ABSENT_BOTH requires null baseline and new digests")
        if comparison == "BYTE_IDENTICAL" and (old_sha is None or new_sha is None or old_sha != new_sha):
            raise ValueError("BYTE_IDENTICAL requires equal non-null baseline and new digests")
        if comparison == "LOGICALLY_IDENTICAL" and (old_sha is None or new_sha is None or old_sha == new_sha):
            raise ValueError("LOGICALLY_IDENTICAL requires distinct non-null raw digests")
        if comparison == "INTENDED_COMPATIBILITY_CHANGE" and (
            (old_sha is None and new_sha is None) or old_sha == new_sha
        ):
            raise ValueError("INTENDED_COMPATIBILITY_CHANGE requires an actual raw artifact difference")
        if comparison == "UNEXPECTED_DIFFERENCE":
            raise ValueError("UNEXPECTED_DIFFERENCE is not publishable")
    status = cell.get("comparison_status")
    key = (str(cell.get("method")), str(cell.get("subject_id")))
    if status == "INTENDED_COMPATIBILITY_CHANGE":
        if key != _INTENDED_CELL or "INTENDED_COMPATIBILITY_CHANGE" not in comparisons:
            raise ValueError(
                "intended compatibility status is permitted only for a genuinely changed FoodFrenzy/Mo2oM cell"
            )
    elif status == "ALL_NATIVE_ARTIFACTS_EQUIVALENT":
        if "INTENDED_COMPATIBILITY_CHANGE" in comparisons or "UNEXPECTED_DIFFERENCE" in comparisons:
            raise ValueError("equivalent lineage status contradicts its artifact comparisons")
    else:
        raise ValueError(f"unpublishable run lineage comparison status: {status!r}")


def build_legacy_run_lineage(
    *,
    campaign_id: str,
    parent_summary: Mapping[str, Any],
    new_cells: Sequence[Mapping[str, Any]],
    output_root: Path,
) -> dict[str, Any]:
    """Map all 35 logical cells and compare only method-native artifacts."""

    if parent_summary.get("campaign_id") != BASELINE_CAMPAIGN_ID:
        raise ValueError("run lineage parent is not the preserved v1.0.2 campaign")
    old_cells = cast(list[Mapping[str, Any]], parent_summary.get("cells", []))
    old_pairs = _validate_exact_cells(old_cells, label="baseline campaign")
    new_pairs = _validate_exact_cells(new_cells, label="new campaign")
    if old_pairs != new_pairs:
        raise ValueError("run lineage requires the same exact 35 logical cells in baseline and new campaigns")
    old_by_cell = {(str(cell["method"]), str(cell["subject_id"])): cell for cell in old_cells}
    new_by_cell = {(str(cell["method"]), str(cell["subject_id"])): cell for cell in new_cells}

    lineage_cells: list[dict[str, Any]] = []
    for key in new_pairs:
        old_cell = old_by_cell[key]
        new_cell = new_by_cell[key]
        intended = key == _INTENDED_CELL and str(new_cell["terminal"]) in _EMITTED_TERMINALS
        native_paths = sorted(set(_native_paths(old_cell)) | set(_native_paths(new_cell)), key=utf8_sort_key)
        if str(new_cell["terminal"]) in _EMITTED_TERMINALS and not _native_paths(new_cell):
            raise ValueError(f"emitted lineage cell declares no method-native artifact: {key[0]}/{key[1]}")
        artifacts = [
            _compare_artifact(
                relative=relative,
                baseline_root=_cell_root(output_root, old_cell),
                new_root=_cell_root(output_root, new_cell),
                intended_change=intended,
            )
            for relative in native_paths
        ]
        if not artifacts:
            artifacts = [
                {
                    "path": "NO_NATIVE_ARTIFACT",
                    "baseline_sha256": None,
                    "new_sha256": None,
                    "comparison": "ABSENT_BOTH",
                }
            ]
        comparisons = {str(record["comparison"]) for record in artifacts}
        if "UNEXPECTED_DIFFERENCE" in comparisons:
            status = "UNEXPECTED_DIFFERENCE"
            reason = "At least one unaffected native artifact differs outside the permitted logical profiles."
        elif intended and "INTENDED_COMPATIBILITY_CHANGE" in comparisons:
            status = "INTENDED_COMPATIBILITY_CHANGE"
            reason = (
                "FoodFrenzy x Mo2oM is the sole authorized native-payload change: V2 narrowly removes its indented "
                "package declaration before the pinned loader boundary."
            )
        else:
            status = "ALL_NATIVE_ARTIFACTS_EQUIVALENT"
            reason = "All method-native artifacts are byte-identical, logically identical, or absent in both runs."
        lineage_cell = {
            "method": key[0],
            "subject_id": key[1],
            "old_run_id": str(old_cell["run_id"]),
            "new_run_id": str(new_cell["run_id"]),
            "comparison_status": status,
            "reason": reason,
            "artifacts": artifacts,
        }
        if status != "UNEXPECTED_DIFFERENCE":
            _validate_artifact_comparisons(lineage_cell)
        lineage_cells.append(lineage_cell)

    document = {
        "schema_version": "m2m-run-lineage-v1",
        "campaign_id": campaign_id,
        "parent_campaign_id": BASELINE_CAMPAIGN_ID,
        "cells": lineage_cells,
    }
    unexpected = [cell for cell in lineage_cells if cell["comparison_status"] == "UNEXPECTED_DIFFERENCE"]
    if unexpected:
        keys = ", ".join(f"{cell['method']}/{cell['subject_id']}" for cell in unexpected)
        raise ValueError(f"unexpected native-artifact differences block campaign publication: {keys}")
    validate_document(document, "run-lineage.schema.json", scientific=True)
    return document


def build_legacy_campaign_lineage(*, campaign_id: str, parser_root: Path, catalog: Mapping[str, Any]) -> dict[str, Any]:
    """Bind the rerun to the preserved campaign and unchanged Parser export."""

    if catalog.get("export_id") != EXPORT_ID:
        raise ValueError("active Parser catalog export_id differs from the pinned validated export")
    new_parser_sha = _sha256_file(parser_root / "checksums.sha256")
    if new_parser_sha != BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256:
        raise ValueError("active Parser checksum-manifest bytes differ from the recorded v1.0.2 baseline anchor")
    document = {
        "schema_version": "m2m-campaign-lineage-v1",
        "campaign_id": campaign_id,
        "parent_campaign_id": BASELINE_CAMPAIGN_ID,
        "baseline_version": BASELINE_VERSION,
        "new_version": NEW_VERSION,
        "reason_for_rerun": (
            "Correct scientifically ambiguous coverage/loss metadata and apply the narrow Mo2oM V2 package-"
            "declaration compatibility fix without changing the frozen Parser export."
        ),
        "schema_changes": [
            {
                "artifact": "run-manifest.json",
                "baseline_schema_version": "m2m-run-manifest-v1",
                "new_schema_version": "m2m-run-manifest-v2",
                "reason": "Separate projection loss, native-condition gap, Adapter coverage, and native parity.",
            },
            {
                "artifact": "adapter-loss-ledger.json",
                "baseline_schema_version": "m2m-adapter-loss-ledger-v1",
                "new_schema_version": "m2m-adapter-loss-ledger-v2",
                "reason": "Require an explicit scientific loss scope for every row.",
            },
            {
                "artifact": "coverage-summary.json",
                "baseline_schema_version": "m2m-coverage-summary-v1",
                "new_schema_version": "m2m-coverage-summary-v2",
                "reason": "Replace native-coverage terminology with exact Adapter-universe counts and parity fields.",
            },
            {
                "artifact": "campaign-summary.json",
                "baseline_schema_version": "m2m-campaign-summary-v1",
                "new_schema_version": "m2m-campaign-summary-v2",
                "reason": "Publish corrected per-cell semantics and operational duration separately.",
            },
            {
                "artifact": "source-transformation-evidence.json",
                "baseline_schema_version": "m2m-source-transformation-evidence-v1",
                "new_schema_version": "m2m-source-transformation-evidence-v2",
                "reason": "Record every narrowly removed package declaration with exact per-line evidence.",
            },
        ],
        "compatibility_changes": [
            {
                "adapter_id": "MO2OM-ADAPTER-V1",
                "change_classification": "COMPATIBILITY_FIX",
                "baseline_treatment_id": "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V1",
                "new_treatment_id": "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2",
                "reason": (
                    "Recognize a syntactically shaped package declaration after optional horizontal whitespace "
                    "while excluding comments, literals, and package-like identifiers."
                ),
            }
        ],
        "parser_export": {
            "export_id": str(catalog["export_id"]),
            "profile_id": PROFILE_ID,
            "parser_gate": PARSER_GATE,
            "export_gate": EXPORT_GATE,
            "baseline_sha256": BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256,
            "new_sha256": new_parser_sha,
            "unchanged": True,
        },
    }
    validate_document(document, "campaign-lineage.schema.json", scientific=True)
    return document


def load_legacy_parent_campaign(output_root: Path) -> dict[str, Any]:
    path = output_root / "campaigns" / BASELINE_CAMPAIGN_ID / "campaign-summary.json"
    if not path.is_file():
        raise FileNotFoundError(f"preserved v1.0.2 parent campaign is required for lineage: {path}")
    from .historical import authenticate_historical_campaign

    document = authenticate_historical_campaign(output_root, BASELINE_CAMPAIGN_ID, summary_path=path)
    validate_document(document, "campaign-summary.schema.json", scientific=True)
    if document.get("campaign_id") != BASELINE_CAMPAIGN_ID:
        raise ValueError("parent campaign summary is not the preserved v1.0.2 campaign")
    cells = cast(list[Mapping[str, Any]], document.get("cells", []))
    _validate_exact_cells(cells, label="parent campaign")
    terminal_counts = dict(sorted(Counter(str(cell["terminal"]) for cell in cells).items()))
    emitted_count = sum(terminal_counts.get(terminal, 0) for terminal in _EMITTED_TERMINALS)
    expected = {
        "method_count": 7,
        "subject_count": 5,
        "expected_cell_count": 35,
        "observed_cell_count": 35,
        "terminal_counts": terminal_counts,
        "emitted_count": emitted_count,
        "unsupported_count": terminal_counts.get("UNSUPPORTED_MANDATORY_EVIDENCE", 0),
        "unaccounted_count": 0,
    }
    mismatches = {
        field: {"expected": value, "observed": document.get(field)}
        for field, value in expected.items()
        if document.get(field) != value
    }
    if mismatches:
        raise ValueError(f"parent campaign derived fields are inconsistent: {mismatches}")
    return document


def _current_native_paths(cell: Mapping[str, Any], policy: Mapping[str, Any]) -> tuple[str, ...]:
    artifacts = cell.get("artifacts")
    if not isinstance(artifacts, list) or any(not isinstance(path, str) for path in artifacts):
        raise ValueError("current lineage artifacts must be a string array")
    normalized = [relative_artifact_path(path) for path in artifacts]
    if len(normalized) != len(set(normalized)):
        raise ValueError("lineage artifact declarations contain a duplicate path")
    excluded = set(policy["sidecar_paths_by_method"][str(cell["method"])])
    return tuple(sorted((path for path in normalized if path not in excluded), key=utf8_sort_key))


def load_lineage_policy() -> dict[str, Any]:
    from .profile import _data_path, _read_json_object

    document = _read_json_object(_data_path("configs", "lineage-policy-v3.json"))
    validate_document(document, "lineage-policy-v3.schema.json", scientific=True)
    return document


def _current_receipt_binding(
    output_root: Path,
    cell: Mapping[str, Any],
    input_root: Path,
    receipt: VerificationReceipt | None,
) -> tuple[VerificationReceipt, dict[str, Any]]:
    from .historical import _regular_under
    from .profile import _read_json_object
    from .publication import revalidate_verification_receipt, verify_run_with_receipt

    root = _cell_root(output_root, cell)
    _regular_under(root, "run-manifest.json")
    if receipt is None:
        result, receipt = verify_run_with_receipt(root, input_root=input_root)
    else:
        result = revalidate_verification_receipt(receipt, run_root=root, input_root=input_root)
    expected = (str(cell["method"]), str(cell["subject_id"]), str(cell["run_id"]), str(cell["terminal"]))
    if (receipt.method, receipt.subject_id, receipt.run_id, receipt.terminal) != expected:
        raise ValueError("current lineage receipt belongs to another cell")
    if result["verification_level"] != "FULL_SEMANTIC_VERIFICATION_PASSED":
        raise ValueError("current lineage requires full independent semantic verification")
    if receipt.scientific_digest != cell["scientific_checksum"]:
        raise ValueError("current lineage cell checksum differs from its verified package")
    manifest = _read_json_object(_regular_under(root, "run-manifest.json"))
    if manifest["scientific_artifacts"] != cell["artifacts"]:
        raise ValueError("current lineage cell artifact inventory differs from its verified manifest")
    for field in ("adapter_id", "treatment_id", "scientific_profile_id"):
        if manifest.get(field) != cell.get(field):
            raise ValueError(f"current lineage cell {field} differs from its verified manifest")
    return receipt, cast(dict[str, Any], result["method_evidence"])


def _compare_current_artifact(
    *,
    relative: str,
    parent_root: Path,
    current_root: Path,
    parent_present: bool,
    current_present: bool,
    rule: Mapping[str, Any] | None,
    proofs: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    from .historical import _regular_under
    from .lineage_predicates import logical_digest

    old_path = _regular_under(parent_root, relative) if parent_present else None
    new_path = _regular_under(current_root, relative) if current_present else None
    if old_path is None and new_path is None:
        raise ValueError("a declared lineage artifact cannot be absent on both sides")
    old_sha = _sha256_file(old_path) if old_path is not None else None
    new_sha = _sha256_file(new_path) if new_path is not None else None
    predicate = None
    rule_id = None
    if old_sha == new_sha:
        comparison = "BYTE_IDENTICAL"
    elif (
        old_path is not None
        and new_path is not None
        and old_path.suffix in {".parquet", ".npy", ".npz"}
        and logical_digest(old_path) == logical_digest(new_path)
    ):
        comparison = "LOGICALLY_IDENTICAL"
    elif rule is not None:
        transition = (
            "PRESENT_TO_PRESENT"
            if parent_present and current_present
            else "PRESENT_TO_ABSENT"
            if parent_present
            else "ABSENT_TO_PRESENT"
        )
        if transition != rule["presence_transition"]:
            raise ValueError("native artifact presence transition differs from the closed lineage rule")
        predicate = proofs.get(str(rule["predicate_id"]))
        if predicate is None:
            raise ValueError("native repair has no independently established semantic predicate")
        rule_id = str(rule["rule_id"])
        comparison = "EXPECTED_REPAIR_CHANGE"
    else:
        raise ValueError(f"unexpected v3 campaign differences block publication: {relative}")
    return {
        "path": relative,
        "parent_sha256": old_sha,
        "current_sha256": new_sha,
        "comparison": comparison,
        "rule_id": rule_id,
        "predicate_evidence": predicate,
    }


def build_run_lineage(
    *,
    campaign_id: str,
    parent_summary: Mapping[str, Any],
    new_cells: Sequence[Mapping[str, Any]],
    historical_root: Path,
    output_root: Path,
    input_root: Path,
    receipts: Mapping[tuple[str, str], VerificationReceipt] | None = None,
) -> dict[str, Any]:
    """Authenticate historical bytes and prove every changed native payload."""
    from .historical import authenticate_historical_campaign
    from .lineage_predicates import prove_native_repairs
    from .profile import _data_path
    from .publication import revalidate_verification_receipt

    if parent_summary.get("campaign_id") != PARENT_CAMPAIGN_ID:
        raise ValueError("v3 lineage parent is not the immutable failed-v1.1 campaign")
    old_cells = cast(list[Mapping[str, Any]], parent_summary.get("cells", []))
    pairs = _validate_exact_cells(old_cells, label="failed-v1.1 parent campaign")
    if _validate_exact_cells(new_cells, label="current v3 campaign") != pairs:
        raise ValueError("current lineage cell order differs")
    old_ids = {str(cell["run_id"]) for cell in old_cells}
    if old_ids & {str(cell["run_id"]) for cell in new_cells}:
        raise ValueError("current v3 run ID collides with a historical parent run ID")
    if receipts is not None and set(receipts) != set(pairs):
        raise ValueError("lineage receipt inventory must be the exact 35 cells")
    authenticate_historical_campaign(historical_root, PARENT_CAMPAIGN_ID, supplied_summary=parent_summary)
    policy = load_lineage_policy()
    from .historical import _regular_under

    if _sha256_file(_regular_under(input_root, "checksums.sha256")) != policy["parser_checksum_manifest_sha256"]:
        raise ValueError("lineage Parser bytes do not match the pinned Parser-v1 transition")
    lineage_cells: list[dict[str, Any]] = []
    verified: dict[tuple[str, str], VerificationReceipt] = {}
    for old_cell, new_cell, transition in zip(
        old_cells, new_cells, policy["expected_terminal_transitions"], strict=True
    ):
        key = (str(new_cell["method"]), str(new_cell["subject_id"]))
        observed = {
            "method": key[0],
            "subject_id": key[1],
            "parent_terminal": old_cell["terminal"],
            "current_terminal": new_cell["terminal"],
        }
        if observed != transition:
            raise ValueError(f"unexpected terminal transition: {key}")
        receipt, evidence = _current_receipt_binding(
            output_root, new_cell, input_root, receipts[key] if receipts is not None else None
        )
        verified[key] = receipt
        old_paths, new_paths = _current_native_paths(old_cell, policy), _current_native_paths(new_cell, policy)
        if not old_paths and (old_cell["terminal"] in _EMITTED_TERMINALS or new_cell["terminal"] in _EMITTED_TERMINALS):
            raise ValueError("an emitted lineage cell requires real native artifacts")
        if not new_paths and new_cell["terminal"] in _EMITTED_TERMINALS:
            raise ValueError("current emitted lineage cell declares no native artifacts")
        if not old_paths and not new_paths and observed["current_terminal"] != "UNSUPPORTED_MANDATORY_EVIDENCE":
            raise ValueError("empty native sets require verified unsupported evidence on both sides")
        old_root, new_root = _cell_root(historical_root, old_cell), _cell_root(output_root, new_cell)
        proofs = prove_native_repairs(method=key[0], parent_root=old_root, current_root=new_root, evidence=evidence)
        artifacts: list[dict[str, Any]] = []
        for relative in sorted(set(old_paths) | set(new_paths), key=utf8_sort_key):
            rules = [
                rule
                for rule in policy["native_repair_rules"]
                if rule["method"] == key[0] and key[1] in rule["subjects"] and relative in rule["paths"]
            ]
            if len(rules) > 1:
                raise ValueError("overlapping native lineage rules")
            artifacts.append(
                _compare_current_artifact(
                    relative=relative,
                    parent_root=old_root,
                    current_root=new_root,
                    parent_present=relative in old_paths,
                    current_present=relative in new_paths,
                    rule=rules[0] if rules else None,
                    proofs=proofs,
                )
            )
        changed = any(row["comparison"] == "EXPECTED_REPAIR_CHANGE" for row in artifacts)
        if key[0] == "rldec":
            if not changed or new_paths:
                raise ValueError("RLDec must demonstrate historical native emission to exact Parser failure")
            classification, reason = (
                "PARSER_V1_FAIL_CLOSED",
                "The independently reproduced consumed-reference defect prevents native publication.",
            )
        elif changed:
            classification, reason = (
                "NATIVE_ARTIFACT_CORRECTION",
                "Every changed native payload satisfies its bounded method-specific predicate.",
            )
        else:
            classification, reason = (
                "GOVERNANCE_ONLY_CHANGE",
                "Native artifacts remain byte/typed-logically identical, or both verified unsupported native sets are empty.",
            )
        if old_cell["scientific_checksum"] == new_cell["scientific_checksum"]:
            raise ValueError("v3 lineage retained a historical scientific package checksum")
        lineage_cells.append(
            {
                "method": key[0],
                "subject_id": key[1],
                "parent_run_id": old_cell["run_id"],
                "current_run_id": new_cell["run_id"],
                "parent_terminal": old_cell["terminal"],
                "current_terminal": new_cell["terminal"],
                "parent_scientific_checksum": old_cell["scientific_checksum"],
                "current_scientific_checksum": new_cell["scientific_checksum"],
                "difference_classification": classification,
                "reason": reason,
                "artifacts": artifacts,
                "current_package_checksum": receipt.package_digest,
                "semantic_evidence_sha256": hashlib.sha256(receipt.method_evidence_json).hexdigest(),
                "verification_level": "FULL_SEMANTIC_VERIFICATION_PASSED",
            }
        )
    for cell in new_cells:
        pair = (str(cell["method"]), str(cell["subject_id"]))
        revalidate_verification_receipt(verified[pair], run_root=_cell_root(output_root, cell), input_root=input_root)
    authenticate_historical_campaign(historical_root, PARENT_CAMPAIGN_ID, supplied_summary=parent_summary)
    counts = Counter(str(cell["difference_classification"]) for cell in lineage_cells)
    document = {
        "schema_version": RUN_LINEAGE_CONTRACT,
        "campaign_id": campaign_id,
        "parent_campaign_id": PARENT_CAMPAIGN_ID,
        "ancestor_campaign_id": BASELINE_CAMPAIGN_ID,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "scientific_profile_sha256": scientific_profile_sha256(),
        "authority_status": AUTHORITY_STATUS,
        "lineage_policy_id": policy["policy_id"],
        "lineage_policy_sha256": _sha256_file(_data_path("configs", "lineage-policy-v3.json")),
        "historical_anchor_sha256": _sha256_file(_data_path("configs", "historical-campaign-anchors-v1.json")),
        "classification_counts": {name: counts.get(name, 0) for name in DIFFERENCE_CLASSIFICATIONS},
        "cells": lineage_cells,
    }
    validate_document(document, "run-lineage-v3.schema.json", scientific=True)
    return document


def build_campaign_lineage(
    *,
    campaign_id: str,
    parser_root: Path,
    catalog: Mapping[str, Any],
    parent_summary: Mapping[str, Any],
    ancestor_summary: Mapping[str, Any],
    historical_root: Path,
) -> dict[str, Any]:
    """Bind a non-authoritative v3 campaign to its verified historical chain."""

    from .historical import authenticate_historical_campaign

    authenticate_historical_campaign(historical_root, PARENT_CAMPAIGN_ID, supplied_summary=parent_summary)
    authenticate_historical_campaign(historical_root, BASELINE_CAMPAIGN_ID, supplied_summary=ancestor_summary)

    if parent_summary.get("campaign_id") != PARENT_CAMPAIGN_ID:
        raise ValueError("campaign lineage parent is not the immutable failed-v1.1 campaign")
    if ancestor_summary.get("campaign_id") != BASELINE_CAMPAIGN_ID:
        raise ValueError("campaign lineage ancestor is not the immutable v1.0.2 campaign")
    if catalog.get("export_id") != EXPORT_ID:
        raise ValueError("active Parser catalog export_id differs from the pinned validated export")
    parser_sha = _sha256_file(parser_root / "checksums.sha256")
    if parser_sha != BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256:
        raise ValueError("active Parser checksum-manifest bytes differ from both historical campaign anchors")
    document = {
        "schema_version": CAMPAIGN_LINEAGE_CONTRACT,
        "campaign_id": campaign_id,
        "parent_campaign_id": PARENT_CAMPAIGN_ID,
        "ancestor_campaign_id": BASELINE_CAMPAIGN_ID,
        "parent_version": NEW_VERSION,
        "current_adapter_version": CURRENT_ADAPTER_VERSION,
        "parent_readiness_status": FAILED_PARENT_READINESS_STATUS,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "scientific_profile_sha256": scientific_profile_sha256(),
        "authority_status": AUTHORITY_STATUS,
        "reason_for_rerun": (
            "Apply the seven-method atomic scientific contract with collision-free identity, fail-closed Parser-v1 "
            "handling, and bounded native-artifact corrections without reinterpreting historical bytes."
        ),
        "historical_verification": {
            "verification_mode": "ARCHIVAL_INTEGRITY",
            "ancestor_campaign_id": BASELINE_CAMPAIGN_ID,
            "ancestor_status": "ARCHIVAL_INTEGRITY_VERIFIED",
            "parent_campaign_id": PARENT_CAMPAIGN_ID,
            "parent_status": "ARCHIVAL_INTEGRITY_VERIFIED",
            "parent_readiness_status": FAILED_PARENT_READINESS_STATUS,
        },
        "parser_export": {
            "export_id": str(catalog["export_id"]),
            "profile_id": PROFILE_ID,
            "parser_gate": PARSER_GATE,
            "export_gate": EXPORT_GATE,
            "historical_sha256": BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256,
            "current_sha256": parser_sha,
            "unchanged": True,
        },
    }
    validate_document(document, "campaign-lineage-v3.schema.json", scientific=True)
    return document


def load_parent_campaign(historical_root: Path) -> dict[str, Any]:
    """Fully archive-verify v1.0.2 then failed v1.1 before returning the parent."""

    from .custody import _assert_no_reparse_chain

    root = Path(historical_root).absolute()
    _assert_no_reparse_chain(root)
    if not root.is_dir():
        raise ValueError(f"historical root must be a real existing directory: {root}")
    # Local import avoids a module cycle while ensuring there is one campaign
    # verifier for CSV/report/run custody.
    from ..campaign import verify_campaign_directory

    ancestor_root = root / "campaigns" / BASELINE_CAMPAIGN_ID
    parent_root = root / "campaigns" / PARENT_CAMPAIGN_ID
    ancestor = verify_campaign_directory(
        ancestor_root,
        historical_root=root,
        verification_mode="archival",
    )
    parent = verify_campaign_directory(
        parent_root,
        historical_root=root,
        verification_mode="archival",
    )
    if ancestor.get("campaign_id") != BASELINE_CAMPAIGN_ID:
        raise ValueError("verified historical ancestor ID changed")
    if parent.get("campaign_id") != PARENT_CAMPAIGN_ID:
        raise ValueError("verified historical parent ID changed")
    return parent
