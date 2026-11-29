"""Public supplemental dispatch over the three supported existing Go verifiers."""

import argparse
import json
import time
import uuid
from pathlib import Path

from ..core.producer_snapshot import ExactByteMap, authenticate, file_identity, reference, verifier_identity
from ..core.serialization import write_json
from .contracts import PROFILE, TREATMENTS, check
from .intake import RawIndex, read
from .publication import environment_record, members, verify_seal

SELECTOR_SHA256 = "e4ad35e7675c707b727551ec93df0fccacbda253baa0904abe3cf22b7f678903"


def authenticate_source_files(producer, mapping, *, native=False, current_runtime=None):
    for row in producer["files"]:
        original = {k: row[k] for k in ("path", "bytes", "sha256")}
        if native:
            original["path"] = "go-native-producer:" + producer["sha256"] + "/" + row["path"]
        mapping.resolve(original)
    runtime = producer["runtime"]
    if native:
        for path, item in runtime["binaries"].items():
            authenticate({"path": path, **item})
        current = current_runtime if current_runtime is not None else environment_record()
        check(current["packages"] == runtime["packages"], "historical Go numerical dependency bytes differ")
        check(current["locks_unchanged"] == runtime["locks_unchanged"], "historical Go runtime lock bytes differ")
    else:

        def visit(value):
            if isinstance(value, dict):
                if {"path", "bytes", "sha256"} <= value.keys():
                    authenticate(value)
                for item in value.values():
                    visit(item)
            elif isinstance(value, list):
                for item in value:
                    visit(item)

        visit(runtime)


def dispatch(run):
    if run.get("format") == "DCP_GO_FILE_XORM_DECLARED_LOGICAL_SCHEMA_V1":
        return "xorm-v1"
    if run.get("format") == "DCP_GO_FILE_SOURCE_SCHEMA_ENDPOINTS_V2":
        return "endpoint-v2"
    data = run.get("data", {})
    if (
        data.get("profile_id") == PROFILE
        and data.get("method") != "data-centric"
        and data.get("treatment_id") == TREATMENTS.get(data.get("method"))
    ):
        return "native-v1"
    raise ValueError("unsupported Go package version/treatment")


def verify_selected(root, evidence, output, scratch):
    root, output, scratch = Path(root).resolve(), Path(output).resolve(), Path(scratch).resolve()
    check(
        not output.exists() and not output.is_relative_to(root) and not scratch.is_relative_to(root),
        "Go supplemental output/scratch must be external",
    )
    refs = read(Path(evidence))
    check(refs["selector"]["sha256"] == SELECTOR_SHA256, "unsupported selected Go reference")
    selected = read(authenticate(refs["selector"]))
    cell = next((c for c in selected["cells"] if Path(c["path"]).resolve() == root), None)
    check(cell is not None, "Go package not in selected reference")
    mapping = ExactByteMap(refs["mapping"])
    before = members(root)
    original_members = cell.get("members") or {
        n: {k: r[k] for k in ("bytes", "sha256")} for n, r in cell["scientific_members"].items()
    }
    check(before == original_members, "selected Go package bytes/membership changed")
    receipt_ref = cell.get("receipt", cell.get("observation"))
    authenticate(receipt_ref)
    run = read(root / "run-manifest.json")
    route = dispatch(run)
    current = verifier_identity()
    current_go_runtime = environment_record()
    started = time.perf_counter()
    if route == "native-v1":
        from .verify import Expected, verify_package

        producer = run["data"]["implementation"]
        authenticate_source_files(producer, mapping, native=True, current_runtime=current_go_runtime)
        verify_seal(root)
        old_index = authenticate(selected["original_go_index"])
        from .intake import validator_identity

        validator = read(old_index.parent / "VALIDATOR_IDENTITY.json")
        check(
            {k: validator[k] for k in ("receipt_sha256", "binding")} == producer["validator"],
            "historical Go validator binding differs",
        )
        validator_identity(validator)
        directory = old_index.parent / "subjects" / cell["subject"] / "native-snapshot"
        check(
            {n: file_identity(directory / n) for n in run["data"]["inputs"]} == run["data"]["inputs"],
            "original Go input bytes differ",
        )
        scratch.mkdir(parents=True, exist_ok=True)
        raw = RawIndex(directory, scratch / ("verify-" + uuid.uuid4().hex + ".sqlite"))
        try:
            result = verify_package(Expected(raw), root, cell["method"], cell["subject"], producer)
            raw.assert_bound()
        finally:
            raw.close()
    elif route == "xorm-v1":
        from .dcp_successor import verify

        producer = run["producer"]
        check(producer == cell["producer"], "XORM original producer differs")
        authenticate_source_files(producer, mapping)
        inventory = read(root / "dcp-evidence-inventory.json")
        source = authenticate(inventory["source_evidence"])
        result = verify(source.parent.parent, root)
    else:
        from .dcp_interpret import Project
        from .dcp_v2_check import check_source_schema
        from .dcp_v2_identity import OriginalProducerEvidence
        from .dcp_v2_package import verify_carriers

        producer = run["producer"]
        schema = read(root / "schema-evidence.json")
        check(
            current_go_runtime["packages"] == producer["runtime"]["packages"],
            "historical Go numerical dependency bytes differ",
        )
        check(
            current_go_runtime["locks_unchanged"] == producer["runtime"]["locks_unchanged"],
            "historical Go runtime lock bytes differ",
        )
        directory = authenticate(schema["dependencies"]["catalog"]).parent
        decisions = authenticate(schema["dependencies"]["decisions"])
        old_index = authenticate(selected["original_go_index"])
        original = OriginalProducerEvidence(refs["endpoint_original_producer_map"])
        project = Project(directory)
        observation, expected = check_source_schema(directory, decisions, schema, project=project)
        carrier = verify_carriers(
            root, schema, expected, project, producer, old_index, original_producer_evidence=original
        )
        result = {"observation": observation, "carrier": carrier}
    check(members(root) == before, "Go package changed during supplemental verification")
    check(verifier_identity() == current, "Go current verifier/runtime changed")
    check(environment_record() == current_go_runtime, "Go current dependency/runtime changed")
    record = {
        "format": "GO_SUPPLEMENTAL_VERIFICATION_V1",
        "status": "PASS",
        "dispatch": route,
        "subject": cell["subject"],
        "method": cell["method"],
        "original_selector": refs["selector"],
        "original_package": str(root),
        "original_members": before,
        "original_receipt": receipt_ref,
        "original_producer": producer,
        "source_mapping": refs["mapping"],
        "current_verifier": {**current, "go_runtime": current_go_runtime},
        "fresh_observation": result,
        "seconds": time.perf_counter() - started,
        "method_execution": False,
    }
    write_json(output, record)
    return record


def main(argv):
    parser = argparse.ArgumentParser(prog="m2m-adapters verify-go")
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument(
        "--evidence", type=Path, required=True, help="pinned selector and original-source map references"
    )
    parser.add_argument("--output", type=Path, required=True, help="fresh external supplemental verification JSON")
    parser.add_argument(
        "--scratch", type=Path, required=True, help="external fresh neutral verification index directory"
    )
    args = parser.parse_args(argv)
    result = verify_selected(args.run_root, args.evidence, args.output, args.scratch)
    print(json.dumps({"status": result["status"], "dispatch": result["dispatch"], "record": reference(args.output)}))
    return 0
