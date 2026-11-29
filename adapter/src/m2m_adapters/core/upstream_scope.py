"""Measured Parser discovery scope, separate from method entity denominators."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from .contracts import ParserPackageError, SubjectContract
from .custody import safe_declared_path

SCOPE_TERMINALS = (
    "ADMITTED_PRODUCTION",
    "EXCLUDED_DORMANT",
    "EXCLUDED_GENERATED",
    "EXCLUDED_OPERATIONAL",
    "EXCLUDED_SHARED_OR_AUXILIARY",
    "EXCLUDED_TEST",
    "RESOLUTION_ONLY",
    "SCOPE_UNRESOLVED",
    "UNSUPPORTED_SOURCE_ROLE",
)


def unavailable_scope() -> dict[str, Any]:
    return {
        "status": "NOT_EVALUATED",
        "declared_path": None,
        "sha256": None,
        "discovered_java_paths": None,
        "terminal_counts": None,
        "admitted_production_paths": None,
        "excluded_paths": None,
        "reason": "No authenticated Parser path-scope ledger was supplied to this isolated governance construction.",
    }


def measure_upstream_scope(contract: SubjectContract) -> dict[str, Any]:
    declared = contract.semantic.get("path_scope_ledger_path")
    if not isinstance(declared, str):
        return unavailable_scope()
    path = safe_declared_path(contract.root, declared)
    raw = path.read_bytes()
    document = json.loads(raw)
    ledger = document.get("ledger", {})
    if (
        document.get("artifact_version") != "java-path-scope-package-v1"
        or ledger.get("contract_version") != "java-path-scope-v1"
    ):
        raise ParserPackageError("unrecognized authenticated Parser path-scope contract")
    entries = ledger.get("entries", [])
    paths = [row.get("path") for row in entries]
    if len(paths) != len(set(paths)) or any(not isinstance(value, str) or not value for value in paths):
        raise ParserPackageError("Parser path-scope paths are absent or duplicate")
    counts = Counter(row.get("terminal") for row in entries)
    if set(counts) - set(SCOPE_TERMINALS):
        raise ParserPackageError("Parser path-scope terminal is not in the pinned vocabulary")
    exact = {terminal: counts[terminal] for terminal in SCOPE_TERMINALS}
    if (
        ledger.get("terminal_counts") != exact
        or ledger.get("discovered_java_paths") != len(entries)
        or ledger.get("conserved") is not True
    ):
        raise ParserPackageError("Parser path-scope declared counts do not conserve raw entries")
    return {
        "status": "MEASURED",
        "declared_path": declared,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "discovered_java_paths": len(entries),
        "terminal_counts": exact,
        "admitted_production_paths": counts["ADMITTED_PRODUCTION"],
        "excluded_paths": len(entries) - counts["ADMITTED_PRODUCTION"],
        "reason": "Adapter coverage is relative to the Parser production scope; upstream discovery exclusions are counted here, separately from method-specific entity candidates.",
    }
