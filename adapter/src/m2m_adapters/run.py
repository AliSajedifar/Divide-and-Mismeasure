from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .core.contracts import AdapterError, AdapterResult, MethodSpec, SubjectContract, Terminal
from .core.governance import (
    SCIENTIFIC_CLAIM_FIELDS,
    build_artifact_records,
    build_coverage_summary,
    build_entity_order_manifest,
    build_execution_record,
    build_loss_ledger,
    build_mapping_ledger,
    build_run_manifest,
    build_transformation_manifest,
    deterministic_run_id,
    parser_identity_from_subject,
    write_governance_documents,
)

if TYPE_CHECKING:
    from .go_adapter.campaign import GoRunOutcome
from .core.profile import (
    LOSS_CONTRACT,
    MAPPING_CONTRACT,
    RUN_CONTRACT,
    SCIENTIFIC_PROFILE_ID,
    STRUCTURED_FAILURE_CONTRACT,
    TRANSFORMATION_CONTRACT,
    identity_digests,
)
from .core.publication import (
    AtomicRunDirectory,
    VerificationReceipt,
    revalidate_verification_receipt,
    scientific_set_digest,
    verify_run_directory,
    verify_run_with_receipt,
)
from .core.requirements import (
    _ContractView,
    build_requirement_status_inventory,
    canonicalize_loss_rows,
    derive_requirement_summary,
    expected_projection_loss_multiset,
)
from .core.scientific import NATIVE_GAP_SCOPE, build_scientific_claim, native_gap_policy, scope_loss_entries
from .core.serialization import write_json
from .core.stopwords import StopwordResourceError
from .core.upstream_scope import measure_upstream_scope
from .registry import get_method

SUCCESS_TERMINALS = {
    Terminal.EMITTED_VALIDATED_INPUT,
    Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
    Terminal.UNSUPPORTED_MANDATORY_EVIDENCE,
}


class StaleCacheIdentityConflict(RuntimeError):
    """An existing run directory does not exactly match its current identity."""

    code = "STALE_CACHE_IDENTITY_CONFLICT"


@dataclass(frozen=True)
class AdapterRunOutcome:
    method: str
    subject_id: str
    adapter_id: str
    treatment_id: str
    terminal: str
    run_id: str
    run_root: Path
    artifacts: tuple[str, ...]
    scientific_claim: dict[str, Any]
    failure_code: str | None
    scientific_checksum: str
    scientific_profile_id: str
    scientific_profile_sha256: str
    operational_duration_millis: int
    verification_receipt: VerificationReceipt | None = None

    @property
    def process_success(self) -> bool:
        return Terminal(self.terminal) in SUCCESS_TERMINALS

    def as_record(self) -> dict[str, Any]:
        return {
            "adapter_id": self.adapter_id,
            "artifacts": list(self.artifacts),
            "failure_code": self.failure_code,
            "method": self.method,
            "operational_duration_millis": self.operational_duration_millis,
            "run_id": self.run_id,
            "scientific_checksum": self.scientific_checksum,
            "scientific_profile_id": self.scientific_profile_id,
            "scientific_profile_sha256": self.scientific_profile_sha256,
            "subject_id": self.subject_id,
            "terminal": self.terminal,
            "treatment_id": self.treatment_id,
            **self.scientific_claim,
        }


def _run_id(
    contract: SubjectContract,
    method: str,
    configuration: dict[str, Any],
    identity: dict[str, str],
) -> str:
    spec = get_method(method)
    manifest = contract.manifest
    semantic = manifest["semantic"]
    return deterministic_run_id(
        adapter_id=spec.adapter_id,
        adapter_version=spec.adapter_version,
        treatment_id=spec.treatment_id,
        subject_id=str(manifest["subject_id"]),
        repository_identity=str(manifest["repository_identity"]),
        repository_revision=str(manifest["repository_revision"]),
        repository_tree=str(manifest["repository_tree"]),
        canonical_sha256=str(semantic["canonical_sha256"]),
        extension_sha256=str(semantic["extension_sha256"]),
        configuration=configuration,
        contract_version=RUN_CONTRACT,
        scientific_profile_id=SCIENTIFIC_PROFILE_ID,
        scientific_profile_sha256=identity["scientific_profile_sha256"],
        method=method,
        treatment_version=spec.treatment_version,
        parser_identity=parser_identity_from_subject(contract),
        identity_digests=identity,
    )


