"""Bounded serial input generation; never a decomposition experiment runner."""

from __future__ import annotations

import gc
import os
import time
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.serialization import write_json
from .contracts import EMITTED, MEMBERS, METHODS, SUBJECTS, require
from .intake import RawIndex, binding, configured_validator, read, snapshot
from .produce import write_package
from .projection import Projection
from .publication import PublicationSession, disk_preflight, environment_record, implementation_identity, seal
from .verify import Expected
from .witness import compare_witness


def memory_observation() -> dict[str, Any]:
    """Optional process telemetry; failure cannot change scientific results."""
    try:
        if os.name != "nt":
            return {"status": "UNAVAILABLE_ON_THIS_PLATFORM"}
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t)
                for name in (
                    "PeakWorkingSetSize",
                    "WorkingSetSize",
                    "QuotaPeakPagedPoolUsage",
                    "QuotaPagedPoolUsage",
                    "QuotaPeakNonPagedPoolUsage",
                    "QuotaNonPagedPoolUsage",
                    "PagefileUsage",
                    "PeakPagefileUsage",
                )
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        current = ctypes.windll.kernel32.GetCurrentProcess
        current.restype = wintypes.HANDLE
        measure = ctypes.windll.psapi.GetProcessMemoryInfo
        measure.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        measure.restype = wintypes.BOOL
        ok = measure(current(), ctypes.byref(counters), counters.cb)
        if not ok:
            return {"status": "TELEMETRY_UNAVAILABLE"}
        return {
            "status": "MEASURED",
            "working_set_bytes": counters.WorkingSetSize,
            "peak_working_set_bytes": counters.PeakWorkingSetSize,
        }
    except Exception as error:
        return {"status": "OPTIONAL_TELEMETRY_FAILED", "error": str(error)}


@dataclass(frozen=True)
class GoRunOutcome:
    run_root: Path
    record: dict[str, Any]

    @property
    def process_success(self) -> bool:
        return bool(self.record["state"] == "VERIFIED")

    def as_record(self) -> dict[str, Any]:
        return self.record


def subject_session(
    entry: dict[str, Any],
    subject: str,
    methods: Sequence[str],
    root: Path,
    validator: dict[str, Any],
    identity: dict[str, Any],
    on_cell: Any,
    early_digest: str | None = None,
    witness_plan: Path | None = None,
) -> dict[str, Any]:
    work = root / "subjects" / subject
    work.mkdir(parents=True, exist_ok=True)
    timings: dict[str, Any] = {"disk": disk_preflight(root, entry["files"]["native.json"]["bytes"])}
    start = time.perf_counter()
    directory = snapshot(entry, work, validator, accepted_early_execution=early_digest)
    timings["intake_seconds"] = time.perf_counter() - start
    start = time.perf_counter()
    raw = RawIndex(directory, work / "neutral-index.sqlite")
    try:
        timings["index_universe_seconds"] = time.perf_counter() - start
        write_json(work / "exported-universe.json", raw.universe)
        if witness_plan is not None:
            witness = compare_witness(raw, witness_plan, work / "source-witness.json")
            require(
                witness["status"] == "MATCHED", "source witness mismatch: retained for classification, no publication"
            )
        start = time.perf_counter()
        projection = Projection(raw)
        expected = Expected(raw)
        timings["independent_projections_seconds"] = time.perf_counter() - start
        publisher = PublicationSession(expected, identity, subject)
        for method in methods:
            start = time.perf_counter()
            stage = root / "staging" / method / subject / identity["sha256"][:16]
            write_package(projection, method, subject, stage, identity)
            seal(stage)
            writer_seconds = time.perf_counter() - start
            destination = root / "outputs" / method / subject / identity["sha256"][:16]
            cell = publisher.publish(stage, destination, method, work / f"{method}-observation.json")
            cell["writer_seconds"] = writer_seconds
            cell["total_method_seconds"] = time.perf_counter() - start
            on_cell(cell)
            timings[method] = {
                "writer_seconds": writer_seconds,
                "total_seconds": cell["total_method_seconds"],
                "memory": memory_observation(),
            }
            write_json(work / "timings.json", timings)
            print(f"PUBLISHED {subject}/{method} {cell['terminal']} {cell['total_method_seconds']:.2f}s", flush=True)
        return timings
    finally:
        raw.close()
        gc.collect()


