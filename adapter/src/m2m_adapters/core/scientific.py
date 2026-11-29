"""Scientific claim adjudication for current Adapter metadata.

The functions in this module deliberately keep treatment-to-native fidelity
separate from losses incurred while projecting the frozen Parser export into a
selected adapted treatment.  They are policy, not method-runner claims.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .contracts import MethodSpec, Terminal
from .governance import SEVERITY_ORDER

PROJECTION_SCOPE = "PARSER_TO_TREATMENT_PROJECTION"
NATIVE_GAP_SCOPE = "NATIVE_CONDITION_FIDELITY_GAP"

_BASIS_PRIORITY = {
    "MEASURED": 0,
    "STRUCTURALLY_IMPLIED": 1,
    "NATIVE_PARITY_UNVERIFIED": 2,
    "SAMPLE_NOT_EXERCISED": 3,
    "UNKNOWN": 4,
}


@dataclass(frozen=True)
class NativeGapPolicy:
    claim_level: str
    severity: str
    evidence_basis: str
    reason: str


_POLICIES: dict[str, NativeGapPolicy] = {
    "rldec": NativeGapPolicy(
        claim_level="PARSER_ADAPTED",
        severity="S3_HIGH",
        evidence_basis="NATIVE_PARITY_UNVERIFIED",
        reason=(
            "The selected eight-family Parser projection was validated, but its entity/corpus universe "
            "and composite interaction carriers were not produced by and directly compared with the "
            "pinned current RLDec native producer."
        ),
    ),
    "mo2om": NativeGapPolicy(
        claim_level="PARSER_ADAPTED",
        severity="S3_HIGH",
        evidence_basis="NATIVE_PARITY_UNVERIFIED",
        reason=(
            "The Adapter emitted governed combined source and measured its Parser-derived declaration "
            "preflight inventory. Native parsing, native source corpus, pretty-printing, heuristic graph "
            "construction, and UniXcoder conditions were not executed or compared by the Adapter."
        ),
    ),
    "msextractor": NativeGapPolicy(
        claim_level="PARSER_ADAPTED",
        severity="S3_HIGH",
        evidence_basis="NATIVE_PARITY_UNVERIFIED",
        reason=(
            "The Parser-derived call and TF-IDF matrices were validated, but their universe and values were "
            "not produced by and directly compared with the pinned MSExtractor native producer/database path."
        ),
    ),
    "hierdec": NativeGapPolicy(
        claim_level="PARSER_ADAPTED",
        severity="S3_HIGH",
        evidence_basis="NATIVE_PARITY_UNVERIFIED",
        reason=(
            "The static Parser-derived calls, TF-IDF atoms, and ordering were validated, but were not produced "
            "by and directly compared with the pinned HierDec native producer and corpus condition."
        ),
    ),
    "magnet": NativeGapPolicy(
        claim_level="PARSER_ADAPTED_ABLATION",
        severity="S4_CRITICAL",
        evidence_basis="STRUCTURALLY_IMPLIED",
        reason=(
            "The frozen Parser profile contains no native KDM carrier or learned model-feature input; the "
            "selected Parser-FRDG adjacency-only treatment is therefore an explicit ablation, not the pinned "
            "MAGNET KDM-path native condition."
        ),
    ),
    "data-centric": NativeGapPolicy(
        claim_level="PARSER_ADAPTED_FEASIBILITY",
        severity="S4_CRITICAL",
        evidence_basis="STRUCTURALLY_IMPLIED",
        reason=(
            "The frozen profile can support only explicit ORM table/document relationship feasibility and does "
            "not contain the authoritative database schema, foreign-key, or runtime database condition used by "
            "the native Data-Centric process."
        ),
    ),
    "monoembed": NativeGapPolicy(
        claim_level="PARSER_ADAPTED",
        severity="S3_HIGH",
        evidence_basis="NATIVE_PARITY_UNVERIFIED",
        reason=(
            "The Adapter emits declaration-slice typeData documents, but the pinned native document producer's "
            "entity universe and model-facing document condition were not directly reproduced and compared."
        ),
    ),
}


def native_gap_policy(method: str, terminal: Terminal | str) -> NativeGapPolicy:
    """Return the authority-reconciled native-condition policy for one cell."""

    policy = _POLICIES[method]
    terminal_value = terminal.value if isinstance(terminal, Terminal) else str(terminal)
    if terminal_value == Terminal.UNSUPPORTED_MANDATORY_EVIDENCE.value:
        return NativeGapPolicy(
            claim_level="UNSUPPORTED_BY_FROZEN_PROFILE",
            severity="S4_CRITICAL",
            evidence_basis="STRUCTURALLY_IMPLIED",
            reason=(
                "The frozen Parser profile lacks mandatory evidence for this subject-treatment cell, so no "
                "native-condition parity claim is applicable and the fidelity gap remains critical."
            ),
        )
    if terminal_value == Terminal.INVALID_PARSER_PACKAGE.value:
        return NativeGapPolicy(
            claim_level=policy.claim_level,
            severity=policy.severity,
            evidence_basis="UNKNOWN",
            reason=(
                "The Parser package was invalid before the treatment projection and admitted entity universe "
                "could be established; no native-condition comparison was performed."
            ),
        )
    emitted_terminals = {
        Terminal.EMITTED_VALIDATED_INPUT.value,
        Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT.value,
    }
    if method == "mo2om" and terminal_value not in emitted_terminals:
        return NativeGapPolicy(
            claim_level=policy.claim_level,
            severity=policy.severity,
            evidence_basis=policy.evidence_basis,
            reason=(
                "This cell did not emit governed combined source. No native parser or producer comparison "
                "was executed; native corpus, pretty-printing, heuristic graph construction, and UniXcoder "
                "parity remain unverified."
            ),
        )
    return policy


def classify_loss_scope(entry: Mapping[str, Any]) -> str:
    """Classify an existing v1-style row without reinterpreting archived bytes."""

    existing = entry.get("loss_scope")
    if existing in {PROJECTION_SCOPE, NATIVE_GAP_SCOPE}:
        return str(existing)
    loss_type = str(entry.get("loss_type", ""))
    if entry.get("evidence_basis") == "NATIVE_PARITY_UNVERIFIED" or loss_type.startswith("NATIVE_"):
        return NATIVE_GAP_SCOPE
    return PROJECTION_SCOPE


def scope_loss_entries(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Copy current rows and add the mandatory v2 loss dimension."""

    scoped: list[dict[str, Any]] = []
    for entry in entries:
        row = deepcopy(dict(entry))
        row["loss_scope"] = classify_loss_scope(row)
        scoped.append(row)
    return scoped