def _load_outcome(
    run_root: Path,
    *,
    method: str,
    spec: MethodSpec,
    subject_id: str,
    run_id: str,
    expected_root: Path,
    input_root: Path | None = None,
    identity: dict[str, str],
    verification_receipt: VerificationReceipt | None = None,
) -> AdapterRunOutcome:
    if input_root is not None:
        if verification_receipt is None:
            _, verification_receipt = verify_run_with_receipt(run_root, input_root=input_root)
        else:
            revalidate_verification_receipt(verification_receipt, run_root=run_root, input_root=input_root)
    else:
        verify_run_directory(run_root)
    import json

    run_manifest = json.loads((run_root / "run-manifest.json").read_text(encoding="utf-8"))
    expected_identity = {
        "adapter_id": spec.adapter_id,
        "adapter_version": spec.adapter_version,
        "run_id": run_id,
        "schema_version": RUN_CONTRACT,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "scientific_profile_sha256": identity["scientific_profile_sha256"],
        "method": method,
        "treatment_version": spec.treatment_version,
        "treatment_id": spec.treatment_id,
    }
    expected_identity.update({key: value for key, value in identity.items() if key != "scientific_profile_sha256"})
    mismatches = {
        key: {"expected": expected, "observed": run_manifest.get(key)}
        for key, expected in expected_identity.items()
        if run_manifest.get(key) != expected
    }
    observed_subject = run_manifest.get("subject", {}).get("subject_id")
    if observed_subject != subject_id:
        mismatches["subject_id"] = {"expected": subject_id, "observed": observed_subject}
    resolved_root = run_root.resolve()
    if resolved_root != expected_root.resolve():
        mismatches["run_root"] = {"expected": str(expected_root.resolve()), "observed": str(resolved_root)}
    if run_root.name != run_id:
        mismatches["run_root_basename"] = {"expected": run_id, "observed": run_root.name}
    if run_root.parent.name != subject_id or run_root.parent.parent.name != method:
        mismatches["run_root_cell"] = {
            "expected": f"{method}/{subject_id}",
            "observed": f"{run_root.parent.parent.name}/{run_root.parent.name}",
        }
    if mismatches:
        raise ValueError(f"verified run package is not bound to the requested cell: {mismatches}")
    execution = json.loads((run_root / "execution-record.json").read_text(encoding="utf-8"))
    failure_path = run_root / "structured-failure.json"
    failure = json.loads(failure_path.read_text(encoding="utf-8")) if failure_path.is_file() else None
    return AdapterRunOutcome(
        verification_receipt=verification_receipt,
        method=method,
        subject_id=str(run_manifest["subject"]["subject_id"]),
        adapter_id=str(run_manifest["adapter_id"]),
        treatment_id=str(run_manifest["treatment_id"]),
        terminal=str(run_manifest["terminal"]),
        run_id=str(run_manifest["run_id"]),
        run_root=run_root,
        artifacts=tuple(run_manifest["scientific_artifacts"]),
        scientific_claim={field: run_manifest[field] for field in SCIENTIFIC_CLAIM_FIELDS},
        failure_code=str(failure["code"]) if failure else None,
        scientific_checksum=scientific_set_digest(run_root),
        scientific_profile_id=str(run_manifest["scientific_profile_id"]),
        scientific_profile_sha256=str(run_manifest["scientific_profile_sha256"]),
        operational_duration_millis=int(execution["duration_millis"]),
    )


