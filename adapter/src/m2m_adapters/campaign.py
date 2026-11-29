from __future__ import annotations

import csv
import gc
import hashlib
import json
import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from .core import lineage as lineage_module
from .core.contracts import EXPORT_GATE, PARSER_GATE, PROFILE_ID
from .core.custody import EXPECTED_MONOLITHS, EXPORT_ID
from .core.governance import SCIENTIFIC_CLAIM_FIELDS, validate_document, validate_json_file
from .core.historical import authenticate_historical_campaign
from .core.lineage import (
    AUTHORITY_STATUS,
    BASELINE_CAMPAIGN_ID,
    CURRENT_ADAPTER_VERSION,
    FAILED_PARENT_READINESS_STATUS,
    PARENT_CAMPAIGN_ID,
    SCIENTIFIC_PROFILE_ID,
    build_campaign_lineage,
    build_legacy_run_lineage,
    build_run_lineage,
    load_legacy_parent_campaign,
    load_parent_campaign,
)
from .core.profile import (
    ACTIVE_METHOD_ORDER,
    CAMPAIGN_CONTRACT,
    RUN_CONTRACT,
    build_scientific_implementation_manifest,
    identity_digests,
)
from .core.profile import (
    scientific_profile_sha256 as current_scientific_profile_sha256,
)
from .core.publication import (
    VerificationReceipt,
    _assert_no_tree_reparse_points,
    _is_reparse_point,
    revalidate_verification_receipt,
    verify_run_directory,
    verify_run_with_receipt,
)
from .core.serialization import canonical_json_bytes, write_csv, write_json
from .registry import FROZEN_METHOD_IDENTITIES, get_method, method_registry
from .run import AdapterRunOutcome, execute_adapter

_CAMPAIGN_FILENAMES_V1 = (
    "campaign-summary.json",
    "campaign-matrix.csv",
    "campaign-report.md",
)
_CAMPAIGN_FILENAMES_V2 = (
    *_CAMPAIGN_FILENAMES_V1,
    "campaign-lineage.json",
    "run-lineage.json",
)
_CAMPAIGN_FILENAMES_V3 = (
    *_CAMPAIGN_FILENAMES_V2,
    "semantic-verification-summary.json",
    "scientific-implementation-manifest.json",
    "scientific-profile-and-schema-digest.json",
)

_CAMPAIGN_CSV_FIELDS_V1 = (
    "method",
    "adapter_id",
    "treatment_id",
    "subject_id",
    "terminal",
    "run_id",
    "artifacts",
    "entity_count",
    "coverage_status",
    "highest_loss_severity",
    "failure_code",
    "scientific_checksum",
    "duration_millis",
)

_CAMPAIGN_CSV_FIELDS_V2 = (
    "method",
    "adapter_id",
    "treatment_id",
    "subject_id",
    "terminal",
    "run_id",
    "artifacts",
    "claim_level",
    "claim_evidence_basis",
    "claim_reason",
    "adapter_entity_coverage_numerator",
    "adapter_entity_coverage_denominator",
    "adapter_entity_coverage",
    "adapter_entity_coverage_evidence_basis",
    "adapter_entity_coverage_reason",
    "adapter_entity_coverage_null_reason",
    "native_entity_parity",
    "native_entity_parity_evidence_basis",
    "native_entity_parity_reason",
    "projection_loss_max",
    "projection_loss_evidence_basis",
    "projection_loss_reason",
    "native_condition_gap_max",
    "native_condition_gap_evidence_basis",
    "native_condition_gap_reason",
    "native_parity_status",
    "native_parity_evidence_basis",
    "native_parity_reason",
    "failure_code",
    "scientific_checksum",
    "operational_duration_millis",
)

_EMITTED_TERMINALS = frozenset({"EMITTED_VALIDATED_INPUT", "EMITTED_EXPLICIT_ADAPTED_INPUT"})
_GOVERNED_TERMINALS = (
    "EMITTED_EXPLICIT_ADAPTED_INPUT",
    "EMITTED_VALIDATED_INPUT",
    "INVALID_NATIVE_SHAPE",
    "INVALID_PARSER_PACKAGE",
    "LOSS_POLICY_VIOLATION",
    "NON_BIJECTIVE_ENTITY_MAPPING",
    "UNSUPPORTED_MANDATORY_EVIDENCE",
)


def _campaign_id_from_cells(
    cells: Sequence[Mapping[str, Any]],
    *,
    version: str,
    scientific_profile_id: str | None = None,
    scientific_profile_sha256: str | None = None,
    authority_status: str | None = None,
) -> str:
    identities = [
        {"method": str(row["method"]), "run_id": str(row["run_id"]), "subject_id": str(row["subject_id"])}
        for row in cells
    ]
    identity: Any
    if version == "m2m-campaign-summary-v1":
        identity = identities
    elif version == "m2m-campaign-summary-v2":
        identity = {"contract_version": version, "cells": identities}
    elif version == CAMPAIGN_CONTRACT:
        profile_id = scientific_profile_id or SCIENTIFIC_PROFILE_ID
        profile_sha = scientific_profile_sha256 or current_scientific_profile_sha256()
        authority = authority_status or AUTHORITY_STATUS
        identities = [
            {
                "adapter_id": str(row["adapter_id"]),
                "method": str(row["method"]),
                "run_id": str(row["run_id"]),
                "scientific_checksum": str(row["scientific_checksum"]),
                "scientific_profile_id": str(row["scientific_profile_id"]),
                "scientific_profile_sha256": str(row["scientific_profile_sha256"]),
                "subject_id": str(row["subject_id"]),
                "terminal": str(row["terminal"]),
                "treatment_id": str(row["treatment_id"]),
            }
            for row in cells
        ]
        identity = {
            "adapter_version": CURRENT_ADAPTER_VERSION,
            "authority_status": authority,
            "cells": identities,
            "contract_version": version,
            "scientific_profile_id": profile_id,
            "scientific_profile_sha256": profile_sha,
        }
    else:
        raise ValueError(f"unknown campaign summary schema version: {version!r}")
    return hashlib.sha256(canonical_json_bytes(identity)).hexdigest()


def _campaign_id(outcomes: Sequence[AdapterRunOutcome]) -> str:
    return _campaign_id_from_cells(
        [row.as_record() for row in outcomes],
        version=CAMPAIGN_CONTRACT,
        scientific_profile_id=SCIENTIFIC_PROFILE_ID,
        scientific_profile_sha256=current_scientific_profile_sha256(),
        authority_status=AUTHORITY_STATUS,
    )


def _checked_path(path: str | Path) -> Path:
    value = Path(path).absolute()
    if any(_is_reparse_point(part) for part in (value, *value.parents)):
        raise ValueError(f"campaign path crosses a link/reparse point: {value}")
    return value.resolve(strict=False)


