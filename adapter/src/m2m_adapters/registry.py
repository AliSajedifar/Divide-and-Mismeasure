from __future__ import annotations

import json
from .resources import DATA
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .core.contracts import MethodSpec, Terminal
from .core.governance import validate_document
from .core.profile import SCIENTIFIC_PROFILE_ID, scientific_profile_sha256
from .core.requirements import load_scientific_contract

ACTIVE_METHOD_KEYS = (
    "rldec",
    "mo2om",
    "msextractor",
    "hierdec",
    "magnet",
    "data-centric",
    "monoembed",
)
FROZEN_METHOD_IDENTITIES = {
    "rldec": ("RLDEC-ADAPTER-V1", "RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1"),
    "mo2om": ("MO2OM-ADAPTER-V1", "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2"),
    "msextractor": ("MSEXTRACTOR-ADAPTER-V1", "MSEX_CURR_CLASS_PARSER_ADAPTED_V1"),
    "hierdec": ("HIERDEC-ADAPTER-V1", "HIERDEC_CURR_STATIC_CLASS_PARSER_ADAPTED_V1"),
    "magnet": ("MAGNET-FRDG-ADAPTER-V1", "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1"),
    "data-centric": (
        "DCP-EXPLICIT-ORM-ADAPTER-V1",
        "DCP_PARSER_EXPLICIT_ORM_TABLE_DOCUMENT_RELATIONSHIP_LOSS_FEASIBILITY_V1",
    ),
    "monoembed": ("MONOEMBED-ADAPTER-V1", "MONOEMBED_340K_AP_PARSERDOC_ADAPTED_V1"),
}


def repository_root() -> Path:
    return DATA


def registry_path() -> Path:
    return DATA / "configs/method-registry.json"


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"method registry contains duplicate JSON key: {key}")
        result[key] = value
    return result


def _load_registry(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"method registry must not contain a UTF-8 BOM: {path}")
    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=lambda constant: (_ for _ in ()).throw(
                ValueError(f"method registry contains non-finite JSON constant: {constant}")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"method registry is not valid UTF-8 JSON: {path}") from error
    if not isinstance(value, dict):
        raise ValueError("method registry root must be an object")
    return value


def method_registry() -> dict[str, MethodSpec]:
    path = registry_path()
    data = _load_registry(path)
    validate_document(data, "method-registry-v3.schema.json")
    load_scientific_contract()
    if data["scientific_profile_id"] != SCIENTIFIC_PROFILE_ID:
        raise RuntimeError("method registry scientific profile ID does not match the authenticated contract")
    if data["scientific_profile_sha256"] != scientific_profile_sha256():
        raise RuntimeError("method registry scientific profile digest does not match the authenticated profile")
    rows = data["methods"]
    keys = tuple(row["key"] for row in rows)
    if keys != ACTIVE_METHOD_KEYS:
        raise RuntimeError(
            "method registry keys/order must exactly equal the frozen seven active methods; "
            f"expected={ACTIVE_METHOD_KEYS!r}, actual={keys!r}"
        )
    for row in rows:
        expected_change = "COMPATIBILITY_FIX" if row["key"] == "mo2om" else None
        if row.get("change_classification") != expected_change:
            raise RuntimeError(
                "method registry compatibility-change classification differs from the preserved V2 treatment decision; "
                f"method={row['key']!r}, expected={expected_change!r}, "
                f"actual={row.get('change_classification')!r}"
            )
    methods = {
        row["key"]: MethodSpec(
            key=row["key"],
            display_name=row["display_name"],
            adapter_id=row["adapter_id"],
            adapter_version=row["adapter_version"],
            treatment_id=row["treatment_id"],
            default_terminal=Terminal(row["default_terminal"]),
            artifacts=tuple(row["artifacts"]),
            treatment_version=row["treatment_version"],
            supported_subjects=tuple(row.get("supported_subjects", ())),
            unsupported_code=row.get("unsupported_code"),
        )
        for row in rows
    }
    if tuple(methods) != ACTIVE_METHOD_KEYS:
        raise RuntimeError("method registry must contain exactly the seven active methods")
    observed_identities = {key: (spec.adapter_id, spec.treatment_id) for key, spec in methods.items()}
    if observed_identities != FROZEN_METHOD_IDENTITIES:
        raise RuntimeError(
            "method registry Adapter/treatment identities differ from the frozen portfolio; "
            f"expected={FROZEN_METHOD_IDENTITIES!r}, actual={observed_identities!r}"
        )
    adapter_ids = [spec.adapter_id for spec in methods.values()]
    treatment_ids = [spec.treatment_id for spec in methods.values()]
    if len(set(adapter_ids)) != len(adapter_ids) or len(set(treatment_ids)) != len(treatment_ids):
        raise RuntimeError("method registry Adapter IDs and treatment IDs must each be unique")
    return methods


def validate_dispatch(dispatch: Mapping[str, object]) -> None:
    expected = tuple(method_registry())
    actual = tuple(dispatch)
    if actual != expected:
        raise RuntimeError(
            "Adapter dispatch keys/order do not match the validated method registry; "
            f"expected={expected!r}, actual={actual!r}"
        )


def get_method(key: str) -> MethodSpec:
    try:
        return method_registry()[key]
    except KeyError as exc:
        raise ValueError(f"unknown method: {key}") from exc