def _failure_result(
    method: str,
    subject_id: str,
    terminal: Terminal,
    code: str,
    message: str,
    diagnostics: list[dict[str, Any]] | None = None,
) -> AdapterResult:
    from .adapters.base import loss_entry

    spec = get_method(method)
    failure = {
        "schema_version": STRUCTURED_FAILURE_CONTRACT,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "terminal": terminal.value,
        "code": code,
        "adapter_id": spec.adapter_id,
        "treatment_id": spec.treatment_id,
        "subject_id": subject_id,
        "message": message,
        "failed_requirement_ids": [item for item, _ in expected_projection_loss_multiset(method).elements()],
        "missing_or_invalid_evidence": ["successful governed Adapter transformation"],
        "prohibited_substitutions_avoided": [
            "No name-based identity repair was attempted.",
            "No missing Parser fact or native artifact was fabricated.",
        ],
        "emitted_native_artifact": False,
        "requirement_status_path": "requirement-status.json",
        "loss_ids": [],
        "parser_diagnostics": (diagnostics or [{"message": message}])
        if terminal == Terminal.INVALID_PARSER_PACKAGE
        else [],
    }
    invalid_parser = terminal == Terminal.INVALID_PARSER_PACKAGE
    contract_view = _ContractView.open()
    losses = [
        loss_entry(
            spec,
            subject_id,
            requirement_id,
            "governed Parser package and evaluated method evidence",
            f"unmaterialized native requirement {requirement_id}",
            loss_type,
            str(contract_view.atom_for_loss(method, requirement_id, loss_type)["severity_rule"]),
            "UNKNOWN",
            terminal,
            affected=None,
            denominator=None,
            null_reason=(
                "The invalid Parser package prevented establishment of this requirement's affected and denominator counts."
                if invalid_parser
                else "The governed terminal occurred before this requirement's affected and denominator counts could be established."
            ),
            preserved="The exact required atom and terminal are retained without inventing a zero or partial artifact.",
            missing="A validated native representation of this atomic method requirement.",
            method_consequence="The cell cannot proceed to a method runner.",
            study_consequence="The atomic gap remains explicit in the governed failure inventory.",
            mapping_status="UNSUPPORTED",
            loss_scope="PARSER_TO_TREATMENT_PROJECTION",
        )
        for requirement_id, loss_type in expected_projection_loss_multiset(method).elements()
    ]
    return AdapterResult(
        terminal=terminal,
        entity_kind="NONE",
        entities=[],
        native_artifacts=["structured-failure.json"],
        loss_entries=losses,
        failure=failure,
        coverage_overrides={},
        limitations=["No partial native artifact is published after an Adapter exception."],
    )


def _promote_native_work(native_work: Path, staging: Path) -> None:
    for child in sorted(native_work.iterdir(), key=lambda path: path.name.encode("utf-8")):
        destination = staging / child.name
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(f"native artifact collides with staging member: {child.name}")
        os.replace(child, destination)
    native_work.rmdir()


def _default_candidate_count(index: Any, result: AdapterResult) -> int:
    if result.entity_kind == "EXECUTABLE":
        return len(index.executables())
    return len(index.types())


def _normalize_structured_failure(
    source: dict[str, Any],
    *,
    result: AdapterResult,
    spec: MethodSpec,
    subject_id: str,
    requirement_status: dict[str, Any],
    loss_ledger: dict[str, Any],
) -> dict[str, Any]:
    failed_ids = [
        str(row["requirement_id"])
        for row in requirement_status["entries"]
        if row["disposition"] not in {"SATISFIED", "NOT_APPLICABLE"}
    ]
    missing = source.get("missing_or_invalid_evidence")
    if not isinstance(missing, list):
        missing = [*source.get("missing_requirements", []), *source.get("evidence", [])]
    diagnostics = source.get("parser_diagnostics", [])
    return {
        "schema_version": STRUCTURED_FAILURE_CONTRACT,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "terminal": result.terminal.value,
        "code": str(source.get("code", result.terminal.value)),
        "adapter_id": spec.adapter_id,
        "treatment_id": spec.treatment_id,
        "subject_id": subject_id,
        "message": str(source.get("message", "Governed Adapter failure.")),
        "failed_requirement_ids": sorted(set(failed_ids), key=lambda value: value.encode("utf-8")),
        "missing_or_invalid_evidence": [str(item) for item in missing],
        "prohibited_substitutions_avoided": [
            str(item)
            for item in source.get(
                "prohibited_substitutions_avoided",
                [
                    "No name-based identity repair was attempted.",
                    "No missing Parser or native evidence was fabricated.",
                ],
            )
        ],
        "emitted_native_artifact": False,
        "requirement_status_path": "requirement-status.json",
        "loss_ids": [str(row["loss_id"]) for row in loss_ledger["entries"]],
        "parser_diagnostics": [dict(item) for item in diagnostics if isinstance(item, dict)],
    }