def _campaign_bundle_bytes(root: Path) -> dict[str, bytes]:
    """Bind the exact current campaign member set and every actual file byte."""

    root = _checked_path(root)
    if not root.is_dir():
        raise ValueError("staged campaign bundle is not a regular directory")
    actual = tuple(sorted((path.name for path in root.iterdir()), key=str.encode))
    expected = tuple(sorted(_CAMPAIGN_FILENAMES_V3, key=str.encode))
    if actual != expected:
        raise ValueError("staged campaign bundle member set changed")
    result: dict[str, bytes] = {}
    for filename in expected:
        path = root / filename
        if not path.is_file() or _is_reparse_point(path):
            raise ValueError(f"staged campaign bundle member is not a regular file: {filename}")
        result[filename] = path.read_bytes()
    return result


def _revalidate_campaign_publication(
    staging: Path,
    expected_bytes: Mapping[str, bytes],
    *,
    outcomes: Sequence[AdapterRunOutcome],
    receipts: Mapping[tuple[str, str], VerificationReceipt],
    input_root: Path,
) -> None:
    """Recheck verified run bindings and the staged report bytes before publication."""

    for outcome in outcomes:
        revalidate_verification_receipt(
            receipts[(outcome.method, outcome.subject_id)], run_root=outcome.run_root, input_root=input_root
        )
    if _campaign_bundle_bytes(staging) != expected_bytes:
        raise ValueError("staged campaign bundle bytes changed after verification")


def _discard_campaign_staging(staging: Path, parent: Path, campaign_id: str) -> None:
    checked_parent = _checked_path(parent)
    checked_staging = _checked_path(staging)
    if checked_staging.parent != checked_parent or not staging.name.startswith(f".{campaign_id}.staging-"):
        raise ValueError("refusing campaign cleanup outside the intended private staging directory")
    if not checked_staging.exists():
        return
    _assert_no_tree_reparse_points(checked_staging)
    shutil.rmtree(checked_staging)


def _semantic_verification_cell(
    run_root: Path, receipt: VerificationReceipt, verification: Mapping[str, Any]
) -> dict[str, Any]:
    level = verification["verification_level"]
    if level != "FULL_SEMANTIC_VERIFICATION_PASSED":
        raise ValueError("current campaign requires full independent semantic verification")
    status_path = run_root / "requirement-status.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    return {
        "method": receipt.method,
        "subject_id": receipt.subject_id,
        "run_id": receipt.run_id,
        "verification_level": level,
        "scientific_checksum": receipt.scientific_digest,
        "package_checksum": receipt.package_digest,
        "semantic_evidence_sha256": hashlib.sha256(receipt.method_evidence_json).hexdigest(),
        "requirement_status_sha256": hashlib.sha256(status_path.read_bytes()).hexdigest(),
        "requirement_inventory_count": len(status["entries"]),
    }


def _build_semantic_verification_summary(
    *,
    campaign_id: str,
    outcomes: Sequence[AdapterRunOutcome],
    input_root: Path,
    receipts: Mapping[tuple[str, str], VerificationReceipt],
) -> dict[str, Any]:
    cells: list[dict[str, Any]] = []
    for outcome in outcomes:
        verification = revalidate_verification_receipt(
            receipts[(outcome.method, outcome.subject_id)], run_root=outcome.run_root, input_root=input_root
        )
        level = str(verification["verification_level"])
        if level != "FULL_SEMANTIC_VERIFICATION_PASSED":
            raise ValueError(
                "current campaign cell did not receive full semantic verification: "
                f"{outcome.method}/{outcome.subject_id}: {level}"
            )
        cells.append(
            _semantic_verification_cell(outcome.run_root, receipts[(outcome.method, outcome.subject_id)], verification)
        )
    document: dict[str, Any] = {
        "schema_version": "m2m-adapter-semantic-verification-summary-v3",
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "campaign_id": campaign_id,
        "verification_level": "FULL_SEMANTIC_VERIFICATION_PASSED",
        "cell_count": len(cells),
        "passed_count": len(cells),
        "requires_input_root_count": 0,
        "failed_count": 0,
        "cells": cells,
    }
    validate_document(document, "semantic-verification-summary-v3.schema.json", scientific=True)
    return document


def _build_profile_and_schema_digest() -> dict[str, str]:
    digests = identity_digests()
    document = {
        "schema_version": "m2m-adapter-scientific-profile-and-schema-digest-v1",
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        **digests,
    }
    validate_document(
        document,
        "scientific-profile-and-schema-digest-v1.schema.json",
        scientific=True,
    )
    return document


def _expected_cell_pairs() -> tuple[tuple[str, str], ...]:
    return tuple((method, subject) for subject in EXPECTED_MONOLITHS for method in ACTIVE_METHOD_ORDER)