def campaign(
    locator: Path,
    validator_path: Path,
    root: Path,
    *,
    early_hammond_digest: str | None = None,
    max_elapsed_seconds: float = 7200,
    started_monotonic: float | None = None,
) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    require(
        not (root / "RESULT.json").exists(), "existing campaign requires explicit receipt-bound recovery, not overwrite"
    )
    location, validator = read(locator), read(validator_path)
    entries = {r["subject"]: r for r in location["subjects"]}
    require(set(entries) == set(SUBJECTS), "five-subject locator mismatch")
    runtime = environment_record()
    identity = implementation_identity(validator, runtime)
    write_json(root / "FROZEN_IMPLEMENTATION.json", identity)
    result: dict[str, Any] = {
        "gate": "GO_ADAPTER_IMPLEMENTATION_PARTIAL",
        "input_locator": {"path": str(locator), **binding(locator)},
        "implementation": {
            "path": str(root / "FROZEN_IMPLEMENTATION.json"),
            **binding(root / "FROZEN_IMPLEMENTATION.json"),
        },
        "cells": [
            {"subject": s, "method": m, "state": "UNSTARTED", "terminal": None} for m in METHODS for s in SUBJECTS
        ],
        "all_35_runnable_input_goal": "UNMET",
        "native_methods_run": False,
        "models_run": False,
    }

    def checkpoint(cell: dict[str, Any] | None = None) -> None:
        if cell:
            for i, old in enumerate(result["cells"]):
                if (old["subject"], old["method"]) == (cell["subject"], cell["method"]):
                    result["cells"][i] = cell
                    break
        result["verified_count"] = sum(c["state"] == "VERIFIED" for c in result["cells"])
        result["emitted_count"] = sum(c["terminal"] == EMITTED for c in result["cells"])
        result["unsupported_count"] = sum(c["terminal"] == "UNSUPPORTED_MANDATORY_EVIDENCE" for c in result["cells"])
        write_json(root / "RESULT.json", result)

    checkpoint()
    start = started_monotonic if started_monotonic is not None else time.perf_counter()
    for subject in SUBJECTS:
        if time.perf_counter() - start > max_elapsed_seconds:
            result["stop_reason"] = "SCHEDULING_CHECKPOINT_AT_SUBJECT_BOUNDARY"
            break
        try:
            subject_session(
                entries[subject],
                subject,
                METHODS,
                root,
                validator,
                identity,
                checkpoint,
                early_hammond_digest if subject == "hammond" else None,
                root / "source-witnesses" / f"{subject}-expectations.json",
            )
        except Exception:
            error = root / "development-failures" / f"{subject}-campaign-traceback.txt"
            error.parent.mkdir(exist_ok=True)
            error.write_text(traceback.format_exc(), encoding="utf-8")
            result["operational_failure"] = {
                "subject": subject,
                "path": str(error),
                **binding(error),
                "scientific_terminal": None,
                "classification": "REQUIRES_DIAGNOSIS_NOT_UNSUPPORTED",
            }
            checkpoint()
            raise
    if result["verified_count"] == 35:
        result["gate"] = "GO_NATIVE_ONLY_ADAPTER_V1_35_OUTCOMES_VERIFIED"
    checkpoint()
    return result


def run_native_adapter(
    *,
    input_root: Path,
    output_root: Path,
    method: str,
    subject_id: str,
    configuration: dict[str, Any] | None,
    command: Sequence[str],
    input_mode: str,
    verify_semantics: bool,
) -> GoRunOutcome:
    require(input_mode == "go-native-v1", "unsupported native input version")
    require(method in METHODS, "unsupported Go method")
    require(
        bool(subject_id) and subject_id not in {".", ".."} and not any(c in subject_id for c in "/\\:"),
        "subject_id must be one path component",
    )
    require(verify_semantics, "Go semantic verification cannot be disabled")
    validator = configured_validator(dict(configuration or {}))
    require(set(p.name for p in input_root.iterdir()) == set(MEMBERS), "native member set")
    require(not output_root.resolve().is_relative_to(input_root.resolve()), "output must be outside the native input")
    identity = implementation_identity(validator, environment_record())
    entry = {
        "native_directory_absolute": str(input_root.resolve()),
        "files": {n: binding(input_root / n) for n in MEMBERS},
    }
    # Reserve this subject's work before snapshotting. A retry cannot open or
    # truncate an earlier index, log, or package in the same run directory.
    (output_root / "subjects" / subject_id).mkdir(parents=True, exist_ok=False)
    cells: list[dict[str, Any]] = []
    subject_session(entry, subject_id, (method,), output_root, validator, identity, cells.append)
    return GoRunOutcome(Path(cells[0]["path"]), cells[0])
