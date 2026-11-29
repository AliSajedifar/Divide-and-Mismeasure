"""Focused rich-fixture checks for the authorized seven-method Go profile."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from m2m_adapters.core.serialization import write_json
from m2m_adapters.go_adapter.campaign import run_native_adapter
from m2m_adapters.go_adapter.contracts import METHODS, InputError, VerificationError
from m2m_adapters.go_adapter.intake import RawIndex, read, sha, configured_validator, validator_identity
from m2m_adapters.go_adapter.produce import entity_rows, write_package
from m2m_adapters.go_adapter.projection import Projection
from m2m_adapters.go_adapter.publication import seal, verify_seal
from m2m_adapters.go_adapter.verify import Expected, verify_package

FIXTURE = Path(__file__).parent / "fixtures/go-native-rich"
IDENTITY = {"sha256": "fixture-only", "validator": {}, "runtime": {}, "git_head": "fixture", "git_status": "fixture"}


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    root = tmp_path_factory.mktemp("go-profile")
    raw = RawIndex(FIXTURE, root / "raw.sqlite")
    producer, expected = Projection(raw), Expected(raw)
    for method in METHODS:
        path = root / method
        write_package(producer, method, "fixture", path, IDENTITY)
        seal(path)
        verify_seal(path)
        verify_package(expected, path, method, "fixture", IDENTITY)
    yield root, raw, producer, expected
    raw.close()


def test_native_validator_actual_shape_and_version_rejection(tmp_path):
    identity = configured_validator({"native_validator_build": os.environ["M2M_GO_VALIDATOR_BUILD"]})
    validator_identity(identity)
    command = [identity["java"], "-cp", identity["classpath"], "org.mono2micro.goparser.Main"]
    process = subprocess.run([*command, "validate", str(FIXTURE.resolve())], capture_output=True, text=True)
    assert process.returncode == 0, process.stderr
    native = read(FIXTURE / "native.json")
    native["format_version"] = "go-native-v2"
    write_json(tmp_path / "native.json", native)
    rejected = subprocess.run(
        [
            *command,
            "validate-file",
            str((FIXTURE / "input.json").resolve()),
            str(tmp_path / "native.json"),
            str(tmp_path / "report.json"),
        ],
        capture_output=True,
        text=True,
    )
    assert rejected.returncode != 0
    assert "format_version" in rejected.stderr or "format_version" in (tmp_path / "report.json").read_text()


def test_hand_enumerated_carriers_text_and_unknowns(sample):
    root, raw, p, e = sample
    assert raw.universe["variants"]["occurrence/CALL"] == 16
    assert len(p.calls) == len(e.c_sites) == 13
    assert len(p.types) == 66
    assert len(p.implements) == 15
    assert sum(len(v["contributors"]) for v in p.implements.values()) == 30
    assert p.c.sum() == 13 and p.r.sum() == 94
    assert p.adjacency().sum() == 22
    assert np.diag(p.adjacency()).sum() == 0
    assert sum(r["source_unit_id"] == r["target_unit_id"] for r in p.op_calls) == 1
    assert {"FUNCTION", "METHOD", "CLOSURE", "INITIALIZER", "INIT_FUNCTION", "INTERFACE_METHOD"} <= {
        p.declarations[k]["data"]["kind"] for k in p.operation_units
    }
    paths = {r["data"]["path"]: k for k, r in p.files.items()}
    zero = paths["tiny/zero.go"]
    assert zero in p.file_units and p.tokens[zero] == {}
    case = paths["tiny/cases.go"]
    assert raw.source(case).startswith(b"\xef\xbb\xbfpackage tiny\r\n")
    assert b"Caf\xc3\xa9" in raw.source(case)
    assert p.tokens[case] == Counter({"café": 1, "documents": 1, "cases": 3, "local": 3, "f": 2, "int": 1, "len": 1})
    assert sum(r["source_unit_id"] == case for r in p.calls) == 5
    assert len(set(p.file_units)) == 16 and len(p.operation_units) == 36
    assert any(r["edge_basis"] == "INTERFACE_DECLARATION" for r in p.calls)
    assert any(r["call_mode"] == "GO" for r in p.calls)
    for document in p.file_documents():
        assert document["content"].encode() == raw.source(document["unit_id"])
    for document in p.operation_documents():
        assert hashlib.sha256(document["content"].encode()).hexdigest() == document["content_sha256"]
    assert any(d["primary_overlaps"] for d in p.operation_documents())
    coverage = read(root / "hierdec/coverage-summary.json")["data"]
    assert coverage["tfidf_cell_population"] == 16 * len(e.vocab)
    assert coverage["tfidf_cell_population"] != coverage["candidate_unit_count"]
    assert coverage["runtime_call_count"] is None and coverage["native_entity_count"] is None
    assert len(set(read(root / "magnet/entity-order-manifest.json")["data"]["aliases"].values())) == 36
    assert any(p.file_reasons.values())
    assert any("GENERATED" in reasons for reasons in p.file_reasons.values())
    assert any(any(reason.startswith("ROLE_") for reason in reasons) for reasons in p.file_reasons.values())


@pytest.mark.parametrize(
    "fault,match",
    [
        ("dangling", "dangling LOCAL"),
        ("wrong_kind", "wrong call target kind"),
        ("owner_cycle", "owner cycle"),
        ("missing_source", "missing promised source"),
    ],
)
def test_neutral_accounting_rejects_distinct_faults(sample, tmp_path, fault, match):
    _, raw, _, _ = sample
    database = tmp_path / "copy.sqlite"
    raw.db.commit()
    shutil.copyfile(raw.database, database)
    import sqlite3

    clone = object.__new__(RawIndex)
    clone.__dict__ = dict(raw.__dict__, database=database, db=sqlite3.connect(database))
    try:
        if fault == "missing_source":
            clone.db.execute("DELETE FROM sources")
        else:
            row = next(
                r
                for r in clone.rows("occurrence")
                if r["data"]["kind"] == "CALL" and r["data"]["binding"]["target"]["scope"] == "LOCAL"
            )
            if fault == "dangling":
                row["data"]["binding"]["target"]["id"] = "absent"
            if fault == "wrong_kind":
                row["data"]["binding"]["target"]["id"] = next(
                    r["id"] for r in clone.rows("declaration") if r["data"]["kind"] == "FIELD"
                )
            if fault == "owner_cycle":
                row = next(clone.rows("declaration"))
                row["data"]["owner"] = {"scope": "LOCAL", "id": row["id"]}
                clone.db.execute("UPDATE records SET owner=? WHERE id=?", (row["id"], row["id"]))
            clone.db.execute("UPDATE records SET raw=? WHERE id=?", (json.dumps(row), row["id"]))
        with pytest.raises(InputError, match=match):
            clone.audit_universe()
    finally:
        clone.close()


def test_stale_input_and_completion_rejection(tmp_path):
    directory = tmp_path / "native"
    shutil.copytree(FIXTURE, directory)
    raw = RawIndex(directory, tmp_path / "raw.sqlite")
    with (directory / "input.json").open("ab") as stream:
        stream.write(b"\n")
    try:
        with pytest.raises(InputError, match="stale input"):
            raw.assert_bound()
        with pytest.raises(InputError, match="completion binding"):
            RawIndex(directory, tmp_path / "other.sqlite")
    finally:
        raw.close()


def test_unknown_scope_and_physical_method_file(sample, tmp_path):
    _, raw, p, _ = sample
    for key in p.operation_units:
        if p.declarations[key]["data"]["kind"] == "METHOD":
            assert p.declarations[key]["data"]["file"]["id"] in p.admitted
    cross_file = [
        r
        for r in p.declarations.values()
        if r["data"]["kind"] == "METHOD"
        and r["data"]["file"]["id"] != p.declarations[r["data"]["owner"]["id"]]["data"]["file"]["id"]
    ]
    assert cross_file
    mappings = {r["native_id"]: r for r in entity_rows(p, "hierdec", True)}
    assert all(mappings[r["id"]]["unit_id"] == r["data"]["file"]["id"] for r in cross_file)
    fid = p.file_units[0]
    row = copy.deepcopy(p.files[fid])
    row["data"]["origin"] = "UNKNOWN"
    original = raw.db.execute("SELECT raw FROM records WHERE id=?", (fid,)).fetchone()[0]
    try:
        raw.db.execute("UPDATE records SET raw=? WHERE id=?", (json.dumps(row), fid))
        raw.get.cache_clear()
        assert "UNKNOWN_SELECTED_SCOPE" in Projection(raw).failures("hierdec")
        assert "UNKNOWN_SELECTED_SCOPE" in Expected(raw).gates("hierdec")
    finally:
        raw.db.execute("UPDATE records SET raw=? WHERE id=?", (original, fid))
        raw.get.cache_clear()


@pytest.mark.parametrize(
    "fault,method,match",
    [
        ("numeric", "hierdec", "semantic numeric"),
        ("axis", "hierdec", "modality axes"),
        ("document", "monoembed", "source document"),
        ("contributor", "rldec", "contribution/cell"),
        ("denominator", "hierdec", "adapter-loss"),
        ("false_terminal", "data-centric", "run-manifest"),
    ],
)
def test_correctly_resealed_semantic_faults(sample, tmp_path, fault, method, match):
    root, _, _, e = sample
    path = tmp_path / method
    shutil.copytree(root / method, path)
    if fault == "numeric":
        a = np.load(path / "structural/file_calls.npy")
        a[0, 0] += 1
        np.save(path / "structural/file_calls.npy", a, allow_pickle=False)
    elif fault == "axis":
        f = path / "semantic/file_names.json"
        a = read(f)
        a.reverse()
        write_json(f, a)
    elif fault in {"document", "contributor"}:
        f = path / ("unit-documents.jsonl" if fault == "document" else "relation-contributions.jsonl")
        lines = f.read_text(encoding="utf-8").splitlines()
        a = json.loads(lines[0])
        a["content" if fault == "document" else "source_unit_id"] = "INCORRECT"
        lines[0] = json.dumps(a)
        f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        f = path / ("adapter-loss-ledger.json" if fault == "denominator" else "run-manifest.json")
        a = read(f)
        if fault == "denominator":
            a["data"]["entries"][0]["denominator"] = 123456
        else:
            a["data"]["terminal"] = "EMITTED_EXPLICIT_ADAPTED_INPUT"
        write_json(f, a)
    seal(path)
    verify_seal(path)
    with pytest.raises(VerificationError, match=match):
        verify_package(e, path, method, "fixture", IDENTITY)


def test_dcp_terminal_and_deterministic_serialization(sample, tmp_path):
    root, _, p, _ = sample
    inventory = read(root / "data-centric/dcp-evidence-inventory.json")["data"]
    assert inventory["raw_tag_count"] > 0 and inventory["known_tables"] is None
    assert not (root / "data-centric/data.json").exists()
    assert read(root / "data-centric/entity-order-manifest.json")["data"]["emitted_unit_ids"] == []
    repeat = tmp_path / "repeat"
    write_package(p, "monoembed", "fixture", repeat, IDENTITY)
    seal(repeat)
    assert {x.relative_to(repeat).as_posix(): sha(x) for x in repeat.rglob("*") if x.is_file()} == {
        x.relative_to(root / "monoembed").as_posix(): sha(x) for x in (root / "monoembed").rglob("*") if x.is_file()
    }
    with pytest.raises(InputError, match="supplement NOT_IMPLEMENTED"):
        run_native_adapter(
            input_root=FIXTURE,
            output_root=tmp_path / "disabled",
            method="data-centric",
            subject_id="fixture",
            configuration={"database_mode": "supplement"},
            command=(),
            input_mode="go-native-v1",
            verify_semantics=True,
        )


def test_java_dispatch_still_uses_java_context(monkeypatch, tmp_path):
    import m2m_adapters.core.selected as selected
    from m2m_adapters.run import run_adapter

    class SentinelError(RuntimeError):
        pass

    def context(root, mode):
        assert mode == "export-v1"
        raise SentinelError("Java boundary reached")

    monkeypatch.setattr(selected, "open_input_context", context)
    with pytest.raises(SentinelError):
        run_adapter(input_root=tmp_path, output_root=tmp_path / "out", method="hierdec", subject_id="synthetic-java")


def test_internal_bug_is_not_scientific_unsupported(monkeypatch, tmp_path):
    import m2m_adapters.go_adapter.campaign as batch
    from m2m_adapters.go_adapter.contracts import SUBJECTS

    locator = tmp_path / "locator.json"
    validator = tmp_path / "validator.json"
    write_json(locator, {"subjects": [{"subject": s} for s in SUBJECTS]})
    write_json(validator, {})
    monkeypatch.setattr(batch, "environment_record", lambda: {})
    monkeypatch.setattr(batch, "implementation_identity", lambda *args: IDENTITY)

    def broken(*args, **kwargs):
        raise RuntimeError("injected internal defect")

    monkeypatch.setattr(batch, "subject_session", broken)
    with pytest.raises(RuntimeError, match="internal defect"):
        batch.campaign(locator, validator, tmp_path / "run")
    result = read(tmp_path / "run/RESULT.json")
    assert result["unsupported_count"] == 0 and result["verified_count"] == 0
    assert result["operational_failure"]["scientific_terminal"] is None
    assert len(result["cells"]) == 35 and all(c["terminal"] is None for c in result["cells"])