def _validate_summary_semantics(summary: Mapping[str, Any]) -> None:
    version = str(summary.get("schema_version"))
    cells = summary.get("cells")
    if not isinstance(cells, list):
        raise ValueError("campaign summary cells must be an array")
    expected_pairs = _expected_cell_pairs()
    observed_pairs = tuple((str(cell.get("method")), str(cell.get("subject_id"))) for cell in cells)
    if observed_pairs != expected_pairs:
        raise ValueError("campaign cells must contain the exact ordered 7x5 method/subject Cartesian product")
    if len(set(observed_pairs)) != 35:
        raise ValueError("campaign method/subject cell pairs must be unique")
    run_ids = [str(cell.get("run_id")) for cell in cells]
    if len(set(run_ids)) != len(run_ids):
        raise ValueError("campaign run IDs must be unique across the 35 logical cells")
    if version in {"m2m-campaign-summary-v2", CAMPAIGN_CONTRACT}:
        for cell in cells:
            method = str(cell["method"])
            if version == CAMPAIGN_CONTRACT:
                spec = get_method(method)
                expected_identity = (spec.adapter_id, spec.treatment_id)
            else:
                expected_identity = FROZEN_METHOD_IDENTITIES[method]
            if (cell.get("adapter_id"), cell.get("treatment_id")) != expected_identity:
                raise ValueError(
                    f"campaign cell registry identity is inconsistent: {cell['method']}/{cell['subject_id']}"
                )
            if version == CAMPAIGN_CONTRACT and (
                cell.get("scientific_profile_id"),
                cell.get("scientific_profile_sha256"),
            ) != (SCIENTIFIC_PROFILE_ID, current_scientific_profile_sha256()):
                raise ValueError(
                    f"campaign cell profile identity is inconsistent: {cell['method']}/{cell['subject_id']}"
                )

    observed_terminal_counts = Counter(str(cell["terminal"]) for cell in cells)
    terminal_counts = (
        {terminal: observed_terminal_counts.get(terminal, 0) for terminal in _GOVERNED_TERMINALS}
        if version in {"m2m-campaign-summary-v2", CAMPAIGN_CONTRACT}
        else dict(sorted(observed_terminal_counts.items()))
    )
    emitted = sum(terminal_counts.get(terminal, 0) for terminal in _EMITTED_TERMINALS)
    unsupported = terminal_counts.get("UNSUPPORTED_MANDATORY_EVIDENCE", 0)
    expected_scalars: dict[str, Any] = {
        "method_count": 7,
        "subject_count": 5,
        "expected_cell_count": 35,
        "observed_cell_count": 35,
        "terminal_counts": terminal_counts,
        "emitted_count": emitted,
        "unsupported_count": unsupported,
        "unaccounted_count": 0,
    }
    mismatches = {
        field: {"expected": expected, "observed": summary.get(field)}
        for field, expected in expected_scalars.items()
        if summary.get(field) != expected
    }
    expected_campaign_id = _campaign_id_from_cells(
        cells,
        version=version,
        scientific_profile_id=(str(summary.get("scientific_profile_id")) if version.endswith("v3") else None),
        scientific_profile_sha256=(str(summary.get("scientific_profile_sha256")) if version.endswith("v3") else None),
        authority_status=(str(summary.get("authority_status")) if version.endswith("v3") else None),
    )
    if summary.get("campaign_id") != expected_campaign_id:
        mismatches["campaign_id"] = {
            "expected": expected_campaign_id,
            "observed": summary.get("campaign_id"),
        }
    if version == CAMPAIGN_CONTRACT:
        if summary.get("campaign_id") in {BASELINE_CAMPAIGN_ID, PARENT_CAMPAIGN_ID}:
            raise ValueError("current v3 campaign ID collides with a historical campaign identity")
        expected_v3 = {
            "adapter_version": CURRENT_ADAPTER_VERSION,
            "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
            "scientific_profile_sha256": current_scientific_profile_sha256(),
            "authority_status": AUTHORITY_STATUS,
            "historical_parent_campaign_id": PARENT_CAMPAIGN_ID,
            "historical_parent_readiness_status": FAILED_PARENT_READINESS_STATUS,
        }
        mismatches.update(
            {
                field: {"expected": expected, "observed": summary.get(field)}
                for field, expected in expected_v3.items()
                if summary.get(field) != expected
            }
        )
    if mismatches:
        raise ValueError(f"campaign summary derived fields are inconsistent: {mismatches}")


