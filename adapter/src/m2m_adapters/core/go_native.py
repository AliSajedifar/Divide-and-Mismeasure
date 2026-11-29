"""The bounded Go file-unit intake. Java owns native identity/semantic validation."""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from jsonschema import Draft202012Validator

from .profile import _data_path
from .relations import directed_counts
from .serialization import canonical_json_bytes, write_json, write_npy
from .text import build_tfidf, tokenize, utf8_sort_key

INPUT_MEMBERS = ("input.json", "native.json", "validation.json", "complete.json")
TREATMENT = "HIERDEC_GO_FILE_STATIC_V1"
SETTINGS = {
    "source_policy": "ACTIVE_OK_SELECTED_AUTHORED_PRODUCTION_NONBLANK_DECLARATION",
    "entity_mapping": "OWN_PHYSICAL_SOURCE_FILE",
    "edge_policy": "DISTINCT_BOUND_LOCAL_CALL_SITES_BOTH_UNITS_ADMITTED",
    "edge_bases": ["DIRECT_DECLARATION", "INTERFACE_DECLARATION"],
    "diagonal": "KEEP",
    "candidates": "EXCLUDED",
    "token_policy": "IDENTIFIER_ONCE_EXCEPT_PACKAGE_LABEL_BLANK",
    "tokenizer": "m2m_identifier_components_lowercase_no_stopwords_v1",
    "tf": "RAW", "idf": "ln((1+N)/(1+df))+1", "normalization": "ROW_L2_ZERO_ROWS_STAY_ZERO",
    "vocabulary_order": "UTF8",
}
ARTIFACTS = (
    "units.json", "entity-to-unit.ndjson", "structural/file_calls.npy",
    "semantic/file_tfidf.npy", "structural/file_names.json", "semantic/file_names.json",
    "hierdec-input.json", "projection.json",
)
CALLABLE = {"FUNCTION", "METHOD", "INTERFACE_METHOD", "INIT_FUNCTION", "CLOSURE"}


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(f"go-native-v1: {message}")


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@dataclass
class NativeContext:
    """One immutable byte snapshot, validated once before constructing the index."""

    input: dict[str, Any]
    native: dict[str, Any]
    bindings: dict[str, dict[str, Any]]

    @classmethod
    def open(cls, root: Path, *, classpath: str, java: str) -> NativeContext:
        raw = {name: (root / name).read_bytes() for name in INPUT_MEMBERS}
        # Validate the exact bytes later projected, not a concurrently mutable directory.
        # The existing validator checks closed shapes/versions, identities, counts,
        # completion hashes, validation receipt, source inventory and semantic joins.
        with tempfile.TemporaryDirectory(prefix="go-native-intake-") as temporary:
            snapshot = Path(temporary)
            for name, data in raw.items():
                (snapshot / name).write_bytes(data)
            result = subprocess.run(
                [java, "-cp", classpath, "org.mono2micro.goparser.Main", "validate", str(snapshot)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            )
            _check(result.returncode == 0, f"native Java validator exited {result.returncode}: "
                   f"{result.stderr.strip() or result.stdout.strip()}")
        native = json.loads(raw["native.json"])
        _check(native["contract_version"] == "go-native-v1" and native["identity_version"] == "go-id-v1",
               "unsupported native contract/identity version")
        _check(native["analysis"]["semantic_status"] == "COMPLETE",
               "PARTIAL input cannot produce primary output; diagnostic preview is not implemented")
        return cls(json.loads(raw["input.json"]), native,
                   {name: {"sha256": _sha(data), "bytes": len(data)} for name, data in raw.items()})


class NativeIndex:
    """Projection joins/admission only; no second Go type or identity engine."""

    def __init__(self, context: NativeContext):
        self.context = context
        self.records = {row["id"]: row for row in context.native["records"]}
        _check(len(self.records) == len(context.native["records"]), "duplicate record ID")
        self.files = self.family("file")
        self.declarations = self.family("declaration")
        self.occurrences = self.family("occurrence")
        declarations_by_file: dict[str, list[dict[str, Any]]] = {}
        for row in [*self.declarations, *self.occurrences]:
            file_id = self.local(row["data"]["file"], "file")["id"]
            _check(row["data"]["span"]["file"]["id"] == file_id, "physical file/span disagreement")
            if row["family"] == "declaration":
                declarations_by_file.setdefault(file_id, []).append(row)
        self.units: list[dict[str, Any]] = []
        self.exclusions: dict[str, str] = {}
        for row in self.files:
            data = row["data"]
            reason = self.file_reason(data, declarations_by_file.get(row["id"], []))
            if reason:
                self.exclusions[row["id"]] = reason
            else:
                package = self.local(data["package"], "package")["data"]
                self.units.append({"unit_id": row["id"], "module_root": package["module_root"],
                                   "path": data["path"], "source_sha256": data["sha256"]})
        self.units.sort(key=lambda unit: tuple(utf8_sort_key(unit[key]) for key in ("module_root", "path", "unit_id")))
        self.ids = [unit["unit_id"] for unit in self.units]
        self.admitted = set(self.ids)
        self.mapping = []
        for row in self.declarations:
            file_id = row["data"]["file"]["id"]
            mapped = {"entity_id": row["id"], "file_id": file_id,
                      "disposition": "ADMITTED" if file_id in self.admitted else "EXCLUDED",
                      "reason": "OWN_SOURCE_FILE" if file_id in self.admitted else self.exclusions[file_id]}
            if file_id in self.admitted:
                mapped["unit_id"] = file_id
            self.mapping.append(mapped)

    def family(self, family: str) -> list[dict[str, Any]]:
        return sorted((row for row in self.records.values() if row["family"] == family),
                      key=lambda row: utf8_sort_key(row["id"]))

    def local(self, ref: dict[str, Any], family: str) -> dict[str, Any]:
        _check(ref.get("scope") == "LOCAL" and ref.get("id") in self.records, "missing local join")
        row = self.records[ref["id"]]
        _check(row["family"] == family, f"expected {family} join")
        return row

    @staticmethod
    def file_reason(data: dict[str, Any], declarations: list[dict[str, Any]]) -> str:
        # UNKNOWN is reported before other exclusions, never silently treated as authored.
        if data["role"] == "UNKNOWN" or data["origin"] == "UNKNOWN":
            return "UNKNOWN_ROLE_OR_ORIGIN"
        if data["origin"] == "GENERATED":
            return "GENERATED"
        if data["role"] != "PRODUCTION":
            return "ROLE_" + data["role"]
        if data["membership"] != "ACTIVE":
            return "MEMBERSHIP_" + data["membership"]
        if data["parse_status"] != "OK":
            return "PARSE_" + data["parse_status"]
        if data["semantic_inclusion"] != "SELECTED":
            return "NOT_SEMANTICALLY_SELECTED"
        if not data["path"].endswith(".go"):
            return "NON_GO_SOURCE"
        if not any(row["data"]["kind"] != "BLANK_BINDING" and row["data"].get("name") != "_"
                   for row in declarations):
            return "NO_NONBLANK_DECLARATION"
        return ""

    def project(self) -> tuple[Any, Any, dict[str, Any]]:
        contributions, excluded = [], []
        counts: dict[str, Counter[str]] = {unit: Counter() for unit in self.ids}
        for row in self.occurrences:
            data, site_id = row["data"], row["id"]
            source = data["file"]["id"]
            kind = data["kind"]
            if (kind == "IDENTIFIER" and source in self.admitted
                    and data["role"] not in {"PACKAGE", "LABEL"} and data["source_text"] != "_"):
                counts[source].update(tokenize(data["source_text"], excluded_tokens=()))
            reason = ""
            target_file = ""
            if kind == "UNCLASSIFIED_APPLICATION":
                reason = "APPLICATION_CLASSIFICATION_UNAVAILABLE"
            elif kind != "CALL":
                reason = "CONVERSION" if kind == "CONVERSION" else "NOT_CALL_" + kind
            elif data["binding"]["status"] != "BOUND":
                reason = "BINDING_" + data["binding"]["status"]
            elif data["binding"]["target"]["scope"] != "LOCAL":
                reason = "TARGET_" + data["binding"]["target"]["scope"]
            else:
                target = self.local(data["binding"]["target"], "declaration")["data"]
                _check(target["kind"] in CALLABLE, "BOUND target is not callable")
                target_file = target["file"]["id"]
                if source not in self.admitted:
                    reason = "SOURCE_FILE_" + self.exclusions[source]
                elif target_file not in self.admitted:
                    reason = "TARGET_FILE_" + self.exclusions[target_file]
                elif data["dispatch"]["kind"] not in {"DIRECT", "INTERFACE"}:
                    reason = "DISPATCH_" + data["dispatch"]["kind"]
            if reason:
                excluded.append({"site_id": site_id, "reason": reason})
            else:
                contributions.append({"site_id": site_id, "source_unit_id": source,
                                      "target_unit_id": target_file,
                                      "edge_basis": data["dispatch"]["kind"] + "_DECLARATION"})
        calls = directed_counts(self.ids, [(row["source_unit_id"], row["target_unit_id"]) for row in contributions])
        tfidf = build_tfidf(self.ids, {}, token_counts_by_id=counts)
        projection = {
            "version": "go-projection-v1", "input_native_sha256": self.context.bindings["native.json"]["sha256"],
            "treatment_id": TREATMENT, "unit_count": len(self.ids), "contributions": contributions,
            "excluded_occurrences": excluded,
            "excluded_files": [{"file_id": row["id"], "reason": self.exclusions[row["id"]]}
                               for row in self.files if row["id"] in self.exclusions],
            "vocabulary": list(tfidf.vocabulary), "settings": SETTINGS,
        }
        return calls, tfidf.matrix, projection


@dataclass(frozen=True)
class NativeRunOutcome:
    run_root: Path
    completion: dict[str, Any]
    operational_duration_millis: int

    @property
    def process_success(self) -> bool:
        return self.completion["status"] == "COMPLETE"

    def as_record(self) -> dict[str, Any]:
        return {"input_mode": "go-native-v1", "treatment_id": TREATMENT,
                "terminal": "EMITTED_VALIDATED_FILE_INPUT", "adapter_execution": "COMPLETE",
                "method_execution": "NOT_RUN", "evaluation": "NOT_EVALUATED",
                "unit_count": self.completion["unit_count"],
                "input_native_sha256": self.completion["inputs"]["native.json"]["sha256"],
                "operational_duration_millis": self.operational_duration_millis}


def run_native_adapter(*, input_root: Path, output_root: Path, method: str, subject_id: str,
                       configuration: dict[str, Any] | None, command: Sequence[str],
                       input_mode: str, verify_semantics: bool) -> NativeRunOutcome:
    start = time.perf_counter()
    _check(input_mode == "go-native-v1", "unsupported native input version")
    _check(method == "hierdec", "only hierdec supports go-native-v1")
    _check(verify_semantics, "native semantic validation cannot be disabled")
    config = dict(configuration or {})
    _check(not set(config) - {"native_validator_classpath", "java_executable"}, "unknown native configuration")
    classpath = config.get("native_validator_classpath")
    java = config.get("java_executable", "java")
    _check(isinstance(classpath, str) and bool(classpath), "native_validator_classpath is required")
    _check(isinstance(java, str) and bool(java), "java_executable must be a nonempty string")
    _check(bool(subject_id.strip()), "subject label must be nonempty")
    destination = output_root.resolve()
    _check(not destination.exists(), f"conflicting output destination: {destination}")
    context = NativeContext.open(input_root.resolve(), classpath=classpath, java=java)
    index = NativeIndex(context)
    calls, tfidf, projection = index.project()
    method_input = {
        "contract_version": "go-hierdec-files-v1", "treatment_id": TREATMENT,
        "approach": "hierDec", "granularity": "file",
        "structural": {"features_path": "structural/file_calls.npy", "atoms_path": "structural/file_names.json",
                       "similarity": "call"},
        "semantic": {"features_path": "semantic/file_tfidf.npy", "atoms_path": "semantic/file_names.json",
                     "aggregation": "mean"},
        "clustering": {"atoms": index.ids},
    }
    schema = json.loads(_data_path("schemas", "go-hierdec-files-v1.schema.json").read_bytes())
    Draft202012Validator(schema).validate(method_input)
    destination.mkdir(parents=True, exist_ok=False)
    # A failure retains its incomplete directory, never a primary completion marker.
    write_json(destination / "units.json", index.units)
    (destination / "entity-to-unit.ndjson").write_bytes(
        b"".join(canonical_json_bytes(row).rstrip(b"\n") + b"\n" for row in index.mapping))
    write_npy(destination / "structural/file_calls.npy", calls)
    write_npy(destination / "semantic/file_tfidf.npy", tfidf)
    for path in ("structural/file_names.json", "semantic/file_names.json"):
        write_json(destination / path, index.ids)
    write_json(destination / "hierdec-input.json", method_input)
    write_json(destination / "projection.json", projection)
    for path, expected in (("structural/file_calls.npy", calls), ("semantic/file_tfidf.npy", tfidf)):
        actual = np.load(destination / path, allow_pickle=False)
        _check(actual.dtype.str == "<f8" and actual.flags.c_contiguous and np.array_equal(actual, expected),
               f"NPY readback mismatch: {path}")
    completion = {
        "version": "go-adapter-completion-v1", "adapter_version": "go-native-adapter-v1",
        "status": "COMPLETE", "semantic_status": "COMPLETE", "treatment_id": TREATMENT,
        "inputs": context.bindings, "configuration": SETTINGS, "unit_count": len(index.ids),
        "method_execution": "NOT_RUN", "evaluation": "NOT_EVALUATED",
        "artifacts": {name: {"sha256": _sha((destination / name).read_bytes()),
                             "bytes": (destination / name).stat().st_size} for name in ARTIFACTS},
    }
    write_json(destination / "complete.json", completion)
    elapsed = int((time.perf_counter() - start) * 1000)
    return NativeRunOutcome(destination, completion, elapsed)
