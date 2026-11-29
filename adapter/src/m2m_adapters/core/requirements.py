"""Complete seven-method atomic scientific requirement registry and dispositions."""

from __future__ import annotations

import json
from ..resources import DATA
from collections import Counter
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from .profile import (
    ACTIVE_METHOD_ORDER,
    EXCLUDED_METHODS,
    REQUIREMENT_STATUS_CONTRACT,
    SCIENTIFIC_CONTRACT,
    SCIENTIFIC_PROFILE_ID,
    requirement_registry_sha256,
    scientific_profile_sha256,
)

SCIENTIFIC_CONTRACT_VERSION = SCIENTIFIC_CONTRACT
SCIENTIFIC_CONTRACT_SHA256 = requirement_registry_sha256()
GOVERNED_TERMINALS = (
    "EMITTED_VALIDATED_INPUT",
    "EMITTED_EXPLICIT_ADAPTED_INPUT",
    "UNSUPPORTED_MANDATORY_EVIDENCE",
    "INVALID_PARSER_PACKAGE",
    "NON_BIJECTIVE_ENTITY_MAPPING",
    "INVALID_NATIVE_SHAPE",
    "LOSS_POLICY_VIOLATION",
)
ACTIVE_TREATMENT_TERMINALS = GOVERNED_TERMINALS[1:]
DISPOSITIONS = (
    "SATISFIED",
    "PARTIALLY_COVERED",
    "ABSENT",
    "UNSUPPORTED",
    "UNKNOWN",
    "NOT_EVALUATED_DUE_TO_INVALID_INPUT",
    "NOT_APPLICABLE",
)
SEVERITY_ORDER = {
    "S0_NONE": 0,
    "S1_LOW": 1,
    "S2_MEDIUM": 2,
    "S3_HIGH": 3,
    "S4_CRITICAL": 4,
}

_SUBJECTS = ("foodfrenzy", "personal-finance", "ticket-monster", "sismics-docs", "apache-roller")
_ATOM_FIELDS = frozenset(
    {
        "requirement_id",
        "method",
        "treatment_id",
        "description",
        "input_category",
        "scientific_mandatoryity",
        "operational_mandatoryity",
        "evidence_carrier",
        "expected_entity_kind",
        "coverage_rule",
        "denominator_rule",
        "mapping_obligation",
        "loss_type",
        "severity_rule",
        "evidence_basis_rule",
        "terminal_applicability",
        "allowed_dispositions",
        "terminal_consequence",
        "authority_reference",
        "authority_atom_ids",
        "obligation_scope",
        "evaluation_key",
        "evidence_selector",
    }
)
_STATUS_ONLY_FIELDS = frozenset(
    {
        "disposition",
        "numerator",
        "denominator",
        "null_reason",
        "observed_severity",
        "evidence_basis",
        "evidence_refs",
        "reason",
    }
)
_STATUS_FIELDS = _ATOM_FIELDS | _STATUS_ONLY_FIELDS
_MODULE_PATH = Path(__file__).resolve()
_DATA_ROOT = DATA

# Source IDs are incorporated by the controlling closure, not inferred from
# whichever loss rows happened to be implemented by an interrupted writer.
_AUTHORITY_IDS = {
    "rldec": tuple(f"RL-{'P' if number in {6, 24} else 'C'}{number:02}" for number in range(1, 25)),
    "mo2om": tuple(f"M2M-R{number:02}" for number in range(1, 17)),
    "msextractor": tuple(f"MSE-{'P' if number in {7, 20} else 'C'}{number:02}" for number in range(1, 22)),
    "hierdec": tuple(f"HD-{number:02}" for number in range(1, 17)),
    "magnet": tuple(f"MAG-M{number:02}" for number in range(1, 15)),
    "data-centric": tuple(f"DCP-M{number:02}" for number in range(1, 16)),
    "monoembed": tuple(f"ME-R{number:02}" for number in range(1, 14)),
}
_AUTHORITY_TABLES = dict(zip(ACTIVE_METHOD_ORDER, (15, 22, 29, 36, 44, 51, 57), strict=True))
_OBSERVATION_FIELDS = frozenset(
    {
        "disposition",
        "numerator",
        "denominator",
        "null_reason",
        "observed_severity",
        "evidence_basis",
        "evidence_refs",
        "reason",
    }
)


class ScientificContractError(ValueError):
    """Raised for an invalid registry, multiset, disposition, or summary."""


def _installed_or_source_path(directory: str, filename: str) -> Path:
    return DATA / directory / filename


DEFAULT_CONTRACT_PATH = _installed_or_source_path("configs", "scientific-contract.json")
DEFAULT_SCHEMA_PATH = _installed_or_source_path("schemas", "scientific-contract-v1.schema.json")


def scientific_contract_sha256(path: str | Path | None = None) -> str:
    contract_path = Path(path) if path is not None else DEFAULT_CONTRACT_PATH
    if contract_path.resolve() == DEFAULT_CONTRACT_PATH.resolve():
        return requirement_registry_sha256()
    import hashlib

    return hashlib.sha256(contract_path.read_bytes()).hexdigest()