def _report_bytes_v1(summary: Mapping[str, Any]) -> bytes:
    counts = summary["terminal_counts"]
    lines = [
        "# Seven-method Adapter smoke campaign",
        "",
        f"Campaign ID: `{summary['campaign_id']}`",
        "",
        f"Observed cells: {summary['observed_cell_count']} / {summary['expected_cell_count']}",
        f"Emitted adapted inputs: {summary['emitted_count']}",
        f"Governed unsupported outcomes: {summary['unsupported_count']}",
        f"Unaccounted cells: {summary['unaccounted_count']}",
        "",
        "## Terminal counts",
        "",
    ]
    lines.extend(f"- {terminal}: {counts[terminal]}" for terminal in sorted(counts))
    lines.extend(
        [
            "",
            "## Cells",
            "",
            "| Method | Subject | Terminal | Entities | Coverage | Highest loss |",
            "|---|---|---|---:|---|---|",
        ]
    )
    for cell in summary["cells"]:
        lines.append(
            f"| {cell['method']} | {cell['subject_id']} | {cell['terminal']} | {cell['entity_count']} | "
            f"{cell['coverage_status']} | {cell['highest_loss_severity']} |"
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _report_bytes(summary: Mapping[str, Any]) -> bytes:
    counts = summary["terminal_counts"]
    is_v3 = summary.get("schema_version") == CAMPAIGN_CONTRACT
    lines = [
        (
            "# Seven-method Adapter 1.2.0 Parser-v1 preintegration campaign"
            if is_v3
            else "# Seven-method Adapter v1.1.0 campaign"
        ),
        "",
        f"Campaign ID: `{summary['campaign_id']}`",
        "",
        f"Observed cells: {summary['observed_cell_count']} / {summary['expected_cell_count']}",
        f"Emitted adapted inputs: {summary['emitted_count']}",
        f"Governed unsupported outcomes: {summary['unsupported_count']}",
        f"Unaccounted cells: {summary['unaccounted_count']}",
    ]
    if is_v3:
        lines.extend(
            [
                f"Authority: `{summary['authority_status']}`",
                f"Scientific profile: `{summary['scientific_profile_id']}`",
                f"Scientific profile SHA-256: `{summary['scientific_profile_sha256']}`",
                f"Historical parent: `{summary['historical_parent_campaign_id']}` "
                f"(`{summary['historical_parent_readiness_status']}`)",
            ]
        )
    lines.extend(["", "## Terminal counts", ""])
    lines.extend(f"- {terminal}: {counts[terminal]}" for terminal in sorted(counts))
    lines.extend(
        [
            "",
            "## Cells",
            "",
            "| Method | Subject | Terminal | Treatment | Claim | Adapter coverage | Native entity parity | Projection loss | Native gap | Native parity | Scientific checksum | Failure | Operational ms |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---:|",
        ]
    )
    for cell in summary["cells"]:
        numerator = cell["adapter_entity_coverage_numerator"]
        denominator = cell["adapter_entity_coverage_denominator"]
        numerator_text = "null" if numerator is None else str(numerator)
        denominator_text = "null" if denominator is None else str(denominator)
        ratio = f"{numerator_text}/{denominator_text}"
        projection_loss = "null" if is_v3 and cell["projection_loss_max"] is None else cell["projection_loss_max"]
        native_gap = "null" if is_v3 and cell["native_condition_gap_max"] is None else cell["native_condition_gap_max"]
        lines.append(
            f"| {cell['method']} | {cell['subject_id']} | {cell['terminal']} | {cell['treatment_id']} | "
            f"{cell['claim_level']} | {ratio} {cell['adapter_entity_coverage']} | {cell['native_entity_parity']} | "
            f"{projection_loss} | {native_gap} | {cell['native_parity_status']} | "
            f"{cell['scientific_checksum']} | {cell['failure_code'] or ''} | "
            f"{cell['operational_duration_millis']} |"
        )
    return ("\n".join(lines) + "\n").encode("utf-8")


def _write_report(path: Path, summary: dict[str, Any]) -> None:
    path.write_bytes(_report_bytes(summary))


def _csv_cell_value(cell: Mapping[str, Any], field: str, *, explicit_null: bool = False) -> str:
    value = cell[field]
    if field == "artifacts":
        return ";".join(value)
    if value is None:
        return "null" if explicit_null else ""
    return str(value)


def _verify_csv(path: Path, summary: Mapping[str, Any], fields: tuple[str, ...]) -> None:
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None or tuple(reader.fieldnames) != fields:
            raise ValueError("campaign CSV columns differ from its declared summary contract")
        rows = list(reader)
    if len(rows) != len(summary["cells"]):
        raise ValueError("campaign CSV row count does not match JSON cells")
    explicit_null = fields == _CAMPAIGN_CSV_FIELDS_V2
    for index, (row, cell) in enumerate(zip(rows, summary["cells"], strict=True)):
        expected = {field: _csv_cell_value(cell, field, explicit_null=explicit_null) for field in fields}
        if row != expected:
            raise ValueError(f"campaign CSV row {index} does not agree with summary JSON")


def _verify_cell_run_binding(
    output_root: Path,
    cell: Mapping[str, Any],
    *,
    input_root: Path | None = None,
    receipt: VerificationReceipt | None = None,
) -> VerificationReceipt:
    method = str(cell["method"])
    subject_id = str(cell["subject_id"])
    run_id = str(cell["run_id"])
    run_root = output_root / "runs" / method / subject_id / run_id
    _checked_path(run_root)
    if not run_root.is_dir():
        raise ValueError(f"campaign cell is not bound to a real run directory: {method}/{subject_id}/{run_id}")
    if input_root is None:
        raise ValueError("current v3 campaign verification requires the exact Parser input root")
    if receipt is None:
        verification, receipt = verify_run_with_receipt(run_root, input_root=input_root)
    else:
        verification = revalidate_verification_receipt(receipt, run_root=run_root, input_root=input_root)
    if verification["verification_level"] != "FULL_SEMANTIC_VERIFICATION_PASSED":
        raise ValueError(f"campaign cell lacks full independent semantic verification: {method}/{subject_id}")
    if verification["scientific_digest"] != cell["scientific_checksum"]:
        raise ValueError(f"campaign scientific checksum does not match run package: {method}/{subject_id}")

    manifest = cast(dict[str, Any], validate_json_file(run_root / "run-manifest.json", scientific=True))
    if manifest.get("schema_version") != RUN_CONTRACT:
        raise ValueError(f"v3 campaign cell references a non-v3 run manifest: {method}/{subject_id}")
    spec = get_method(method)
    expected: dict[str, Any] = {
        "adapter_id": spec.adapter_id,
        "adapter_version": CURRENT_ADAPTER_VERSION,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "scientific_profile_sha256": current_scientific_profile_sha256(),
        "treatment_id": spec.treatment_id,
        "run_id": run_id,
        "terminal": cell["terminal"],
        "scientific_artifacts": cell["artifacts"],
    }
    expected.update({field: cell[field] for field in SCIENTIFIC_CLAIM_FIELDS})
    mismatches = {
        field: {"expected": value, "observed": manifest.get(field)}
        for field, value in expected.items()
        if manifest.get(field) != value
    }
    if manifest.get("subject", {}).get("subject_id") != subject_id:
        mismatches["subject_id"] = {
            "expected": subject_id,
            "observed": manifest.get("subject", {}).get("subject_id"),
        }
    execution = cast(dict[str, Any], validate_json_file(run_root / "execution-record.json"))
    if execution.get("duration_millis") != cell["operational_duration_millis"]:
        mismatches["operational_duration_millis"] = {
            "expected": cell["operational_duration_millis"],
            "observed": execution.get("duration_millis"),
        }
    failure_path = run_root / "structured-failure.json"
    failure_code = None
    if failure_path.is_file():
        failure = cast(dict[str, Any], validate_json_file(failure_path, scientific=True))
        failure_code = failure.get("code")
    if failure_code != cell["failure_code"]:
        mismatches["failure_code"] = {"expected": cell["failure_code"], "observed": failure_code}
    if mismatches:
        raise ValueError(f"campaign cell metadata is not bound to its run package: {method}/{subject_id}: {mismatches}")
    return receipt


def _verify_v1_cell_run_binding(output_root: Path, cell: Mapping[str, Any]) -> None:
    """Bind every archived v1 campaign cell to the exact immutable run it summarizes."""

    method = str(cell["method"])
    subject_id = str(cell["subject_id"])
    run_id = str(cell["run_id"])
    run_root = output_root / "runs" / method / subject_id / run_id
    _checked_path(run_root)
    if not run_root.is_dir():
        raise ValueError(f"v1 campaign cell is not bound to a real run directory: {method}/{subject_id}/{run_id}")
    verification = verify_run_directory(run_root)
    if verification["verification_level"] != "ARCHIVE_SELF_CONSISTENCY_VERIFIED":
        raise ValueError(f"v1 campaign cell did not receive archival verification: {method}/{subject_id}")
    manifest = cast(dict[str, Any], validate_json_file(run_root / "run-manifest.json", scientific=True))
    coverage = cast(dict[str, Any], validate_json_file(run_root / "coverage-summary.json", scientific=True))
    entity_order = cast(dict[str, Any], validate_json_file(run_root / "entity-order-manifest.json", scientific=True))
    execution = cast(dict[str, Any], validate_json_file(run_root / "execution-record.json"))
    if manifest.get("schema_version") != "m2m-run-manifest-v1":
        raise ValueError(f"v1 campaign cell references a non-v1 run manifest: {method}/{subject_id}")
    failure_path = run_root / "structured-failure.json"
    failure_code = None
    if failure_path.is_file():
        failure = cast(dict[str, Any], validate_json_file(failure_path, scientific=True))
        failure_code = failure.get("code")
    expected = {
        "adapter_id": manifest["adapter_id"],
        "treatment_id": manifest["treatment_id"],
        "run_id": manifest["run_id"],
        "terminal": manifest["terminal"],
        "artifacts": manifest["scientific_artifacts"],
        "entity_count": len(entity_order["entries"]),
        "coverage_status": coverage["partial_coverage_status"],
        "highest_loss_severity": coverage["highest_mandatory_loss_severity"],
        "failure_code": failure_code,
        "scientific_checksum": verification["scientific_digest"],
        "duration_millis": execution["duration_millis"],
        "subject_id": manifest["subject"]["subject_id"],
    }
    mismatches = {
        field: {"expected": value, "observed": cell.get(field)}
        for field, value in expected.items()
        if cell.get(field) != value
    }
    if coverage["adapter_admitted_entities"] != expected["entity_count"]:
        mismatches["coverage_entity_count"] = {
            "expected": expected["entity_count"],
            "observed": coverage["adapter_admitted_entities"],
        }
    if mismatches:
        raise ValueError(
            f"v1 campaign cell metadata is not bound to its run package: {method}/{subject_id}: {mismatches}"
        )


_ARCHIVAL_COMMON_JSON = (
    "run-manifest.json",
    "adapter-loss-ledger.json",
    "coverage-summary.json",
    "entity-order-manifest.json",
    "execution-record.json",
    "parser-native-mapping-ledger.json",
    "transformation-manifest.json",
)


def _verify_v2_archival_cell_run_binding(output_root: Path, cell: Mapping[str, Any]) -> None:
    """Verify immutable v1.1 bytes and cross-links without applying v3 semantics."""

    method = str(cell["method"])
    subject_id = str(cell["subject_id"])
    run_id = str(cell["run_id"])
    run_root = output_root / "runs" / method / subject_id / run_id
    _checked_path(run_root)
    if not run_root.is_dir():
        raise ValueError(f"v2 archival cell is not bound to a real run directory: {method}/{subject_id}/{run_id}")
    verification = verify_run_directory(run_root)
    if verification["verification_level"] != "ARCHIVE_SELF_CONSISTENCY_VERIFIED":
        raise ValueError(f"v2 campaign cell did not receive archival verification: {method}/{subject_id}")
    for filename in _ARCHIVAL_COMMON_JSON:
        path = run_root / filename
        if not path.is_file() or _is_reparse_point(path):
            raise ValueError(f"v2 archival run is missing a regular governance member: {filename}")
        validate_json_file(path, scientific=filename != "execution-record.json")
    failure_path = run_root / "structured-failure.json"
    failure = (
        cast(dict[str, Any], validate_json_file(failure_path, scientific=True)) if failure_path.is_file() else None
    )
    manifest = cast(dict[str, Any], validate_json_file(run_root / "run-manifest.json", scientific=True))
    execution = cast(dict[str, Any], validate_json_file(run_root / "execution-record.json"))
    if manifest.get("schema_version") != "m2m-run-manifest-v2":
        raise ValueError(f"v2 archival campaign references a non-v2 run manifest: {method}/{subject_id}")
    expected: dict[str, Any] = {
        "adapter_id": manifest["adapter_id"],
        "treatment_id": manifest["treatment_id"],
        "run_id": manifest["run_id"],
        "terminal": manifest["terminal"],
        "artifacts": manifest["scientific_artifacts"],
        "failure_code": failure.get("code") if failure else None,
        "scientific_checksum": verification["scientific_digest"],
        "operational_duration_millis": execution["duration_millis"],
        "subject_id": manifest["subject"]["subject_id"],
    }
    expected.update({field: manifest[field] for field in SCIENTIFIC_CLAIM_FIELDS})
    mismatches = {
        field: {"expected": value, "observed": cell.get(field)}
        for field, value in expected.items()
        if cell.get(field) != value
    }
    if run_root.name != run_id or run_root.parent.name != subject_id or run_root.parent.parent.name != method:
        mismatches["run_path"] = {
            "expected": f"{method}/{subject_id}/{run_id}",
            "observed": f"{run_root.parent.parent.name}/{run_root.parent.name}/{run_root.name}",
        }
    if mismatches:
        raise ValueError(
            f"v2 archival cell metadata is not bound to its immutable run package: {method}/{subject_id}: {mismatches}"
        )


def _validate_campaign_lineage(lineage: Mapping[str, Any], *, campaign_id: str) -> None:
    if lineage.get("campaign_id") != campaign_id:
        raise ValueError("campaign lineage campaign_id does not match summary")
    if lineage.get("parent_campaign_id") != lineage_module.BASELINE_CAMPAIGN_ID:
        raise ValueError("campaign lineage parent_campaign_id is not the preserved v1.0.2 campaign")
    if (
        lineage.get("baseline_version") != lineage_module.BASELINE_VERSION
        or lineage.get("new_version") != lineage_module.NEW_VERSION
    ):
        raise ValueError("campaign lineage release versions are inconsistent")
    expected_schema_changes = {
        ("run-manifest.json", "m2m-run-manifest-v1", "m2m-run-manifest-v2"),
        ("adapter-loss-ledger.json", "m2m-adapter-loss-ledger-v1", "m2m-adapter-loss-ledger-v2"),
        ("coverage-summary.json", "m2m-coverage-summary-v1", "m2m-coverage-summary-v2"),
        ("campaign-summary.json", "m2m-campaign-summary-v1", "m2m-campaign-summary-v2"),
        (
            "source-transformation-evidence.json",
            "m2m-source-transformation-evidence-v1",
            "m2m-source-transformation-evidence-v2",
        ),
    }
    schema_changes = lineage.get("schema_changes")
    if not isinstance(schema_changes, list):
        raise ValueError("campaign lineage schema-change mapping is absent")
    observed_schema_changes = {
        (
            str(change.get("artifact")),
            str(change.get("baseline_schema_version")),
            str(change.get("new_schema_version")),
        )
        for change in schema_changes
    }
    if observed_schema_changes != expected_schema_changes or any(
        not isinstance(change.get("reason"), str) or not change["reason"] for change in schema_changes
    ):
        raise ValueError("campaign lineage schema-change mapping is not the exact nonempty v1-to-v2 mapping")
    parser = lineage.get("parser_export")
    if not isinstance(parser, Mapping):
        raise ValueError("campaign lineage Parser export record is absent")
    if (
        parser.get("export_id") != EXPORT_ID
        or parser.get("profile_id") != PROFILE_ID
        or parser.get("parser_gate") != PARSER_GATE
        or parser.get("export_gate") != EXPORT_GATE
        or parser.get("baseline_sha256") != lineage_module.BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256
        or parser.get("new_sha256") != lineage_module.BASELINE_PARSER_CHECKSUM_MANIFEST_SHA256
        or parser.get("unchanged") is not True
    ):
        raise ValueError("campaign lineage does not truthfully bind an unchanged Parser checksum manifest")
    changes = lineage.get("compatibility_changes")
    expected_change = {
        "adapter_id": "MO2OM-ADAPTER-V1",
        "change_classification": "COMPATIBILITY_FIX",
        "baseline_treatment_id": "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V1",
        "new_treatment_id": "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2",
    }
    if not isinstance(changes, list) or len(changes) != 1:
        raise ValueError("campaign lineage must declare exactly one compatibility change")
    if any(changes[0].get(field) != value for field, value in expected_change.items()):
        raise ValueError("campaign lineage compatibility classification or treatment identity is inconsistent")


def _read_current_campaign_json(path: Path, schema_name: str) -> dict[str, Any]:
    raw = path.read_bytes()
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid UTF-8 JSON: {path}") from error
    if not isinstance(document, dict):
        raise ValueError(f"campaign JSON must contain an object: {path}")
    validate_document(document, schema_name, scientific=True)
    if raw != canonical_json_bytes(document):
        raise ValueError(f"campaign JSON is not canonical: {path}")
    return cast(dict[str, Any], document)


def _assert_disjoint_roots(left: Path, right: Path, *, message: str) -> None:
    for candidate, forbidden in ((left, right), (right, left)):
        try:
            candidate.relative_to(forbidden)
        except ValueError:
            continue
        raise ValueError(message)


def _verify_campaign_directory(
    campaign_root: str | Path,
    *,
    historical_root: str | Path | None = None,
    input_root: str | Path | None = None,
    verification_mode: str | None = None,
    receipts: Mapping[tuple[str, str], VerificationReceipt] | None = None,
) -> dict[str, Any]:
    """Reconcile a campaign, optionally revalidating process-local prepublication receipts."""

    root = _checked_path(campaign_root)
    if not root.is_dir():
        raise ValueError(f"campaign root must be a real directory: {root}")
    summary_path = root / "campaign-summary.json"
    _checked_path(summary_path)
    summary_bytes = summary_path.read_bytes()
    raw_summary = json.loads(summary_bytes.decode("utf-8"))
    if not isinstance(raw_summary, dict):
        raise ValueError("campaign summary must contain an object")
    version = raw_summary.get("schema_version")
    current_bytes: dict[str, bytes] | None = None
    filenames: tuple[str, ...]
    if version == "m2m-campaign-summary-v1":
        if verification_mode not in {None, "archival"}:
            raise ValueError("historical v1 campaign cannot be verified as current semantics")
        summary = cast(dict[str, Any], validate_json_file(summary_path, scientific=True))
        filenames = _CAMPAIGN_FILENAMES_V1
    elif version == "m2m-campaign-summary-v2":
        if verification_mode not in {None, "archival"}:
            raise ValueError("failed historical v1.1 campaign cannot be verified as current semantics")
        summary = cast(dict[str, Any], validate_json_file(summary_path, scientific=True))
        filenames = _CAMPAIGN_FILENAMES_V2
    elif version == CAMPAIGN_CONTRACT:
        if verification_mode not in {None, "current"}:
            raise ValueError("v3 campaign cannot be reinterpreted as an archival v1/v2 package")
        current_bytes = _campaign_bundle_bytes(root)
        if current_bytes["campaign-summary.json"] != summary_bytes:
            raise ValueError("current campaign summary changed before verification")
        summary = _read_current_campaign_json(summary_path, "campaign-summary-v3.schema.json")
        filenames = _CAMPAIGN_FILENAMES_V3
    else:
        raise ValueError(f"unknown campaign summary schema version: {version!r}")
    actual_members = tuple(sorted((path.name for path in root.iterdir()), key=str.encode))
    expected_members = tuple(sorted(filenames, key=str.encode))
    if actual_members != expected_members:
        raise ValueError(
            f"campaign package member set differs; expected={expected_members!r}, actual={actual_members!r}"
        )
    for filename in filenames:
        path = root / filename
        if not path.is_file() or _is_reparse_point(path):
            raise ValueError(f"campaign package member is not a regular file: {filename}")
        payload = path.read_bytes()
        if not payload.endswith(b"\n") or payload.endswith(b"\n\n"):
            raise ValueError(f"campaign text artifact violates the final-LF contract: {filename}")
    _validate_summary_semantics(summary)
    if version == "m2m-campaign-summary-v1":
        if summary["campaign_id"] != BASELINE_CAMPAIGN_ID:
            raise ValueError("archival v1 campaign is not the immutable v1.0.2 ancestor")
        _verify_csv(root / "campaign-matrix.csv", summary, _CAMPAIGN_CSV_FIELDS_V1)
        if _report_bytes_v1(summary) != (root / "campaign-report.md").read_bytes():
            raise ValueError("campaign Markdown report does not agree with v1 summary JSON")
        output_root = _checked_path(historical_root) if historical_root is not None else root.parent.parent
        authenticate_historical_campaign(
            output_root, BASELINE_CAMPAIGN_ID, supplied_summary=summary, summary_path=summary_path
        )
        for cell in summary["cells"]:
            _verify_v1_cell_run_binding(output_root, cell)
        return summary

    if version == "m2m-campaign-summary-v2":
        if summary["campaign_id"] != PARENT_CAMPAIGN_ID:
            raise ValueError("archival v2 campaign is not the immutable failed-v1.1 parent")
        campaign_lineage = validate_json_file(root / "campaign-lineage.json", scientific=True)
        run_lineage = validate_json_file(root / "run-lineage.json", scientific=True)
        _validate_campaign_lineage(campaign_lineage, campaign_id=str(summary["campaign_id"]))
        if run_lineage["campaign_id"] != summary["campaign_id"]:
            raise ValueError("archival run lineage campaign_id does not match summary")
        if run_lineage["parent_campaign_id"] != campaign_lineage["parent_campaign_id"]:
            raise ValueError("archival campaign and run lineage parent IDs differ")
        archive_root = _checked_path(historical_root) if historical_root is not None else root.parent.parent
        authenticate_historical_campaign(
            archive_root, PARENT_CAMPAIGN_ID, supplied_summary=summary, summary_path=summary_path
        )
        for cell in summary["cells"]:
            _verify_v2_archival_cell_run_binding(archive_root, cell)
        parent_summary = load_legacy_parent_campaign(archive_root)
        expected_run_lineage = build_legacy_run_lineage(
            campaign_id=str(summary["campaign_id"]),
            parent_summary=parent_summary,
            new_cells=summary["cells"],
            output_root=archive_root,
        )
        if run_lineage != expected_run_lineage:
            raise ValueError("archival v1.1 run lineage does not reproduce from immutable native artifacts")
        _verify_csv(root / "campaign-matrix.csv", summary, _CAMPAIGN_CSV_FIELDS_V2)
        if _report_bytes(summary) != (root / "campaign-report.md").read_bytes():
            raise ValueError("campaign Markdown report does not agree with archival v1.1 summary JSON")
        return summary

    if historical_root is None or input_root is None:
        raise ValueError("current v3 campaign verification requires separate historical_root and input_root")
    archive_root = _checked_path(historical_root)
    parser_root = _checked_path(input_root)
    output_root = _checked_path(root.parent.parent)
    _assert_disjoint_roots(
        archive_root,
        output_root,
        message="current campaign output and immutable historical roots must be disjoint",
    )
    parent_summary = load_parent_campaign(archive_root)
    ancestor_summary = cast(
        dict[str, Any],
        validate_json_file(
            archive_root / "campaigns" / BASELINE_CAMPAIGN_ID / "campaign-summary.json",
            scientific=True,
        ),
    )
    campaign_lineage = _read_current_campaign_json(root / "campaign-lineage.json", "campaign-lineage-v3.schema.json")
    run_lineage = _read_current_campaign_json(root / "run-lineage.json", "run-lineage-v3.schema.json")
    semantic_summary = _read_current_campaign_json(
        root / "semantic-verification-summary.json",
        "semantic-verification-summary-v3.schema.json",
    )
    implementation_manifest = _read_current_campaign_json(
        root / "scientific-implementation-manifest.json",
        "scientific-implementation-manifest-v1.schema.json",
    )
    profile_digest = _read_current_campaign_json(
        root / "scientific-profile-and-schema-digest.json",
        "scientific-profile-and-schema-digest-v1.schema.json",
    )
    if implementation_manifest != build_scientific_implementation_manifest():
        raise ValueError("campaign implementation manifest does not match the current scientific implementation")
    if profile_digest != _build_profile_and_schema_digest():
        raise ValueError("campaign profile/schema digest record does not match the current scientific identity")
    from .core.custody import ExportContext

    context = ExportContext.open(parser_root)
    expected_campaign_lineage = build_campaign_lineage(
        campaign_id=str(summary["campaign_id"]),
        parser_root=parser_root,
        catalog=context.catalog,
        parent_summary=parent_summary,
        ancestor_summary=ancestor_summary,
        historical_root=archive_root,
    )
    if campaign_lineage != expected_campaign_lineage:
        raise ValueError("v3 campaign lineage does not match the verified historical chain and Parser export")
    current_receipts: dict[tuple[str, str], VerificationReceipt] = {}
    for cell in summary["cells"]:
        pair = (str(cell["method"]), str(cell["subject_id"]))
        current_receipts[pair] = _verify_cell_run_binding(
            output_root,
            cell,
            input_root=parser_root,
            receipt=receipts[pair] if receipts is not None else None,
        )
    expected_semantic_cells = []
    for cell in summary["cells"]:
        pair = (str(cell["method"]), str(cell["subject_id"]))
        receipt = current_receipts[pair]
        run_root = output_root / "runs" / pair[0] / pair[1] / str(cell["run_id"])
        result = revalidate_verification_receipt(receipt, run_root=run_root, input_root=parser_root)
        expected_semantic_cells.append(_semantic_verification_cell(run_root, receipt, result))
    expected_semantic = {
        "schema_version": "m2m-adapter-semantic-verification-summary-v3",
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "campaign_id": summary["campaign_id"],
        "verification_level": "FULL_SEMANTIC_VERIFICATION_PASSED",
        "cell_count": len(expected_semantic_cells),
        "passed_count": len(expected_semantic_cells),
        "requires_input_root_count": 0,
        "failed_count": 0,
        "cells": expected_semantic_cells,
    }
    if semantic_summary != expected_semantic:
        raise ValueError("campaign semantic-verification summary differs from actual independently verified receipts")
    expected_run_lineage = build_run_lineage(
        campaign_id=str(summary["campaign_id"]),
        parent_summary=parent_summary,
        new_cells=summary["cells"],
        historical_root=archive_root,
        output_root=output_root,
        input_root=parser_root,
        receipts=current_receipts,
    )
    if run_lineage != expected_run_lineage:
        raise ValueError("v3 run lineage does not match the exact verified parent/current cells")
    _verify_csv(root / "campaign-matrix.csv", summary, _CAMPAIGN_CSV_FIELDS_V2)
    if _report_bytes(summary) != (root / "campaign-report.md").read_bytes():
        raise ValueError("campaign Markdown report does not agree with v3 summary JSON")
    for cell in summary["cells"]:
        pair = (str(cell["method"]), str(cell["subject_id"]))
        run_root = output_root / "runs" / pair[0] / pair[1] / str(cell["run_id"])
        revalidate_verification_receipt(current_receipts[pair], run_root=run_root, input_root=parser_root)
    if _campaign_bundle_bytes(root) != current_bytes:
        raise ValueError("current campaign bundle bytes changed during verification")
    return summary


def verify_campaign_directory(
    campaign_root: str | Path,
    *,
    historical_root: str | Path | None = None,
    input_root: str | Path | None = None,
    verification_mode: str | None = None,
) -> dict[str, Any]:
    """Freshly verify every run; serialized status summaries never supply verification authority."""

    return _verify_campaign_directory(
        campaign_root, historical_root=historical_root, input_root=input_root, verification_mode=verification_mode
    )


def run_campaign(
    *,
    input_root: str | Path,
    output_root: str | Path,
    historical_root: str | Path,
    methods: Sequence[str] | None = None,
    subjects: Sequence[str] | None = None,
    configuration: dict[str, Any] | None = None,
    command: Sequence[str] = (),
    require_fresh: bool = False,
) -> dict[str, Any]:
    from .core.custody import ExportContext
    from .core.indexes import SubjectIndex

    parser_root = _checked_path(input_root)
    result_root = _checked_path(output_root)
    archive_root = _checked_path(historical_root)
    _assert_disjoint_roots(
        archive_root,
        result_root,
        message="fresh campaign output and immutable historical roots must be disjoint",
    )
    try:
        result_root.relative_to(parser_root)
    except ValueError:
        pass
    else:
        raise ValueError("campaign output root must be outside the Parser export")
    context = ExportContext.open(parser_root)
    declared_methods = list(method_registry())
    declared_subjects = list(context.subject_ids(monolith_only=True))
    requested_methods = list(methods) if methods is not None else declared_methods
    requested_subjects = list(subjects) if subjects is not None else declared_subjects
    if requested_methods != declared_methods:
        raise ValueError("the full campaign requires exactly the seven active methods")
    if requested_subjects != declared_subjects:
        raise ValueError("the full campaign requires the exact five catalog-declared monoliths")
    method_keys = declared_methods
    subject_ids = declared_subjects
    if require_fresh and result_root.exists() and any(result_root.iterdir()):
        raise FileExistsError(f"fresh campaign output root is not empty: {result_root}")
    parent_summary = load_parent_campaign(archive_root)
    ancestor_summary = cast(
        dict[str, Any],
        validate_json_file(
            archive_root / "campaigns" / BASELINE_CAMPAIGN_ID / "campaign-summary.json",
            scientific=True,
        ),
    )
    result_root.mkdir(parents=True, exist_ok=True)

    outcomes: list[AdapterRunOutcome] = []
    for subject_id in subject_ids:
        contract = context.load_subject(subject_id)
        index = SubjectIndex(contract)
        try:
            for method in method_keys:
                outcomes.append(
                    execute_adapter(
                        index=index,
                        method=method,
                        input_root=parser_root,
                        output_root=result_root,
                        configuration=configuration,
                        command=command,
                    )
                )
        finally:
            close = getattr(index, "close", None)
            try:
                if callable(close):
                    close()
            finally:
                del index
                gc.collect()

    receipts: dict[tuple[str, str], VerificationReceipt] = {}
    for outcome in outcomes:
        if outcome.verification_receipt is None:
            raise ValueError(
                f"published campaign run lacks a genuine verification receipt: {outcome.method}/{outcome.subject_id}"
            )
        receipts[(outcome.method, outcome.subject_id)] = outcome.verification_receipt
    cells = [row.as_record() for row in outcomes]
    observed_terminal_counts = Counter(row.terminal for row in outcomes)
    terminal_counts = {terminal: observed_terminal_counts.get(terminal, 0) for terminal in _GOVERNED_TERMINALS}
    emitted = sum(
        terminal_counts.get(terminal, 0) for terminal in ("EMITTED_VALIDATED_INPUT", "EMITTED_EXPLICIT_ADAPTED_INPUT")
    )
    unsupported = terminal_counts.get("UNSUPPORTED_MANDATORY_EVIDENCE", 0)
    summary = {
        "schema_version": CAMPAIGN_CONTRACT,
        "campaign_id": _campaign_id(outcomes),
        "adapter_version": CURRENT_ADAPTER_VERSION,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "scientific_profile_sha256": current_scientific_profile_sha256(),
        "authority_status": AUTHORITY_STATUS,
        "historical_parent_campaign_id": PARENT_CAMPAIGN_ID,
        "historical_parent_readiness_status": FAILED_PARENT_READINESS_STATUS,
        "method_count": len(method_keys),
        "subject_count": len(subject_ids),
        "expected_cell_count": 35,
        "observed_cell_count": len(outcomes),
        "terminal_counts": terminal_counts,
        "emitted_count": emitted,
        "unsupported_count": unsupported,
        "unaccounted_count": 35 - len(outcomes),
        "cells": cells,
    }
    validate_document(summary, "campaign-summary-v3.schema.json", scientific=True)
    _validate_summary_semantics(summary)
    campaign_lineage = build_campaign_lineage(
        campaign_id=str(summary["campaign_id"]),
        parser_root=parser_root,
        catalog=context.catalog,
        parent_summary=parent_summary,
        ancestor_summary=ancestor_summary,
        historical_root=archive_root,
    )
    run_lineage = build_run_lineage(
        campaign_id=str(summary["campaign_id"]),
        parent_summary=parent_summary,
        new_cells=cells,
        historical_root=archive_root,
        output_root=result_root,
        input_root=parser_root,
        receipts=receipts,
    )
    semantic_verification = _build_semantic_verification_summary(
        campaign_id=str(summary["campaign_id"]),
        outcomes=outcomes,
        input_root=parser_root,
        receipts=receipts,
    )
    implementation_manifest = build_scientific_implementation_manifest()
    validate_document(
        implementation_manifest,
        "scientific-implementation-manifest-v1.schema.json",
        scientific=True,
    )
    profile_and_schema_digest = _build_profile_and_schema_digest()
    campaign_parent = _checked_path(result_root / "campaigns")
    campaign_parent.mkdir(parents=True, exist_ok=True)
    _checked_path(campaign_parent)
    campaign_root = _checked_path(campaign_parent / str(summary["campaign_id"]))
    staging = Path(tempfile.mkdtemp(prefix=f".{summary['campaign_id']}.staging-", dir=campaign_parent))
    try:
        write_json(staging / "campaign-summary.json", summary)
        write_json(staging / "campaign-lineage.json", campaign_lineage)
        write_json(staging / "run-lineage.json", run_lineage)
        write_json(staging / "semantic-verification-summary.json", semantic_verification)
        write_json(staging / "scientific-implementation-manifest.json", implementation_manifest)
        write_json(staging / "scientific-profile-and-schema-digest.json", profile_and_schema_digest)
        write_csv(
            staging / "campaign-matrix.csv",
            (
                {field: _csv_cell_value(cell, field, explicit_null=True) for field in _CAMPAIGN_CSV_FIELDS_V2}
                for cell in cells
            ),
            list(_CAMPAIGN_CSV_FIELDS_V2),
        )
        _write_report(staging / "campaign-report.md", summary)
        staged_summary = json.loads((staging / "campaign-summary.json").read_text(encoding="utf-8"))
        validate_document(staged_summary, "campaign-summary-v3.schema.json", scientific=True)
        if staged_summary != summary:
            raise ValueError("staged campaign summary changed during serialization")
        staged_bytes = _campaign_bundle_bytes(staging)
        _verify_campaign_directory(
            staging,
            historical_root=archive_root,
            input_root=parser_root,
            verification_mode="current",
            receipts=receipts,
        )

        if campaign_root.exists() or campaign_root.is_symlink():
            if not campaign_root.is_dir() or campaign_root.is_symlink():
                raise FileExistsError(f"existing campaign package is not a real directory: {campaign_root}")
            verify_campaign_directory(
                campaign_root,
                historical_root=archive_root,
                input_root=parser_root,
                verification_mode="current",
            )
            existing_members = tuple(sorted((path.name for path in campaign_root.iterdir()), key=str.encode))
            expected_members = tuple(sorted(_CAMPAIGN_FILENAMES_V3, key=str.encode))
            if existing_members != expected_members:
                raise FileExistsError(
                    "existing campaign package member set differs; "
                    f"expected={expected_members!r}, actual={existing_members!r}"
                )
            for filename in _CAMPAIGN_FILENAMES_V3:
                existing_path = campaign_root / filename
                if not existing_path.is_file() or _is_reparse_point(existing_path):
                    raise FileExistsError(f"existing campaign member is not a regular file: {filename}")
                if existing_path.read_bytes() != (staging / filename).read_bytes():
                    raise FileExistsError(f"existing campaign artifact bytes differ: {filename}")
            _revalidate_campaign_publication(
                staging, staged_bytes, outcomes=outcomes, receipts=receipts, input_root=parser_root
            )
            if _campaign_bundle_bytes(campaign_root) != staged_bytes:
                raise FileExistsError("existing campaign bundle changed during verification")
            _discard_campaign_staging(staging, campaign_parent, str(summary["campaign_id"]))
            return summary
        _revalidate_campaign_publication(
            staging, staged_bytes, outcomes=outcomes, receipts=receipts, input_root=parser_root
        )
        _checked_path(campaign_parent)
        _checked_path(campaign_root)
        _checked_path(staging)
        os.replace(staging, campaign_root)
    except BaseException as error:
        try:
            _discard_campaign_staging(staging, campaign_parent, str(summary["campaign_id"]))
        except Exception as cleanup_error:
            error.add_note(f"Private campaign staging retained because cleanup custody failed: {cleanup_error}")
        raise
    return summary