def _write_result_documents(
    *,
    staging: Path,
    result: AdapterResult,
    index: Any,
    method: str,
    spec: MethodSpec,
    contract: SubjectContract,
    config: dict[str, Any],
    run_id: str,
    start: datetime,
    input_root: Path,
    output_root: Path,
    command: Sequence[str],
    operational_notes: list[str],
    identity: dict[str, str],
) -> None:
    from .adapters.base import loss_entry

    subject_id = contract.subject_id
    terminal_exit = 0 if result.terminal in SUCCESS_TERMINALS else 2
    overrides = dict(result.coverage_overrides)
    parser_candidates = int(overrides.get("parser_candidate_entities", _default_candidate_count(index, result)))
    admitted = len(result.entities)
    excluded = int(overrides.get("adapter_excluded_entities", max(0, parser_candidates - admitted)))
    collision_count = int(overrides.get("collision_affected_entities", len(result.collision_affected_ids)))
    isolated = int(overrides.get("isolated_entities", len(result.isolated_ids)))
    entity_manifest = build_entity_order_manifest(
        subject_id=subject_id,
        entity_kind=result.entity_kind,
        entities=result.entities,
        isolated_ids=result.isolated_ids,
        collision_affected_ids=result.collision_affected_ids,
        ordering_rule=result.entity_ordering_rule,
        preserve_input_order=result.preserve_entity_order,
    )
    mapping_ledger = build_mapping_ledger(
        adapter_id=spec.adapter_id,
        treatment_id=spec.treatment_id,
        subject_id=subject_id,
        entries=result.mapping_entries,
        schema_version=MAPPING_CONTRACT,
    )
    default_native_row_expectations = (
        admitted
        if result.terminal in {Terminal.EMITTED_VALIDATED_INPUT, Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT}
        else None
    )
    native_row_expectations_value = overrides.get(
        "native_row_expectations",
        default_native_row_expectations,
    )
    native_row_expectations = None if native_row_expectations_value is None else int(native_row_expectations_value)
    scoped_losses = scope_loss_entries(result.loss_entries)
    native_policy = native_gap_policy(method, result.terminal)
    scoped_losses.append(
        loss_entry(
            spec,
            subject_id,
            f"{spec.adapter_id}-NATIVE-CONDITION-FIDELITY",
            "final requirements closure and registered adapted treatment",
            "pinned current-repository native scientific input condition",
            "NATIVE_CONDITION_FIDELITY_GAP",
            native_policy.severity,
            native_policy.evidence_basis,
            result.terminal,
            affected=None,
            denominator=None,
            null_reason=(
                "The native producer universe was not generated and compared; affected and denominator counts "
                "are therefore unknown and must remain null."
            ),
            preserved="The selected Parser-adapted treatment and its exact evidence boundary are explicit.",
            missing=native_policy.reason,
            method_consequence="Native-condition equivalence is not established by Adapter success.",
            study_consequence=(
                "Interpret this cell only at its declared adapted claim level; do not report it as a "
                "native-equivalent run."
            ),
            mapping_status=(
                "UNSUPPORTED" if result.terminal == Terminal.UNSUPPORTED_MANDATORY_EVIDENCE else "UNVERIFIED"
            ),
            operational_mandatoryity="OPTIONAL",
            loss_scope=NATIVE_GAP_SCOPE,
        )
    )
    scoped_losses = canonicalize_loss_rows(method, scoped_losses)
    loss_ledger = build_loss_ledger(scoped_losses, schema_version=LOSS_CONTRACT)
    from .core.requirement_evidence import collect_requirement_observations

    requirement_metrics = collect_requirement_observations(method, index, result, staging)
    requirement_metrics.update(cast(dict[str, dict[str, Any]], overrides.get("requirement_metrics", {})))
    requirement_status = build_requirement_status_inventory(
        method_key=method,
        subject_id=subject_id,
        terminal=result.terminal,
        parser_candidate_entities=parser_candidates,
        adapter_admitted_entities=admitted,
        evidence_metrics=requirement_metrics,
        failure_reason=str(result.failure["message"]) if result.failure is not None else None,
    )
    requirement_summary = derive_requirement_summary(requirement_status["entries"], result.terminal)
    if result.failure is not None:
        failure = _normalize_structured_failure(
            result.failure,
            result=result,
            spec=spec,
            subject_id=subject_id,
            requirement_status=requirement_status,
            loss_ledger=loss_ledger,
        )
        write_json(staging / "structured-failure.json", failure)
    artifact_records = build_artifact_records(staging, result.native_artifacts)
    scientific_claim = build_scientific_claim(
        method=method,
        spec=spec,
        terminal=result.terminal,
        parser_candidate_entities=parser_candidates,
        adapter_admitted_entities=admitted,
        native_row_expectations=native_row_expectations,
        collision_affected_entities=collision_count,
        loss_entries=scoped_losses,
    )
    for dimension in ("projection", "native_condition_gap"):
        maximum = requirement_summary[
            f"{dimension}_loss_max" if dimension == "projection" else "native_condition_gap_max"
        ]
        candidates = [
            str(row["evidence_basis"])
            for row in requirement_status["entries"]
            if (row["input_category"] == "NATIVE_GAP") == (dimension == "native_condition_gap")
            and row["observed_severity"] == maximum
        ]
        basis = candidates[0] if candidates else "UNKNOWN"
        scientific_claim[f"{dimension}_loss_max" if dimension == "projection" else "native_condition_gap_max"] = maximum
        scientific_claim[
            f"{dimension}_loss_evidence_basis" if dimension == "projection" else "native_condition_gap_evidence_basis"
        ] = basis
    scientific_claim["projection_loss_reason"] = (
        "Derived from the exact per-run atomic requirement dispositions; the loss ledger supplies supporting rows."
    )
    scientific_claim["native_condition_gap_reason"] = (
        "Derived from the exact per-run native-gap requirement dispositions; unknown and not-evaluated states are explicit."
    )
    run_manifest = build_run_manifest(
        subject=contract,
        configuration=config,
        terminal=result.terminal,
        scientific_artifacts=result.native_artifacts,
        limitations=result.limitations,
        spec=spec,
        run_id=run_id,
        scientific_claim=scientific_claim,
        scientific_profile_id=SCIENTIFIC_PROFILE_ID,
        scientific_profile_sha256=identity["scientific_profile_sha256"],
        identity_digests=identity,
    )
    coverage = build_coverage_summary(
        subject_id=subject_id,
        parser_candidate_entities=parser_candidates,
        adapter_admitted_entities=admitted,
        adapter_excluded_entities=excluded,
        collision_affected_entities=collision_count,
        native_row_expectations=native_row_expectations,
        native_row_expectations_null_reason=(
            None
            if native_row_expectations is not None
            else "No native rows exist because this Adapter terminal did not emit a native artifact."
        ),
        isolated_entities=isolated,
        resolution_terminal_counts=index.resolution_counts(),
        loss_entries=scoped_losses,
        scientific_claim=scientific_claim,
        requirement_summary=requirement_summary,
        terminal=result.terminal,
        upstream_scope=measure_upstream_scope(contract),
    )
    source_materialization = (
        "GOVERNED"
        if method in {"mo2om", "data-centric"}
        and result.terminal in {Terminal.EMITTED_VALIDATED_INPUT, Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT}
        else "NOT_USED"
    )
    transformation = build_transformation_manifest(
        adapter_id=spec.adapter_id,
        treatment_id=spec.treatment_id,
        subject_id=subject_id,
        operations=result.operations,
        artifacts=artifact_records,
        source_materialization=source_materialization,
        method_native_preprocessing="RUNNER_PERMITTED",
        schema_version=TRANSFORMATION_CONTRACT,
    )
    end = datetime.now(UTC)
    execution = build_execution_record(
        start_utc=start,
        end_utc=end,
        input_root=input_root,
        output_root=output_root,
        command=list(command) or list(sys.argv),
        process_exit_code=terminal_exit,
        notes=operational_notes,
    )
    write_governance_documents(
        staging,
        {
            "adapter-loss-ledger.json": loss_ledger,
            "coverage-summary.json": coverage,
            "entity-order-manifest.json": entity_manifest,
            "execution-record.json": execution,
            "parser-native-mapping-ledger.json": mapping_ledger,
            "requirement-status.json": requirement_status,
            "run-manifest.json": run_manifest,
            "transformation-manifest.json": transformation,
        },
    )


