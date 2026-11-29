"""Actual source-derived DCP inputs with atomic independent publication."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from pathlib import Path

from ..core.serialization import canonical_json_bytes, write_json
from .dcp_check import need
from .dcp_interpret import Project
from .dcp_v2_assemble import assemble
from .dcp_v2_check import check_source_schema, validate_semantics
from .dcp_v2_contract import CONTRACT, LOSSES, REQUIREMENTS
from .dcp_v2_identity import OriginalProducerEvidence
from .dcp_v2_policy import MODE
from .intake import binding, read
from .publication import members, seal


def ref(path):
    return {"path": str(path.resolve()), **binding(path)}


def check_reference(row):
    need(binding(Path(row["path"])) == {k: row[k] for k in ["bytes", "sha256"]}, "external member bytes changed")


def build(staging: Path, directory: Path, decisions: Path, old_index: Path, producer: dict) -> dict:
    need(not staging.exists(), "refuse staging overwrite")
    staging.mkdir(parents=True)
    schema = assemble(directory, decisions)
    subject = schema["subject"]
    p = Project(directory)
    tabledoc = {
        t["name"]: {
            "columns": [c["name"] for c in t["columns"]],
            "primaryKey": t["primary_key"]["names"],
            "foreignKeys": list(
                dict.fromkeys(
                    n
                    for r in schema["relationships"]
                    if r["source_table_id"] == t["table_id"]
                    for n in r["local_columns"]
                )
            ),
        }
        for t in schema["tables"]
    }
    source = next(c for c in read(old_index)["cells"] if c["subject"] == subject and c["method"] == "mo2om")
    structure = {
        "kind": "EXTERNAL_UNCHANGED_ADAPTED_FILE_CALL_INPUT",
        "original_index": ref(old_index),
        "subject": subject,
        "original_receipt_id": source["receipt_id"],
        "observation": source["observation"],
        "members": {
            k: v
            for k, v in source["scientific_members"].items()
            if k in {"file_calls.parquet", "call-contributions.jsonl", "entity-order-manifest.json", "units.json"}
        },
        "semantics": "Original Mo2oM bound file-call relation; DCP graph-loader integration deferred.",
    }
    need(
        "file_calls.parquet" in structure["members"] and "entity-order-manifest.json" in structure["members"],
        "missing original structural carrier",
    )
    for row in [structure["original_index"], structure["observation"], *structure["members"].values()]:
        check_reference(row)
    axis = read(Path(structure["members"]["entity-order-manifest.json"]["path"]))["data"]["emitted_unit_ids"]
    need(
        len(axis) == len(schema["ownership"]) and set(axis) == {u["unit_id"] for u in schema["ownership"]},
        "source structure file universe differs",
    )
    structure["axis_mapping"] = [
        {"unit_id": u["unit_id"], "document_ordinal": i, "external_ordinal": axis.index(u["unit_id"])}
        for i, u in enumerate(schema["ownership"])
    ]
    structure["axis_rule"] = (
        "Join by original unit_id; explicit ordinal mapping, never assume identical document and structural positions."
    )
    identity = hashlib.sha256(
        canonical_json_bytes(
            {
                "mode": MODE,
                "subject": subject,
                "dependencies": schema["dependencies"],
                "producer": producer,
                "structure": structure,
            }
        )
    ).hexdigest()
    values = {
        "schema-evidence.json": schema,
        "data.json": tabledoc,
        "relationships.json": {
            "input_mode": MODE,
            "scope": schema["scope"]["scope_id"],
            "relationships": schema["relationships"],
        },
        "table-order.json": [{"table_id": t["table_id"], "name": t["name"]} for t in schema["tables"]],
        "file-ownership.json": schema["ownership"],
        "source-structure-reference.json": structure,
        "consumer-input-contract.json": CONTRACT,
        "adapter-loss-ledger.json": LOSSES,
        "requirement-status.json": REQUIREMENTS,
        "coverage-summary.json": schema["populations"],
        "run-manifest.json": {
            "format": MODE,
            "subject": subject,
            "method": "dcp",
            "input_identity": identity,
            "terminal": "EMITTED_EXPLICIT_ADAPTED_INPUT",
            "producer": producer,
            "dependencies": schema["dependencies"],
            "source_scope": schema["scope"],
            "external_source_structure": structure,
        },
        "execution-record.json": {
            "adapter": "STATIC_SOURCE_INTERPRETATION_ONLY",
            "database_application_migrations": "NOT_EXECUTED",
            "methods_models": "NOT_RUN",
            "consumer_bridge": "NOT_IMPLEMENTED",
            "native_equivalence": "NOT_ESTABLISHED",
        },
    }
    for name, value in values.items():
        write_json(staging / name, value)
    (staging / "original-source-observations.json").write_bytes(
        (directory / "candidates/source-evidence.json").read_bytes()
    )
    with (staging / "source-documents.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for unit in schema["ownership"]:
            raw = p.sources[unit["unit_id"]]
            row = {
                "unit_id": unit["unit_id"],
                "path": unit["path"],
                "source_sha256": hashlib.sha256(raw).hexdigest(),
                "bytes": len(raw),
                "text": raw.decode("utf-8"),
            }
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    seal(staging)
    return {"identity": identity, "subject": subject}


MEMBERS = {
    "schema-evidence.json",
    "original-source-observations.json",
    "data.json",
    "relationships.json",
    "table-order.json",
    "file-ownership.json",
    "source-documents.jsonl",
    "source-structure-reference.json",
    "consumer-input-contract.json",
    "adapter-loss-ledger.json",
    "requirement-status.json",
    "coverage-summary.json",
    "run-manifest.json",
    "execution-record.json",
    "checksums.sha256",
    "package-checksums.sha256",
}


def verify_carriers(
    root: Path,
    schema: dict,
    expected: dict,
    p: Project,
    producer: dict,
    old_index: Path,
    *,
    original_producer_evidence: OriginalProducerEvidence | None = None,
) -> dict:
    """Check an already independently reconstructed boundary, never writer formatters."""
    before = members(root)
    need(set(before) == MEMBERS, "package membership differs")
    for name, excluded in [
        ("checksums.sha256", {"execution-record.json", "checksums.sha256", "package-checksums.sha256"}),
        ("package-checksums.sha256", {"package-checksums.sha256"}),
    ]:
        need(
            (root / name).read_text(encoding="utf-8")
            == "".join(f"{r['sha256']}  {n}\n" for n, r in before.items() if n not in excluded),
            "checksum/membership mismatch",
        )
    need(read(root / "schema-evidence.json") == schema, "schema carrier differs from supplied verification value")
    validate_semantics(schema, expected, p)
    need(
        binding(root / "original-source-observations.json")
        == {k: schema["dependencies"]["original_observations"][k] for k in ["bytes", "sha256"]},
        "complete original observation payload changed",
    )
    doc = read(root / "data.json")
    need(list(doc) == sorted(expected), "table text order/population changed")
    for name, t in expected.items():
        need(set(doc[name]) == {"columns", "primaryKey", "foreignKeys"}, "table text field roles changed")
        need(
            doc[name]["columns"] == [c["name"] for c in t["columns"]] and doc[name]["primaryKey"] == t["pk"],
            "wrong table text columns/PK",
        )
        need(
            doc[name]["foreignKeys"] == list(dict.fromkeys(c for r in t["fks"] for c in r["local_columns"])),
            "wrong legacy local FK token list",
        )
    relations = read(root / "relationships.json")
    need(
        relations
        == {"input_mode": MODE, "scope": schema["scope"]["scope_id"], "relationships": schema["relationships"]},
        "authoritative relationship carrier differs",
    )
    need(
        read(root / "table-order.json") == [{"table_id": t["table_id"], "name": t["name"]} for t in schema["tables"]],
        "table axis differs",
    )
    need(read(root / "file-ownership.json") == schema["ownership"], "ownership carrier differs")
    docs = [json.loads(line) for line in (root / "source-documents.jsonl").read_text(encoding="utf-8").splitlines()]
    need(
        [r["unit_id"] for r in docs] == [r["unit_id"] for r in schema["ownership"]], "source document population/order"
    )
    for r in docs:
        f = p.files[r["unit_id"]]
        raw = p.sources[r["unit_id"]]
        need(
            r["path"] == f["data"]["path"]
            and r["text"].encode("utf-8") == raw
            and r["bytes"] == len(raw)
            and r["source_sha256"] == f["data"]["sha256"],
            "source document content/identity changed",
        )
    need(read(root / "consumer-input-contract.json") == CONTRACT, "consumer contract weakened")
    need(read(root / "adapter-loss-ledger.json") == LOSSES, "scientific loss metadata changed")
    need(read(root / "requirement-status.json") == REQUIREMENTS, "unknown/requirements promoted")
    need(read(root / "coverage-summary.json") == schema["populations"], "coverage denominators differ")
    run = read(root / "run-manifest.json")
    need(
        run["format"] == MODE
        and run["subject"] == p.subject
        and run["method"] == "dcp"
        and run["terminal"] == "EMITTED_EXPLICIT_ADAPTED_INPUT",
        "terminal/mode metadata wrong",
    )
    need(
        run["producer"] == producer
        and run["dependencies"] == schema["dependencies"]
        and run["source_scope"] == schema["scope"],
        "producer or source inputs changed",
    )
    if original_producer_evidence is None:
        for r in producer["files"]:
            check_reference(r)
    else:
        need(
            isinstance(original_producer_evidence, OriginalProducerEvidence),
            "explicit original producer evidence required",
        )
        original_producer_evidence.authenticate(producer)
    for r in producer["runtime"]["binaries"].values():
        check_reference(r)
    structure = read(root / "source-structure-reference.json")
    need(structure == run["external_source_structure"], "structural reference changed")
    original = next(c for c in read(old_index)["cells"] if c["subject"] == p.subject and c["method"] == "mo2om")
    need(
        structure["original_index"] == ref(old_index)
        and structure["subject"] == p.subject
        and structure["original_receipt_id"] == original["receipt_id"]
        and structure["observation"] == original["observation"],
        "structural original receipt identity differs",
    )
    required = {"file_calls.parquet", "entity-order-manifest.json", "units.json"}
    need(required <= structure["members"].keys(), "structural carriers omitted")
    for name, r in structure["members"].items():
        need(r == original["scientific_members"][name], "structural member redirect")
        check_reference(r)
    check_reference(structure["observation"])
    axis = read(Path(structure["members"]["entity-order-manifest.json"]["path"]))["data"]["emitted_unit_ids"]
    need(
        len(axis) == len(docs) and set(axis) == {d["unit_id"] for d in docs},
        "original structural unit population differs",
    )
    need(
        structure["axis_mapping"]
        == [
            {"unit_id": d["unit_id"], "document_ordinal": i, "external_ordinal": axis.index(d["unit_id"])}
            for i, d in enumerate(docs)
        ],
        "external structure/document axis mapping differs",
    )
    identity = hashlib.sha256(
        canonical_json_bytes(
            {
                "mode": MODE,
                "subject": p.subject,
                "dependencies": schema["dependencies"],
                "producer": producer,
                "structure": structure,
            }
        )
    ).hexdigest()
    need(run["input_identity"] == identity, "input identity mismatch")
    need(
        read(root / "execution-record.json")
        == {
            "adapter": "STATIC_SOURCE_INTERPRETATION_ONLY",
            "database_application_migrations": "NOT_EXECUTED",
            "methods_models": "NOT_RUN",
            "consumer_bridge": "NOT_IMPLEMENTED",
            "native_equivalence": "NOT_ESTABLISHED",
        },
        "execution claims changed",
    )
    return before


def negative_carrier_checks(
    root: Path, schema: dict, expected: dict, p: Project, producer: dict, old_index: Path
) -> list[dict]:
    """Resealed negative copies in memory-backed small staging; no repeated source parse."""
    original = {n: (root / n).read_bytes() for n in MEMBERS}
    results = []
    cases = [
        ("wrong_table", "data.json", lambda v: v.update({"invented_table": v[next(iter(v))]})),
        ("wrong_column", "data.json", lambda v: v[next(iter(v))]["columns"].append("invented_column")),
        ("wrong_pk", "data.json", lambda v: v[next(iter(v))]["primaryKey"].append("invented_pk")),
        ("wrong_mapping", "file-ownership.json", lambda v: v[0].update(table_ids=["wrong_table"])),
        ("loss_erased", "adapter-loss-ledger.json", lambda v: v.update(native_algorithm_equivalence="ESTABLISHED")),
        ("false_terminal", "run-manifest.json", lambda v: v.update(terminal="UNSUPPORTED")),
        ("false_ready", "consumer-input-contract.json", lambda v: v.update(native_ready=True)),
        ("false_unknown", "requirement-status.json", lambda v: v.update(deployed_database_parity="VERIFIED")),
    ]
    if schema["relationships"]:
        cases.append(
            (
                "wrong_fk_target",
                "relationships.json",
                lambda v: v["relationships"][0].update(target_table_id="wrong_id"),
            )
        )
    try:
        for label, name, mutate in cases:
            value = json.loads(original[name])
            mutate(value)
            write_json(root / name, value)
            seal(root)
            try:
                verify_carriers(root, schema, expected, p, producer, old_index)
            except (AssertionError, ValueError, KeyError) as exc:
                results.append({"case": label, "result": "REJECTED_AFTER_RESEAL", "reason": str(exc)})
            else:
                raise AssertionError("negative mutation accepted: " + label)
            for member in [name, "checksums.sha256", "package-checksums.sha256"]:
                (root / member).write_bytes(original[member])
    finally:
        for name, data in original.items():
            (root / name).write_bytes(data)
    return results


def negative_semantic_checks(schema: dict, expected: dict, p: Project) -> list[dict]:
    results = []

    def first(value):
        return value["tables"][0]

    cases = [
        ("omitted_source_required_table", lambda v: v["tables"].pop()),
        ("coordinated_column_omission", lambda v: first(v)["columns"].pop()),
        ("wrong_source_origin", lambda v: first(v).update(name_origin="DEPLOYED_CATALOG")),
        ("wrong_ordered_key", lambda v: first(v)["primary_key"].update(names=["invented"])),
        (
            "unknown_ownership_promoted_empty",
            lambda v: first(v)["ownership"].update(state="NO_EXCLUSIVE_AUTHORED_OWNER", owners=[]),
        ),
        ("fake_clustering_conflict_count", lambda v: v["populations"].update(actual_label_conflicts=0)),
    ]
    if schema["relationships"]:
        cases.append(("coordinated_wrong_fk_endpoint", lambda v: v["relationships"][0].update(target_table="invented")))
    for label, mutate in cases:
        value = copy.deepcopy(schema)
        mutate(value)
        try:
            validate_semantics(value, expected, p)
        except (AssertionError, ValueError, KeyError, StopIteration) as exc:
            results.append({"case": label, "result": "REJECTED_AGAINST_SOURCE_RECONSTRUCTION", "reason": str(exc)})
        else:
            raise AssertionError("semantic mutation accepted: " + label)
    return results


def publish(
    staging: Path,
    destination: Path,
    directory: Path,
    decisions: Path,
    producer: dict,
    old_index: Path,
    receipt_path: Path,
) -> dict:
    need(not destination.exists(), "refuse published package overwrite")
    start = time.monotonic()
    schema = read(staging / "schema-evidence.json")
    check, expected = check_source_schema(directory, decisions, schema)
    p = Project(directory)
    before = verify_carriers(staging, schema, expected, p, producer, old_index)
    negatives = negative_carrier_checks(staging, schema, expected, p, producer, old_index)
    semantic_negatives = negative_semantic_checks(schema, expected, p)
    need(members(staging) == before, "staging changed during independent checks")
    receipt = {
        "format": "DCP_V2_INDEPENDENT_RECEIPT",
        "terminal": "EMITTED_EXPLICIT_ADAPTED_INPUT",
        "subject": p.subject,
        "mode": MODE,
        "independent_source_check": check,
        "resealed_negative_checks": negatives,
        "source_semantic_negative_checks": semantic_negatives,
        "members": before,
        "producer": producer,
        "dependencies": schema["dependencies"],
        "seconds": time.monotonic() - start,
        "scope": "Four new adapted inputs only; original method algorithms were not executed.",
    }
    receipt["receipt_id"] = hashlib.sha256(canonical_json_bytes(receipt)).hexdigest()
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staging, destination)
    receipt["published_path"] = str(destination.resolve())
    write_json(receipt_path, receipt)
    return {
        "method": "dcp",
        "subject": p.subject,
        "path": str(destination.resolve()),
        "terminal": "EMITTED_EXPLICIT_ADAPTED_INPUT",
        "mode": MODE,
        "receipt": ref(receipt_path),
        "receipt_id": receipt["receipt_id"],
        "members": before,
        "populations": schema["populations"],
        "consumer_readiness": "NOT_IMPLEMENTED",
        "method_execution": "NOT_RUN",
    }