def _reject_duplicate_object_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ScientificContractError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _read_object(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            raise ScientificContractError(f"{label} contains a UTF-8 BOM")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicate_object_keys)
    except ScientificContractError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ScientificContractError(f"cannot read {label} {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ScientificContractError(f"{label} must be a JSON object: {path}")
    return cast(dict[str, Any], value)


def _method_index(document: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    methods = document.get("methods")
    if not isinstance(methods, list):
        raise ScientificContractError("scientific contract methods must be an array")
    result: dict[str, Mapping[str, Any]] = {}
    for entry in methods:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("key"), str):
            raise ScientificContractError("each method contract must have a string key")
        key = cast(str, entry["key"])
        if key in result:
            raise ScientificContractError(f"duplicate scientific method: {key}")
        result[key] = cast(Mapping[str, Any], entry)
    return result


def _terminal_values(value: object) -> tuple[str, ...]:
    if value == "ALL_ACTIVE_TERMINALS":
        return ACTIVE_TREATMENT_TERMINALS
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(cast(list[str], value))
    raise ScientificContractError("terminal_applicability must be an explicit list or ALL_ACTIVE_TERMINALS")


def _disposition_values(value: object) -> tuple[str, ...]:
    if value == "ALL_GOVERNED_DISPOSITIONS":
        return DISPOSITIONS
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(cast(list[str], value))
    raise ScientificContractError("allowed_dispositions must be an explicit list or ALL_GOVERNED_DISPOSITIONS")


def _loss_pair(row: Mapping[str, Any], *, configured: bool) -> tuple[str, str]:
    requirement_field = "requirement_id" if configured else "native_requirement_id"
    requirement = row.get(requirement_field)
    loss_type = row.get("loss_type")
    if not isinstance(requirement, str) or not requirement:
        raise ScientificContractError(f"loss row requires nonempty {requirement_field}")
    if not isinstance(loss_type, str) or not loss_type:
        raise ScientificContractError("loss row requires nonempty loss_type")
    return requirement, loss_type


def _configured_loss_counter(method: Mapping[str, Any]) -> Counter[tuple[str, str]]:
    rows = method.get("required_projection_loss_rows")
    native = method.get("native_condition_loss_row")
    if not isinstance(rows, list) or not isinstance(native, Mapping):
        raise ScientificContractError("method loss-row contract is malformed")
    pairs = [_loss_pair(cast(Mapping[str, Any], row), configured=True) for row in rows]
    pairs.append(_loss_pair(cast(Mapping[str, Any], native), configured=True))
    return Counter(pairs)


def _validate_semantics(document: Mapping[str, Any]) -> None:
    if document.get("contract_version") != SCIENTIFIC_CONTRACT_VERSION:
        raise ScientificContractError("unexpected scientific contract version")
    if document.get("scientific_profile_id") != SCIENTIFIC_PROFILE_ID:
        raise ScientificContractError("unexpected scientific profile")
    if tuple(cast(list[str], document.get("active_method_order"))) != ACTIVE_METHOD_ORDER:
        raise ScientificContractError("scientific contract must preserve the exact seven-method order")
    if tuple(cast(list[str], document.get("excluded_methods"))) != EXCLUDED_METHODS:
        raise ScientificContractError("scientific contract must exclude exactly CARGO and CO-GCN")
    if tuple(cast(list[str], document.get("subjects"))) != _SUBJECTS:
        raise ScientificContractError("scientific contract must preserve the exact five-subject order")
    if tuple(cast(list[str], document.get("dispositions"))) != DISPOSITIONS:
        raise ScientificContractError("requirement disposition vocabulary/order is not exact")

    terminal_policies = document.get("terminal_policies")
    if not isinstance(terminal_policies, Mapping) or tuple(terminal_policies) != GOVERNED_TERMINALS:
        raise ScientificContractError("terminal policies are not complete and canonical")
    if (
        cast(Mapping[str, Any], terminal_policies["EMITTED_VALIDATED_INPUT"]).get("active_treatment_allowed")
        is not False
    ):
        raise ScientificContractError("EMITTED_VALIDATED_INPUT must remain forbidden")

    methods = _method_index(document)
    if tuple(methods) != ACTIVE_METHOD_ORDER:
        raise ScientificContractError("scientific contract has a missing, extra, or reordered active method")
    global_ids: set[str] = set()
    for method_key, method in methods.items():
        treatment = method.get("treatment_id")
        atoms = method.get("atomic_requirements")
        if not isinstance(atoms, list) or not atoms:
            raise ScientificContractError(f"{method_key}: atomic inventory is absent")
        local_ids: set[str] = set()
        for atom in atoms:
            if not isinstance(atom, Mapping) or frozenset(atom) != _ATOM_FIELDS:
                raise ScientificContractError(f"{method_key}: atomic requirement fields are not exact")
            atom_id = atom.get("requirement_id")
            if not isinstance(atom_id, str) or not atom_id:
                raise ScientificContractError(f"{method_key}: atomic requirement ID is invalid")
            if atom_id in local_ids or atom_id in global_ids:
                raise ScientificContractError(f"duplicate atomic requirement ID: {atom_id}")
            local_ids.add(atom_id)
            global_ids.add(atom_id)
            if atom.get("method") != method_key or atom.get("treatment_id") != treatment:
                raise ScientificContractError(f"{method_key}/{atom_id}: method or treatment binding differs")
            terminals = _terminal_values(atom.get("terminal_applicability"))
            allowed = _disposition_values(atom.get("allowed_dispositions"))
            if not terminals or not set(terminals).issubset(ACTIVE_TREATMENT_TERMINALS):
                raise ScientificContractError(f"{method_key}/{atom_id}: terminal applicability is invalid")
            if not allowed or not set(allowed).issubset(DISPOSITIONS):
                raise ScientificContractError(f"{method_key}/{atom_id}: disposition vocabulary is invalid")
            if atom.get("scientific_mandatoryity") == "NOT_APPLICABLE" and allowed != ("NOT_APPLICABLE",):
                raise ScientificContractError(f"{method_key}/{atom_id}: not-applicable atom has other dispositions")
            if atom.get("evaluation_key") != atom_id:
                raise ScientificContractError(f"{method_key}/{atom_id}: evaluation key must be canonical")
        authority = cast(list[dict[str, Any]], method.get("authority_atoms"))
        expected_source_ids = _AUTHORITY_IDS[method_key]
        if tuple(row.get("source_requirement_id") for row in authority) != expected_source_ids:
            raise ScientificContractError(f"{method_key}: missing, extra, duplicate or reordered authority atom")
        for ordinal, source in enumerate(authority, 1):
            canonical_id = "A3-" + str(source["source_requirement_id"])
            if (
                source["source_table"] != _AUTHORITY_TABLES[method_key]
                or source["source_row"] != ordinal
                or source["authority_atom_id"] != canonical_id
                or source["active_requirement_id"] != canonical_id
            ):
                raise ScientificContractError(f"{method_key}: altered source atom location or identity")
            matching = [atom for atom in atoms if atom["requirement_id"] == canonical_id]
            if len(matching) != 1 or matching[0]["authority_atom_ids"] != [canonical_id]:
                raise ScientificContractError(f"{method_key}: authority atom has no exact active treatment disposition")
        bindings = cast(list[dict[str, Any]], method["legacy_requirement_bindings"])
        legacy_ids = [str(binding["legacy_requirement_id"]) for binding in bindings]
        if len(legacy_ids) != len(set(legacy_ids)):
            raise ScientificContractError(f"{method_key}: duplicate legacy requirement alias")
        for binding in bindings:
            if binding["requirement_id"] not in local_ids:
                raise ScientificContractError(f"{method_key}: detached legacy requirement alias")
        summaries = [
            *cast(list[dict[str, Any]], method["closure_summary_crosswalk"]),
            *cast(list[dict[str, Any]], method["derived_summary_crosswalk"]),
        ]
        for summary in summaries:
            if summary["counted_as_separate_requirement"] is not False:
                raise ScientificContractError(f"{method_key}: closure summary cannot duplicate an atomic denominator")
            if not set(summary["active_requirement_ids"]).issubset(local_ids):
                raise ScientificContractError(f"{method_key}: closure summary has a detached crosswalk")
        loss_counter = _configured_loss_counter(method)
        if any(count != 1 for count in loss_counter.values()):
            raise ScientificContractError(f"{method_key}: duplicate required loss-row atom")
        terminal_policy = method.get("terminal_policy")
        if not isinstance(terminal_policy, Mapping):
            raise ScientificContractError(f"{method_key}: terminal policy is malformed")
        if tuple(cast(list[str], terminal_policy.get("allowed_terminals"))) != ACTIVE_TREATMENT_TERMINALS:
            raise ScientificContractError(f"{method_key}: allowed terminals are not exact")
        subject_terminals = terminal_policy.get("current_parser_v1_subject_terminals")
        if not isinstance(subject_terminals, Mapping) or tuple(subject_terminals) != _SUBJECTS:
            raise ScientificContractError(f"{method_key}: Parser-v1 subject map is not exact")


def validate_scientific_contract(document: Mapping[str, Any], *, schema: Mapping[str, Any] | None = None) -> None:
    schema_document = dict(schema) if schema is not None else _read_object(DEFAULT_SCHEMA_PATH, "schema")
    try:
        Draft202012Validator.check_schema(schema_document)
        errors = sorted(Draft202012Validator(schema_document).iter_errors(document), key=lambda error: error.json_path)
    except Exception as exc:
        raise ScientificContractError(f"scientific contract schema validation failed: {exc}") from exc
    if errors:
        first = errors[0]
        raise ScientificContractError(f"scientific contract schema violation at {first.json_path}: {first.message}")
    _validate_semantics(document)


def load_scientific_contract(
    path: str | Path | None = None, *, schema_path: str | Path | None = None
) -> dict[str, Any]:
    contract_path = Path(path) if path is not None else DEFAULT_CONTRACT_PATH
    selected_schema_path = Path(schema_path) if schema_path is not None else DEFAULT_SCHEMA_PATH
    if path is None and schema_path is None:
        return deepcopy(_cached_default_contract(contract_path.read_bytes(), selected_schema_path.read_bytes()))
    document = _read_object(contract_path, "scientific contract")
    validate_scientific_contract(document, schema=_read_object(selected_schema_path, "schema"))
    return document


@lru_cache(maxsize=2)
def _cached_default_contract(raw: bytes, schema_raw: bytes) -> dict[str, Any]:
    """Cache only by exact content bytes; timestamp-preserving changes invalidate it."""

    if raw.startswith(b"\xef\xbb\xbf") or schema_raw.startswith(b"\xef\xbb\xbf"):
        raise ScientificContractError("scientific contract/schema contains a UTF-8 BOM")
    try:
        document = json.loads(raw.decode("utf8"), object_pairs_hook=_reject_duplicate_object_keys)
        schema = json.loads(schema_raw.decode("utf8"), object_pairs_hook=_reject_duplicate_object_keys)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ScientificContractError(f"invalid scientific contract/schema bytes: {exc}") from exc
    if not isinstance(document, dict) or not isinstance(schema, dict):
        raise ScientificContractError("scientific contract and schema must be objects")
    validate_scientific_contract(document, schema=schema)
    return cast(dict[str, Any], document)


def get_method_contract(method_key: str, contract: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return deepcopy(dict(_method_contract(method_key, contract)))


def _method_contract(method_key: str, contract: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    """Private read-only lookup; public callers receive only copied values."""
    document = (
        contract
        if contract is not None
        else _cached_default_contract(DEFAULT_CONTRACT_PATH.read_bytes(), DEFAULT_SCHEMA_PATH.read_bytes())
    )
    try:
        return _method_index(document)[method_key]
    except KeyError as exc:
        raise ScientificContractError(f"unknown or excluded scientific method: {method_key}") from exc


def atomic_requirements(method_key: str, contract: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    return deepcopy(cast(list[dict[str, Any]], _method_contract(method_key, contract)["atomic_requirements"]))


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(child) for child in value)
    return value


def _fresh(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _fresh(child) for key, child in value.items()}
    if isinstance(value, tuple):
        return [_fresh(child) for child in value]
    return value


@dataclass(frozen=True, slots=True)
class _ContractView:
    """Private operation-local neutral indexes, never a scientific verdict.

    Exact default bytes are rechecked when entering a lookup boundary. Views are
    not accepted as replacement public contracts and cannot cross profiles.
    """

    _raw: bytes
    _schema_raw: bytes
    _profile_sha256: str
    methods: Mapping[str, Mapping[str, Any]]
    atoms: Mapping[str, tuple[Mapping[str, Any], ...]]
    atoms_by_id: Mapping[str, Mapping[str, Mapping[str, Any]]]
    aliases: Mapping[str, Mapping[tuple[str, str], tuple[Mapping[str, Any], ...]]]

    @classmethod
    def open(cls) -> _ContractView:
        raw = DEFAULT_CONTRACT_PATH.read_bytes()
        schema_raw = DEFAULT_SCHEMA_PATH.read_bytes()
        document = _cached_default_contract(raw, schema_raw)
        methods = _freeze(_method_index(document))
        atoms = {key: tuple(method["atomic_requirements"]) for key, method in methods.items()}
        aliases: dict[str, Mapping[tuple[str, str], tuple[Mapping[str, Any], ...]]] = {}
        for key, method in methods.items():
            bindings: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
            for binding in method["legacy_requirement_bindings"]:
                pair = (str(binding["legacy_requirement_id"]), str(binding["loss_type"]))
                bindings.setdefault(pair, []).append(binding)
            aliases[key] = MappingProxyType({pair: tuple(rows) for pair, rows in bindings.items()})
        return cls(
            raw,
            schema_raw,
            scientific_profile_sha256(),
            methods,
            MappingProxyType(atoms),
            MappingProxyType(
                {
                    key: MappingProxyType({str(atom["requirement_id"]): atom for atom in rows})
                    for key, rows in atoms.items()
                }
            ),
            MappingProxyType(aliases),
        )

    def check_current(self) -> None:
        if (
            DEFAULT_CONTRACT_PATH.read_bytes() != self._raw
            or DEFAULT_SCHEMA_PATH.read_bytes() != self._schema_raw
            or scientific_profile_sha256() != self._profile_sha256
        ):
            raise ScientificContractError("scientific contract/schema/profile changed during operation")

    def atom_for_loss(self, method_key: str, requirement_id: str, loss_type: str) -> Mapping[str, Any]:
        self.check_current()
        if method_key not in self.methods:
            raise ScientificContractError(f"unknown or excluded scientific method: {method_key}")
        bindings = self.aliases[method_key].get((requirement_id, loss_type), ())
        if len(bindings) == 1:
            return self.atoms_by_id[method_key][str(bindings[0]["requirement_id"])]
        raise ScientificContractError(f"{method_key}: no exact atom governs loss {(requirement_id, loss_type)!r}")

    def ordered_atoms(self, method_key: str) -> tuple[Mapping[str, Any], ...]:
        self.check_current()
        try:
            return self.atoms[method_key]
        except KeyError as exc:
            raise ScientificContractError(f"unknown or excluded scientific method: {method_key}") from exc


def atomic_requirement_index(method_key: str, contract: Mapping[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    return {str(atom["requirement_id"]): atom for atom in atomic_requirements(method_key, contract)}


def expected_projection_loss_multiset(
    method_key: str, contract: Mapping[str, Any] | None = None
) -> Counter[tuple[str, str]]:
    method = get_method_contract(method_key, contract)
    rows = cast(list[Mapping[str, Any]], method["required_projection_loss_rows"])
    return Counter(_loss_pair(row, configured=True) for row in rows)


def expected_terminal(method_key: str, subject: str, contract: Mapping[str, Any] | None = None) -> str:
    method = get_method_contract(method_key, contract)
    terminals = cast(
        Mapping[str, str], cast(Mapping[str, Any], method["terminal_policy"])["current_parser_v1_subject_terminals"]
    )
    try:
        return terminals[subject]
    except KeyError as exc:
        raise ScientificContractError(f"unknown scientific subject: {subject}") from exc


def _terminal_name(terminal: object) -> str:
    value = getattr(terminal, "value", terminal)
    if not isinstance(value, str):
        raise ScientificContractError(f"terminal must be a string or string-valued enum: {terminal!r}")
    return value


def validate_terminal_policy(
    method_key: str, subject: str, terminal: object, contract: Mapping[str, Any] | None = None
) -> None:
    actual = _terminal_name(terminal)
    method = get_method_contract(method_key, contract)
    if subject not in _SUBJECTS:
        raise ScientificContractError(f"unknown scientific subject: {subject}")
    allowed = cast(list[str], cast(Mapping[str, Any], method["terminal_policy"])["allowed_terminals"])
    if actual not in allowed:
        raise ScientificContractError(f"{method_key}: terminal is prohibited: {actual}")


def required_loss_row_multiset(
    method_key: str, terminal: object, contract: Mapping[str, Any] | None = None
) -> Counter[tuple[str, str]]:
    method = get_method_contract(method_key, contract)
    terminal_name = _terminal_name(terminal)
    allowed = cast(list[str], cast(Mapping[str, Any], method["terminal_policy"])["allowed_terminals"])
    if terminal_name not in allowed:
        raise ScientificContractError(f"{method_key}: terminal is not allowed: {terminal_name}")
    expected = expected_projection_loss_multiset(method_key, contract)
    expected.update([_loss_pair(cast(Mapping[str, Any], method["native_condition_loss_row"]), configured=True)])
    return expected


def _atom_for_loss(
    method_key: str,
    requirement_id: str,
    loss_type: str,
    contract: Mapping[str, Any] | None = None,
    *,
    _view: _ContractView | None = None,
) -> Mapping[str, Any]:
    if _view is not None:
        if contract is not None:
            raise ScientificContractError("an operation view cannot replace a different explicit contract")
        return _view.atom_for_loss(method_key, requirement_id, loss_type)
    method = get_method_contract(method_key, contract)
    bindings = [
        binding
        for binding in method["legacy_requirement_bindings"]
        if binding["legacy_requirement_id"] == requirement_id and binding["loss_type"] == loss_type
    ]
    if len(bindings) == 1:
        canonical_id = bindings[0]["requirement_id"]
        return atomic_requirement_index(method_key, contract)[canonical_id]
    raise ScientificContractError(f"{method_key}: no exact atom governs loss {(requirement_id, loss_type)!r}")


def requirement_for_loss(method_key: str, requirement_id: str, loss_type: str) -> dict[str, Any]:
    """Resolve an explicitly declared interrupted emission alias to its source atom."""

    return dict(_atom_for_loss(method_key, requirement_id, loss_type))


def canonicalize_loss_rows(
    method_key: str,
    rows: Iterable[Mapping[str, Any]],
    contract: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Bind every required v3 loss row to immutable atomic fields."""

    view = _ContractView.open() if contract is None else None
    normalized: list[dict[str, Any]] = []
    for source in rows:
        row = deepcopy(dict(source))
        requirement_id, loss_type = _loss_pair(row, configured=False)
        atom = _atom_for_loss(method_key, requirement_id, loss_type, contract, _view=view)
        row["scientific_mandatoryity"] = str(atom["scientific_mandatoryity"])
        row["operational_mandatoryity"] = {
            "MANDATORY": "MANDATORY",
            "CONDITIONAL": "CONDITIONAL",
            "NOT_APPLICABLE": "NOT_APPLICABLE",
        }[str(atom["operational_mandatoryity"])]
        row["parser_source_family"] = str(atom["evidence_carrier"])
        row["authority_reference"] = str(atom["authority_reference"])
        row["denominator_rule"] = str(atom["denominator_rule"])
        normalized.append(row)
    return normalized


def validate_loss_multiset(
    method_key: str,
    terminal: object,
    rows: Iterable[Mapping[str, Any]],
    contract: Mapping[str, Any] | None = None,
) -> None:
    view = _ContractView.open() if contract is None else None
    terminal_name = _terminal_name(terminal)
    expected = required_loss_row_multiset(method_key, terminal, contract)
    row_list = [dict(row) for row in rows]
    actual = Counter(_loss_pair(row, configured=False) for row in row_list)
    if actual != expected:
        missing = sorted((pair, count) for pair, count in (expected - actual).items())
        extra = sorted((pair, count) for pair, count in (actual - expected).items())
        raise ScientificContractError(
            f"{method_key}/{terminal}: loss-row multiset mismatch; missing={missing}, extra={extra}"
        )
    for row in row_list:
        requirement_id, loss_type = _loss_pair(row, configured=False)
        atom = _atom_for_loss(method_key, requirement_id, loss_type, contract, _view=view)
        expected_scientific = str(atom["scientific_mandatoryity"])
        expected_operational = {
            "MANDATORY": "MANDATORY",
            "CONDITIONAL": "CONDITIONAL",
            "NOT_APPLICABLE": "NOT_APPLICABLE",
        }[str(atom["operational_mandatoryity"])]
        comparisons = {
            "scientific_mandatoryity": expected_scientific,
            "operational_mandatoryity": expected_operational,
            "parser_source_family": atom["evidence_carrier"],
            "authority_reference": atom["authority_reference"],
            "denominator_rule": atom["denominator_rule"],
        }
        for field, expected_value in comparisons.items():
            if row.get(field) != expected_value:
                raise ScientificContractError(
                    f"{method_key}/{requirement_id}: altered loss field {field}; expected={expected_value!r}, observed={row.get(field)!r}"
                )
        observed_severity = str(row.get("severity"))
        if terminal_name == "EMITTED_EXPLICIT_ADAPTED_INPUT" and method_key in {"rldec", "msextractor", "hierdec"}:
            if loss_type == "NATIVE_DOCUMENT_CORPUS_UNVERIFIED" and (
                row.get("affected_count") is not None
                or row.get("denominator") is not None
                or row.get("mapping_status") != "UNVERIFIED"
                or row.get("loss_scope") != "NATIVE_CONDITION_FIDELITY_GAP"
                or not row.get("null_reason")
            ):
                raise ScientificContractError("native document corpus requires unknown counts and native-gap scope")
            if loss_type == "CONTROLLED_REQUIREMENT_PRESERVED" and (
                row.get("affected_count") != 0
                or not isinstance(row.get("denominator"), int)
                or row.get("null_reason") is not None
                or row.get("mapping_status") != "FULL"
            ):
                raise ScientificContractError("measured matrix preservation requires zero loss in a known population")
        ceiling = str(atom["severity_rule"])
        if observed_severity not in SEVERITY_ORDER or SEVERITY_ORDER[observed_severity] > SEVERITY_ORDER[ceiling]:
            raise ScientificContractError(
                f"{method_key}/{requirement_id}: observed severity {observed_severity!r} exceeds or violates {ceiling!r}"
            )
        # A loss measurement and the corresponding input requirement have
        # different bases: a measured occurrence loss can support a requirement
        # whose full native parity is unverified. Preserve the explicitly bound
        # loss-row basis rather than conflating those two claims.
        binding = next(
            binding
            for binding in (view.methods[method_key] if view is not None else _method_contract(method_key, contract))[
                "legacy_requirement_bindings"
            ]
            if binding["legacy_requirement_id"] == requirement_id
        )
        expected_basis = "UNKNOWN" if terminal_name == "INVALID_PARSER_PACKAGE" else str(binding["loss_evidence_basis"])
        observed_basis = row.get("evidence_basis")
        failure_unknown_allowed = (
            terminal_name
            in {
                "INVALID_PARSER_PACKAGE",
                "NON_BIJECTIVE_ENTITY_MAPPING",
                "INVALID_NATIVE_SHAPE",
                "LOSS_POLICY_VIOLATION",
            }
            and observed_basis == "UNKNOWN"
        )
        if expected_basis != "NOT_APPLICABLE" and observed_basis != expected_basis and not failure_unknown_allowed:
            raise ScientificContractError(
                f"{method_key}/{requirement_id}: altered evidence basis; expected={expected_basis!r}, observed={row.get('evidence_basis')!r}"
            )


validate_loss_row_multiset = validate_loss_multiset


def _observation(
    atom: Mapping[str, Any],
    terminal: str,
    metric: Mapping[str, Any] | None,
    *,
    failure_reason: str | None,
) -> dict[str, Any]:
    """Normalize observed evidence without manufacturing a scientific carrier."""

    if atom["obligation_scope"] == "RUNNER_BOUNDARY":
        return {
            "disposition": "NOT_APPLICABLE",
            "numerator": None,
            "denominator": None,
            "null_reason": "The controlling closure excludes this computation from the Adapter boundary.",
            "observed_severity": None,
            "evidence_basis": "NOT_APPLICABLE",
            "evidence_refs": [str(atom["authority_reference"])],
            "reason": str(atom["terminal_consequence"]),
        }
    if terminal == "INVALID_PARSER_PACKAGE":
        reason = (
            failure_reason
            or "Invalid Parser input prevented evaluation; the precise cause is in structured-failure.json."
        )
        return {
            "disposition": "NOT_EVALUATED_DUE_TO_INVALID_INPUT",
            "numerator": None,
            "denominator": None,
            "null_reason": reason,
            "observed_severity": None,
            "evidence_basis": "UNKNOWN",
            "evidence_refs": ["structured-failure.json#/parser_diagnostics"],
            "reason": reason,
        }
    if metric is None:
        if atom["obligation_scope"] == "NATIVE_CONDITION_GAP":
            basis = str(atom["evidence_basis_rule"])
            disposition = "ABSENT" if atom["coverage_rule"] == "ABSENT" else "UNKNOWN"
            if disposition == "UNKNOWN" and basis == "STRUCTURALLY_IMPLIED":
                basis = "NATIVE_PARITY_UNVERIFIED"
            reason = f"{atom['description']} Native carrier amounts are unavailable at the frozen Parser boundary."
            return {
                "disposition": disposition,
                "numerator": None,
                "denominator": None,
                "null_reason": reason,
                "observed_severity": str(atom["severity_rule"]),
                "evidence_basis": basis,
                "evidence_refs": [str(atom["authority_reference"])],
                "reason": reason,
            }
        reason = f"No independently measured evidence was supplied for carrier {atom['evaluation_key']}; no count or satisfaction is inferred."
        if failure_reason:
            reason = f"{failure_reason} {reason}"
        return {
            "disposition": "UNKNOWN",
            "numerator": None,
            "denominator": None,
            "null_reason": reason,
            "observed_severity": None,
            "evidence_basis": "UNKNOWN",
            "evidence_refs": [],
            "reason": reason,
        }
    if frozenset(metric) != _OBSERVATION_FIELDS:
        raise ScientificContractError(f"{atom['requirement_id']}: observation fields must be exact")
    return deepcopy(dict(metric))


def build_requirement_status_inventory(
    *,
    method_key: str,
    subject_id: str,
    terminal: object,
    parser_candidate_entities: int | None = None,
    adapter_admitted_entities: int | None = None,
    evidence_metrics: Mapping[str, Mapping[str, Any]] | None = None,
    failure_reason: str | None = None,
) -> dict[str, Any]:
    """Evaluate exact canonical atoms from explicit, carrier-specific observations.

    The two legacy entity-count arguments remain accepted for source compatibility.
    They are deliberately never used as denominators for another carrier.
    Independent semantic verification can call this same pure inventory assembler
    with independently reconstructed observations, rather than submitted rows.
    """

    terminal_name = _terminal_name(terminal)
    if terminal_name not in ACTIVE_TREATMENT_TERMINALS:
        raise ScientificContractError(f"active requirement inventory cannot use terminal {terminal_name}")
    view = _ContractView.open()
    atoms = cast(list[dict[str, Any]], _fresh(view.ordered_atoms(method_key)))
    metrics = evidence_metrics or {}
    extra = set(metrics) - {str(atom["requirement_id"]) for atom in atoms}
    if extra:
        raise ScientificContractError(f"{method_key}: extra observation atoms: {sorted(extra)}")
    rows = [
        {
            **atom,
            **_observation(
                atom, terminal_name, metrics.get(str(atom["requirement_id"])), failure_reason=failure_reason
            ),
        }
        for atom in atoms
    ]
    rows.sort(key=lambda row: str(row["requirement_id"]).encode("utf-8"))
    validate_requirement_status_multiset(method_key, terminal_name, rows, _view=view)
    return {
        "schema_version": REQUIREMENT_STATUS_CONTRACT,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "method": method_key,
        "treatment_id": view.methods[method_key]["treatment_id"],
        "subject_id": subject_id,
        "terminal": terminal_name,
        "entries": rows,
    }


def validate_atomic_requirement_multiset(
    method_key: str, rows: Iterable[Mapping[str, Any]], contract: Mapping[str, Any] | None = None
) -> None:
    expected_rows = atomic_requirements(method_key, contract)

    def key(row: Mapping[str, Any]) -> str:
        if frozenset(row) != _ATOM_FIELDS:
            raise ScientificContractError(f"{method_key}: atomic requirement fields are not exact")
        return json.dumps(dict(row), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    expected = Counter(key(row) for row in expected_rows)
    actual = Counter(key(row) for row in rows)
    if actual != expected:
        missing = sorted((item, count) for item, count in (expected - actual).items())
        extra = sorted((item, count) for item, count in (actual - expected).items())
        raise ScientificContractError(
            f"{method_key}: atomic-requirement multiset mismatch; missing={missing}, extra={extra}"
        )


def validate_requirement_status_multiset(
    method_key: str,
    terminal: object,
    rows: Iterable[Mapping[str, Any]],
    contract: Mapping[str, Any] | None = None,
    *,
    evidence_metrics: Mapping[str, Mapping[str, Any]] | None = None,
    _view: _ContractView | None = None,
) -> None:
    """Reject inventory drift, impossible terminal evidence, and invalid claims."""

    terminal_name = _terminal_name(terminal)
    if terminal_name not in ACTIVE_TREATMENT_TERMINALS:
        raise ScientificContractError(f"{method_key}: prohibited status terminal")
    if _view is not None:
        if contract is not None:
            raise ScientificContractError("an operation view cannot replace a different explicit contract")
        _view.check_current()
        expected_atoms = cast(dict[str, dict[str, Any]], _fresh(_view.atoms_by_id[method_key]))
    else:
        expected_atoms = atomic_requirement_index(method_key, contract)
    actual_rows = [dict(row) for row in rows]
    ids = [row.get("requirement_id") for row in actual_rows]
    counts = Counter(ids)
    duplicates = sorted(str(item) for item, count in counts.items() if count != 1)
    if duplicates:
        raise ScientificContractError(f"{method_key}: duplicate requirement-status atoms: {duplicates}")
    missing = sorted(set(expected_atoms) - {str(item) for item in ids})
    extra = sorted({str(item) for item in ids} - set(expected_atoms))
    if missing:
        raise ScientificContractError(f"{method_key}: missing requirement-status atoms: {missing}")
    if extra:
        raise ScientificContractError(f"{method_key}: extra requirement-status atoms: {extra}")
    for row in actual_rows:
        atom_id = str(row["requirement_id"])
        if frozenset(row) != _STATUS_FIELDS:
            raise ScientificContractError(f"{method_key}/{atom_id}: requirement-status fields are not exact")
        expected = expected_atoms[atom_id]
        for field in _ATOM_FIELDS:
            if row[field] != expected[field]:
                raise ScientificContractError(f"{method_key}/{atom_id}: altered atomic field {field}")
        disposition = row["disposition"]
        if disposition not in _disposition_values(expected["allowed_dispositions"]):
            raise ScientificContractError(f"{method_key}/{atom_id}: disposition is not allowed")
        runner = expected["obligation_scope"] == "RUNNER_BOUNDARY"
        if runner and disposition != "NOT_APPLICABLE":
            raise ScientificContractError(f"{atom_id}: runner-only requirement must be NOT_APPLICABLE")
        if (
            not runner
            and terminal_name == "INVALID_PARSER_PACKAGE"
            and disposition != "NOT_EVALUATED_DUE_TO_INVALID_INPUT"
        ):
            raise ScientificContractError(f"{atom_id}: terminal-incompatible disposition for invalid input")
        if terminal_name != "INVALID_PARSER_PACKAGE" and disposition == "NOT_EVALUATED_DUE_TO_INVALID_INPUT":
            raise ScientificContractError(f"{atom_id}: terminal-incompatible not-evaluated disposition")
        if disposition == "NOT_APPLICABLE" and not runner:
            raise ScientificContractError(f"{atom_id}: applicable scientific requirement cannot disappear")
        if disposition == "UNSUPPORTED" and terminal_name == "EMITTED_EXPLICIT_ADAPTED_INPUT":
            raise ScientificContractError(
                f"{atom_id}: emitted terminal cannot assert an unsupported treatment obligation"
            )
        numerator, denominator = row["numerator"], row["denominator"]
        null_reason = row["null_reason"]
        if (numerator is None) != (denominator is None):
            raise ScientificContractError(f"{atom_id}: numerator and denominator must both be null or both measured")
        if numerator is None:
            if not isinstance(null_reason, str) or not null_reason.strip():
                raise ScientificContractError(f"{atom_id}: null counts require a precise reason")
        else:
            if type(numerator) is not int or type(denominator) is not int or null_reason is not None:
                raise ScientificContractError(f"{atom_id}: measured counts must be integers with null reason")
            if not 0 <= numerator <= denominator:
                raise ScientificContractError(f"{atom_id}: coverage numerator exceeds denominator")
        if disposition in {"UNKNOWN", "NOT_APPLICABLE", "NOT_EVALUATED_DUE_TO_INVALID_INPUT"} and numerator is not None:
            raise ScientificContractError(
                f"{atom_id}: unknown/not-evaluated evidence cannot use measured coverage counts"
            )
        if disposition == "SATISFIED" and numerator is not None and numerator != denominator:
            raise ScientificContractError(f"{atom_id}: satisfied carrier must be completely covered")
        if disposition in {"ABSENT", "UNSUPPORTED"} and numerator not in {None, 0}:
            raise ScientificContractError(f"{atom_id}: absent/unsupported carrier cannot have satisfied numerator")
        severity = row["observed_severity"]
        basis = row["evidence_basis"]
        if severity is not None and (
            severity not in SEVERITY_ORDER or SEVERITY_ORDER[severity] > SEVERITY_ORDER[str(expected["severity_rule"])]
        ):
            raise ScientificContractError(f"{atom_id}: observed severity violates its severity rule")
        if disposition in {"NOT_APPLICABLE", "NOT_EVALUATED_DUE_TO_INVALID_INPUT"} and severity is not None:
            raise ScientificContractError(f"{atom_id}: unexecuted requirement cannot claim an observed severity")
        if disposition not in {"NOT_APPLICABLE", "NOT_EVALUATED_DUE_TO_INVALID_INPUT", "UNKNOWN"} and severity is None:
            raise ScientificContractError(f"{atom_id}: evaluated requirement needs an observed severity")
        allowed_bases = {
            "MEASURED",
            "STRUCTURALLY_IMPLIED",
            "NATIVE_PARITY_UNVERIFIED",
            "SAMPLE_NOT_EXERCISED",
            "UNKNOWN",
            "NOT_APPLICABLE",
        }
        if basis not in allowed_bases:
            raise ScientificContractError(f"{atom_id}: invalid evidence basis")
        if runner and basis != "NOT_APPLICABLE":
            raise ScientificContractError(f"{atom_id}: runner evidence basis is NOT_APPLICABLE")
        if disposition in {"UNKNOWN", "NOT_EVALUATED_DUE_TO_INVALID_INPUT"} and basis not in {
            "UNKNOWN",
            "NATIVE_PARITY_UNVERIFIED",
            "SAMPLE_NOT_EXERCISED",
        }:
            raise ScientificContractError(f"{atom_id}: unknown evidence cannot claim a measured basis")
        if disposition == "NOT_EVALUATED_DUE_TO_INVALID_INPUT" and basis != "UNKNOWN":
            raise ScientificContractError(f"{atom_id}: invalid input evidence basis is UNKNOWN")
        if not runner and basis == "NOT_APPLICABLE":
            raise ScientificContractError(f"{atom_id}: applicable evidence cannot use NOT_APPLICABLE")
        if basis == "MEASURED" and numerator is None:
            raise ScientificContractError(f"{atom_id}: measured evidence requires carrier counts")
        if expected["obligation_scope"] == "NATIVE_CONDITION_GAP" and disposition == "SATISFIED":
            raise ScientificContractError(f"{atom_id}: no active treatment establishes native-condition equivalence")
        refs = row["evidence_refs"]
        if not isinstance(refs, list) or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
            raise ScientificContractError(f"{atom_id}: invalid evidence references")
        if (disposition != "UNKNOWN" or severity is not None) and not refs:
            raise ScientificContractError(f"{atom_id}: evaluated or policy-classified evidence requires references")
        if not isinstance(row["reason"], str) or not row["reason"].strip():
            raise ScientificContractError(f"{atom_id}: a precise evidence reason is required")
        if evidence_metrics is not None:
            if atom_id not in evidence_metrics and not runner:
                raise ScientificContractError(f"{atom_id}: independent evidence observation missing")
            if atom_id in evidence_metrics:
                observed = {field: row[field] for field in _OBSERVATION_FIELDS}
                if observed != dict(evidence_metrics[atom_id]):
                    raise ScientificContractError(
                        f"{atom_id}: status differs from independently reconstructed evidence"
                    )


def derive_requirement_summary(rows: Iterable[Mapping[str, Any]], terminal: object) -> dict[str, Any]:
    row_list = [dict(row) for row in rows]
    terminal_name = _terminal_name(terminal)
    mandatory = [
        row
        for row in row_list
        if row["scientific_mandatoryity"] in {"MANDATORY", "CONDITIONAL"}
        and row["obligation_scope"] != "RUNNER_BOUNDARY"
    ]
    counts = Counter(str(row["disposition"]) for row in mandatory)
    invalid = any(row["disposition"] == "NOT_EVALUATED_DUE_TO_INVALID_INPUT" for row in mandatory)
    projection = [
        str(row["observed_severity"])
        for row in mandatory
        if row["obligation_scope"] != "NATIVE_CONDITION_GAP" and row["observed_severity"] is not None
    ]
    native = [
        str(row["observed_severity"])
        for row in mandatory
        if row["obligation_scope"] == "NATIVE_CONDITION_GAP" and row["observed_severity"] is not None
    ]
    return {
        "mandatory_satisfied": counts["SATISFIED"],
        "mandatory_partial": counts["PARTIALLY_COVERED"],
        "mandatory_absent": counts["ABSENT"],
        "mandatory_unsupported": counts["UNSUPPORTED"],
        "mandatory_unknown_or_not_evaluated": counts["UNKNOWN"] + counts["NOT_EVALUATED_DUE_TO_INVALID_INPUT"],
        "mandatory_not_applicable": counts["NOT_APPLICABLE"],
        "coverage_numerator": None if invalid else counts["SATISFIED"],
        "coverage_denominator": None if invalid else len(mandatory),
        "projection_loss_max": max(projection, key=SEVERITY_ORDER.__getitem__) if projection else None,
        "native_condition_gap_max": max(native, key=SEVERITY_ORDER.__getitem__) if native else None,
        "terminal": terminal_name,
    }


def atomic_requirement_counts(method_key: str, contract: Mapping[str, Any] | None = None) -> dict[str, int]:
    """Compatibility view of registry coverage rules; v3 runs use dispositions instead."""

    counts = {"full": 0, "partial": 0, "absent": 0}
    for atom in atomic_requirements(method_key, contract):
        if atom["scientific_mandatoryity"] == "NOT_APPLICABLE":
            continue
        rule = atom["coverage_rule"]
        if rule in {"EXACT", "LOSSLESS"}:
            counts["full"] += 1
        elif rule in {"PARTIAL", "UNSUPPORTED_ON_GATE_FAILURE"}:
            counts["partial"] += 1
        else:
            counts["absent"] += 1
    return counts


__all__ = [
    "ACTIVE_METHOD_ORDER",
    "ACTIVE_TREATMENT_TERMINALS",
    "DEFAULT_CONTRACT_PATH",
    "DEFAULT_SCHEMA_PATH",
    "DISPOSITIONS",
    "EXCLUDED_METHODS",
    "GOVERNED_TERMINALS",
    "SCIENTIFIC_CONTRACT_SHA256",
    "SCIENTIFIC_CONTRACT_VERSION",
    "SCIENTIFIC_PROFILE_ID",
    "ScientificContractError",
    "atomic_requirement_counts",
    "atomic_requirement_index",
    "atomic_requirements",
    "build_requirement_status_inventory",
    "canonicalize_loss_rows",
    "derive_requirement_summary",
    "expected_projection_loss_multiset",
    "expected_terminal",
    "get_method_contract",
    "load_scientific_contract",
    "required_loss_row_multiset",
    "requirement_for_loss",
    "scientific_contract_sha256",
    "validate_atomic_requirement_multiset",
    "validate_loss_multiset",
    "validate_loss_row_multiset",
    "validate_requirement_status_multiset",
    "validate_scientific_contract",
    "validate_terminal_policy",
]