def execute_adapter(
    *,
    index: Any,
    method: str,
    input_root: Path,
    output_root: Path,
    configuration: dict[str, Any] | None = None,
    command: Sequence[str] = (),
    verify_semantics: bool = True,
) -> AdapterRunOutcome:
    """Run one thin Adapter and atomically publish one governed terminal package."""

    from .adapters import ADAPTERS

    if not verify_semantics:
        raise ValueError("current run publication and cache reuse require independent semantic verification")
    from .core.custody import assert_no_reparse_ancestors

    assert_no_reparse_ancestors(input_root)
    assert_no_reparse_ancestors(output_root, allow_missing=True)
    config = dict(configuration or {})
    identity = identity_digests()
    spec = get_method(method)
    contract: SubjectContract = index.contract
    selected_mode = "selected_parser_identity" in contract.manifest
    from .core.operational import phase

    subject_id = contract.subject_id
    run_id = _run_id(contract, method, config, identity)
    relative = Path("runs") / method / subject_id / run_id
    final_root = output_root.resolve() / relative
    if final_root.is_dir():
        try:
            return _load_outcome(
                final_root,
                method=method,
                spec=spec,
                subject_id=subject_id,
                run_id=run_id,
                expected_root=final_root,
                input_root=input_root if verify_semantics else None,
                identity=identity,
            )
        except StopwordResourceError:
            raise
        except Exception as error:
            raise StaleCacheIdentityConflict(
                f"STALE_CACHE_IDENTITY_CONFLICT: existing run package is not an exact reusable current package: {final_root}"
            ) from error

    start = datetime.now(UTC)
    operational_notes: list[str] = []
    manager = AtomicRunDirectory(
        output_root,
        relative.as_posix(),
        forbidden_roots=(input_root, contract.root),
        semantic_input_root=input_root if verify_semantics else None,
    )
    try:
        with manager as staging:
            if selected_mode:
                phase("TRANSFORM")
            native_work = staging / "_native_work"
            native_work.mkdir()
            try:
                adapter_type = cast(Any, ADAPTERS[method])
                adapter = adapter_type(spec)
                result = adapter.adapt(index, native_work, config)
            except StopwordResourceError:
                raise
            except AdapterError as error:
                shutil.rmtree(native_work)
                result = _failure_result(
                    method, subject_id, error.terminal, error.code, str(error), getattr(error, "diagnostics", None)
                )
                operational_notes.append(f"{type(error).__name__}: {error}")
            except Exception as error:
                if isinstance(error, MemoryError) and "selected_parser_identity" in contract.manifest:
                    raise
                shutil.rmtree(native_work)
                result = _failure_result(
                    method,
                    subject_id,
                    Terminal.LOSS_POLICY_VIOLATION,
                    "UNEXPECTED_ADAPTER_EXCEPTION",
                    f"Adapter raised {type(error).__name__}; diagnostic detail is confined to execution-record.json.",
                )
                operational_notes.append(f"{type(error).__name__}: {error}")
            else:
                _promote_native_work(native_work, staging)

            if selected_mode:
                phase("WRITER_GOVERNANCE")
            _write_result_documents(
                staging=staging,
                result=result,
                index=index,
                method=method,
                spec=spec,
                contract=contract,
                config=config,
                run_id=run_id,
                start=start,
                input_root=input_root,
                output_root=output_root,
                command=command,
                operational_notes=operational_notes,
                identity=identity,
            )
            if "selected_parser_identity" in contract.manifest:
                # No writer indexes/large result lists survive into the fresh
                # independent reconstruction. close() permits lazy reuse.
                index.close()
                del result
                phase("INDEPENDENT_VERIFICATION")
    except Exception:
        # A failed scientific validation cannot become a self-attested fallback
        # package. AtomicRunDirectory has discarded its unpublished staging tree.
        raise
    if manager.published_path is None:
        raise RuntimeError("atomic run manager returned without a published path")
    return _load_outcome(
        manager.published_path,
        verification_receipt=manager.verification_receipt,
        method=method,
        spec=spec,
        subject_id=subject_id,
        run_id=run_id,
        expected_root=final_root,
        input_root=input_root if verify_semantics else None,
        identity=identity,
    )