def _max_for_scope(entries: Iterable[Mapping[str, Any]], scope: str) -> tuple[str, str, str]:
    mandatory = [
        entry
        for entry in entries
        if entry.get("loss_scope") == scope and entry.get("scientific_mandatoryity") == "MANDATORY"
    ]
    if not mandatory:
        return (
            "S0_NONE",
            "MEASURED",
            "No mandatory loss in this dimension was observed in the validated Adapter transformation.",
        )
    severity = max((str(entry["severity"]) for entry in mandatory), key=lambda value: SEVERITY_ORDER[value])
    maxima = [entry for entry in mandatory if entry["severity"] == severity]
    basis = max(
        (str(entry["evidence_basis"]) for entry in maxima),
        key=lambda value: _BASIS_PRIORITY[value],
    )
    identifiers = ", ".join(sorted(str(entry["loss_id"]) for entry in maxima))
    types = ", ".join(sorted({str(entry["loss_type"]) for entry in maxima}))
    return severity, basis, f"Derived from mandatory {scope} loss row(s) {identifiers}: {types}."


def build_scientific_claim(
    *,
    method: str,
    spec: MethodSpec,
    terminal: Terminal | str,
    parser_candidate_entities: int,
    adapter_admitted_entities: int,
    native_row_expectations: int | None,
    collision_affected_entities: int,
    loss_entries: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build corrected scalar metadata from measured run evidence and fixed policy."""

    del spec  # The method registry identity is cross-checked separately by governance.
    terminal_value = terminal.value if isinstance(terminal, Terminal) else str(terminal)
    losses = list(loss_entries)
    projection_severity, projection_basis, projection_reason = _max_for_scope(losses, PROJECTION_SCOPE)
    native_severity, native_basis, native_reason = _max_for_scope(losses, NATIVE_GAP_SCOPE)
    policy = native_gap_policy(method, terminal_value)
    if (native_severity, native_basis) != (policy.severity, policy.evidence_basis):
        raise ValueError(
            "native-condition loss rows do not match the authority policy: "
            f"expected={(policy.severity, policy.evidence_basis)!r}, observed={(native_severity, native_basis)!r}"
        )

    emitted_terminals = {
        Terminal.EMITTED_VALIDATED_INPUT.value,
        Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT.value,
    }
    if adapter_admitted_entities < 0 or parser_candidate_entities < 0:
        raise ValueError("entity coverage counts must be non-negative")
    if adapter_admitted_entities > parser_candidate_entities:
        raise ValueError("Adapter entity coverage numerator exceeds denominator")
    coverage_numerator: int | None
    coverage_denominator: int | None
    if terminal_value == Terminal.INVALID_PARSER_PACKAGE.value:
        adapter_coverage = "ABSENT"
        coverage_numerator = None
        coverage_denominator = None
        coverage_basis = "UNKNOWN"
        coverage_null_reason = (
            "The invalid Parser package prevented establishment of both the treatment-admission numerator "
            "and its scientifically meaningful eligible denominator."
        )
        coverage_reason = (
            f"The {parser_candidate_entities} readable Parser type record(s) are diagnostic only; invalid "
            f"cross-reference evidence prevented establishing a {method} treatment universe."
        )
    elif terminal_value == Terminal.UNSUPPORTED_MANDATORY_EVIDENCE.value and method == "data-centric":
        coverage_numerator = adapter_admitted_entities
        coverage_denominator = parser_candidate_entities
        coverage_basis = "MEASURED"
        coverage_null_reason = None
        # The terminal proves that a downstream mandatory ORM gate is
        # incomplete even when every table candidate is evidenced (Food 4/4).
        adapter_coverage = "ABSENT" if adapter_admitted_entities == 0 else "PARTIAL"
        coverage_reason = (
            f"The complete explicit-ORM gate measured {adapter_admitted_entities}/{parser_candidate_entities} "
            "treatment candidates before the missing mandatory evidence forced a governed unsupported terminal."
        )
    elif terminal_value == Terminal.UNSUPPORTED_MANDATORY_EVIDENCE.value:
        adapter_coverage = "ABSENT"
        coverage_numerator = 0
        coverage_denominator = None
        coverage_basis = "STRUCTURALLY_IMPLIED"
        coverage_null_reason = (
            "Mandatory eligibility evidence is absent, so a scientifically meaningful treatment-entity "
            "denominator cannot be established from the frozen profile."
        )
        coverage_reason = (
            f"No entities were admitted; {parser_candidate_entities} Parser records remain a diagnostic "
            "source count and are not relabelled as an eligible treatment universe."
        )
    else:
        coverage_numerator = adapter_admitted_entities
        coverage_denominator = parser_candidate_entities
        coverage_basis = "MEASURED"
        coverage_null_reason = None
        if adapter_admitted_entities == 0:
            adapter_coverage = "ABSENT"
        elif adapter_admitted_entities < parser_candidate_entities:
            adapter_coverage = "PARTIAL"
        else:
            adapter_coverage = "FULL"
        coverage_reason = (
            f"Measured Adapter admission is {adapter_admitted_entities}/{parser_candidate_entities} entities in "
            "the explicitly declared Parser-derived candidate universe."
        )

    if terminal_value == Terminal.UNSUPPORTED_MANDATORY_EVIDENCE.value:
        native_parity_status = "UNSUPPORTED_MANDATORY_EVIDENCE"
        native_parity_basis = "STRUCTURALLY_IMPLIED"
        native_parity_reason = (
            "The cell terminated because the frozen profile lacks mandatory treatment evidence; no native "
            "condition was materialized for comparison."
        )
        native_entity_parity = "NOT_APPLICABLE"
        native_entity_basis = "STRUCTURALLY_IMPLIED"
        native_entity_reason = "No native entity-universe comparison is applicable because the cell did not emit."
    elif terminal_value not in emitted_terminals:
        native_parity_status = "NOT_APPLICABLE"
        native_parity_basis = "STRUCTURALLY_IMPLIED"
        native_parity_reason = "No native condition was materialized because the Adapter terminal was non-emitted."
        native_entity_parity = "NOT_APPLICABLE"
        native_entity_basis = "STRUCTURALLY_IMPLIED"
        native_entity_reason = "No emitted Adapter entity universe exists for comparison with a native producer."
    elif method == "mo2om":
        if collision_affected_entities and native_row_expectations is None:
            raise ValueError("Mo2oM collision evidence requires an exact native row expectation")
        native_parity_status = "UNVERIFIED"
        native_parity_basis = "NATIVE_PARITY_UNVERIFIED"
        native_parity_reason = (
            "The Adapter emitted governed source and measured Parser-derived declaration and alias "
            "inventories. It did not execute a native loader, UniXcoder, or decomposition, so native "
            "parity remains unverified."
        )
        native_entity_parity = "UNVERIFIED"
        native_entity_basis = "NATIVE_PARITY_UNVERIFIED"
        native_entity_reason = (
            (
                f"Parser-derived alias groups predict {native_row_expectations} native simple-name keys from "
                f"{adapter_admitted_entities} Adapter entities; {collision_affected_entities} canonical entities "
                "participate in explicit alias-collision groups. Actual native rows were not observed."
            )
            if collision_affected_entities
            else (
                "Parser-derived declaration admission and absence of preflight alias collisions do not "
                "establish the native producer's entity universe. Actual native rows were not observed."
            )
        )
    else:
        native_parity_status = "UNVERIFIED"
        native_parity_basis = "NATIVE_PARITY_UNVERIFIED"
        native_parity_reason = (
            "The selected adapted artifact was validated at its declared boundary, but no direct end-to-end "
            "comparison with the pinned native producer condition was performed."
        )
        native_entity_parity = "UNVERIFIED"
        native_entity_basis = "NATIVE_PARITY_UNVERIFIED"
        native_entity_reason = (
            "Successful Adapter admission and loader/shape validation do not establish equality with the pinned "
            "native producer's entity universe."
        )

    return {
        "claim_level": policy.claim_level,
        "claim_evidence_basis": "STRUCTURALLY_IMPLIED",
        "claim_reason": (
            f"The registered {method} treatment is explicitly bounded as {policy.claim_level}; successful "
            "serialization or loader acceptance does not elevate it to NATIVE_EQUIVALENT."
        ),
        "projection_loss_max": projection_severity,
        "projection_loss_evidence_basis": projection_basis,
        "projection_loss_reason": projection_reason,
        "native_condition_gap_max": native_severity,
        "native_condition_gap_evidence_basis": native_basis,
        "native_condition_gap_reason": f"{policy.reason} {native_reason}",
        "native_parity_status": native_parity_status,
        "native_parity_evidence_basis": native_parity_basis,
        "native_parity_reason": native_parity_reason,
        "adapter_entity_coverage": adapter_coverage,
        "adapter_entity_coverage_numerator": coverage_numerator,
        "adapter_entity_coverage_denominator": coverage_denominator,
        "adapter_entity_coverage_evidence_basis": coverage_basis,
        "adapter_entity_coverage_null_reason": coverage_null_reason,
        "adapter_entity_coverage_reason": coverage_reason,
        "native_entity_parity": native_entity_parity,
        "native_entity_parity_evidence_basis": native_entity_basis,
        "native_entity_parity_reason": native_entity_reason,
    }