def run_adapter(
    *,
    input_root: str | Path,
    output_root: str | Path,
    method: str,
    subject_id: str,
    configuration: dict[str, Any] | None = None,
    command: Sequence[str] = (),
    verify_semantics: bool = True,
    input_mode: str = "export-v1",
) -> AdapterRunOutcome | GoRunOutcome:
    if input_mode.startswith("go-"):
        from .go_adapter.campaign import run_native_adapter

        return run_native_adapter(
            input_root=Path(input_root),
            output_root=Path(output_root),
            method=method,
            subject_id=subject_id,
            configuration=configuration,
            command=command,
            input_mode=input_mode,
            verify_semantics=verify_semantics,
        )

    from .core.custody import assert_no_reparse_ancestors
    from .core.indexes import SubjectIndex
    from .core.selected import open_input_context

    assert_no_reparse_ancestors(Path(input_root))
    assert_no_reparse_ancestors(Path(output_root), allow_missing=True)
    root = Path(input_root).resolve()
    context = open_input_context(root, input_mode)
    contract = context.load_subject(subject_id)
    index = SubjectIndex(contract)
    try:
        return execute_adapter(
            index=index,
            method=method,
            input_root=root,
            output_root=Path(output_root).resolve(),
            configuration=configuration,
            command=command,
            verify_semantics=verify_semantics,
        )
    finally:
        close = getattr(index, "close", None)
        if callable(close):
            close()


class SelectedSubjectSession:
    """Public serial selected-subject API; one authenticated writer intake.

    Each publication still creates a fresh independent verification context.
    The writer context never supplies a PASS or a reconstructed index to it.
    """

    def __init__(self, input_root: Path, subject_id: str) -> None:
        from .core.indexes import SubjectIndex
        from .core.selected import SelectedPackageContext

        self.root = input_root.resolve(strict=True)
        self.context = SelectedPackageContext.open(self.root)
        self.index = SubjectIndex(self.context.load_subject(subject_id))

    def run(self, method: str, output_root: Path, *, command: Sequence[str] = ()) -> AdapterRunOutcome:
        self.context.check_current()
        try:
            return execute_adapter(
                index=self.index, method=method, input_root=self.root, output_root=output_root, command=command
            )
        finally:
            self.index.close()

    def close(self) -> None:
        self.index.close()
