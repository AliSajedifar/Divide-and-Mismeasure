from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from test_independent_semantics import raw_contract

from m2m_adapters.core import custody, selected
from m2m_adapters.core.contracts import PROFILE_ID, ParserPackageError
from m2m_adapters.core.custody import ExportContext
from m2m_adapters.core.publication import verify_run_directory, write_package_checksums, write_scientific_checksums
from m2m_adapters.run import run_adapter


def dump(path: Path, value: Any) -> str:
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mutate=None) -> tuple[Path, Path]:
    """Entirely synthetic bytes; replace trust pins, never the intake validators."""
    original_open = Path.open
    original_iterdir = Path.iterdir

    def guard(path):
        spelling = str(path).replace("\\", "/").casefold()
        if any(part in spelling for part in ("/parser/", "/adapter-runs-local-repair/", "/.integration-artifacts/")):
            pytest.fail(f"forbidden historical/scientific test dependency: {path}")

    def guarded_open(path, *args, **kwargs):
        guard(path)
        return original_open(path, *args, **kwargs)

    def guarded_iterdir(path):
        guard(path)
        return original_iterdir(path)

    monkeypatch.setattr(Path, "open", guarded_open)
    monkeypatch.setattr(Path, "iterdir", guarded_iterdir)
    scratch = tmp_path / "synthetic"
    contract = raw_contract(scratch, mutate=mutate)
    canonical = json.loads(contract.canonical_path.read_text())
    extension = json.loads(contract.extension_path.read_text())
    canonical["analysis"] = {"analysis_id": "analysis:synthetic"}
    canonical["repository_snapshots"] = [{"repository_key": "literal-short-key", "revision": "1" * 40}]
    wrappers = []
    payload = extension["extensions"][0]["payload"]
    for ordinal, source in enumerate(canonical["source_files"]):
        content = {key: (value if ordinal == 0 else []) for key, value in payload.items()}
        content.update(
            schema_version="java-static-semantics-extension-v1",
            profile_id=PROFILE_ID,
            base_analysis_id="analysis:synthetic",
            source_file_id=source["id"],
        )
        wrappers.append(
            {
                "id": f"extension:{ordinal}",
                "namespace": "org.mono2micro.java.staticsemantics",
                "version": "1.0.0",
                "profile_id": PROFILE_ID,
                "required_semantics": True,
                "subjects": [source["id"]],
                "payload": content,
            }
        )
    canonical["extensions"] = wrappers
    root = tmp_path / "packages" / "foodfrenzy" / ("1" * 40) / "execution_foodfrenzy-final-r10-1"
    root.mkdir(parents=True)
    canonical_sha = dump(root / "canonical-bundle.json", canonical)
    extension_sha = dump(
        root / "java-static-semantics-extension.json",
        {
            "extension_version": "java-static-semantics-extension-v1",
            "base_canonical_sha256": canonical_sha,
            "extensions": wrappers,
        },
    )
    # Minimal strict synthetic schema vocabulary, with the same streaming
    # control/identity invariants; production pins are never monkeypatched there.
    base = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "additionalProperties": False,
        "required": list(canonical),
        "properties": {
            key: ({"type": "array", "items": {"type": "object"}} if isinstance(value, list) else {"type": "object"})
            for key, value in canonical.items()
        },
    }
    ext_schema = {"$schema": base["$schema"], "type": "object", "required": list(wrappers[0]["payload"])}
    inputs = tmp_path / "input"
    inputs.mkdir()
    resources = {}
    for role, doc in (("base_schema", base), ("extension_schema", ext_schema)):
        path = inputs / f"{role}.json"
        resources[role] = {"path": str(path), "sha256": dump(path, doc)}
    monkeypatch.setattr(selected, "BASE_SCHEMA_SHA256", resources["base_schema"]["sha256"])
    monkeypatch.setattr(selected, "EXTENSION_SCHEMA_SHA256", resources["extension_schema"]["sha256"])
    authority = {
        "campaign_id": "synthetic-r10",
        "implementation": selected.IMPLEMENTATION,
        "subjects": [{"subject_id": s, "revision": "1" * 40, "tree": "2" * 40} for s in custody.EXPECTED_MONOLITHS],
        "representations": [
            {"role": role, "sha256": resources[key]["sha256"]}
            for role, key in (("BASE_SCHEMA", "base_schema"), ("JAVA_EXTENSION", "extension_schema"))
        ],
    }
    for role, doc in (("authority", authority), ("registry", {"role": "synthetic-registry"})):
        path = inputs / f"{role}.json"
        resources[role] = {"path": str(path), "sha256": dump(path, doc)}
    approval = {
        "authority_file_sha256": resources["authority"]["sha256"],
        "registry_sha256": resources["registry"]["sha256"],
        "implementation_commit": selected.IMPLEMENTATION["commit"],
        "implementation_tree": selected.IMPLEMENTATION["tree"],
        "decision": "APPROVE_FINALIZED_CAMPAIGN_AUTHORITY_FOR_DECLARED_EXECUTION_PLAN",
    }
    path = inputs / "approval.json"
    resources["approval"] = {"path": str(path), "sha256": dump(path, approval)}
    controls = {}
    for role, prefix in (
        ("authority", "semantic_authority"),
        ("approval", "semantic_approval"),
        ("registry", "registry"),
    ):
        controls[prefix + "_path"] = f"synthetic/{role}.json"
        controls[prefix + "_sha256"] = resources[role]["sha256"]
    record = {
        "subject_id": "foodfrenzy",
        "execution_id": "execution:foodfrenzy-final-r10-1",
        "create_once_root": str(root),
        "lifecycle_state_at_publication": "PUBLISHED",
        "final_result": "VALIDATED_FOR_ATOMIC_PUBLICATION",
        "java_extension_schema_sha256": resources["extension_schema"]["sha256"],
    }
    for role, prefix in (
        ("authority", "semantic_authority"),
        ("approval", "semantic_approval"),
        ("registry", "registry"),
    ):
        record[role + "_path"] = controls[prefix + "_path"]
        record[role + "_sha256"] = controls[prefix + "_sha256"]
    dump(root / "execution-record.json", record)
    dump(
        root / "execution-manifest.json",
        {
            "executionId": record["execution_id"],
            "repetition": 1,
            "variantId": "1" * 40,
            "executionControls": {"subjectCommit": "1" * 40},
        },
    )
    dump(root / "java-path-scope-ledger.json", json.loads((scratch / "path-scope.json").read_text()))
    names = {
        "CANONICAL_SCIENTIFIC_PAYLOAD": "canonical-bundle.json",
        "JAVA_STATIC_SEMANTICS_EXTENSION": "java-static-semantics-extension.json",
        "JAVA_PATH_SCOPE_LEDGER": "java-path-scope-ledger.json",
        "IMMUTABLE_EXECUTION_RECORD": "execution-record.json",
        "EVIDENCE_SIDECAR": "evidence-sidecar.json",
        "EXECUTION_TELEMETRY": "execution-telemetry.json",
        "NATIVE_COVERAGE_LOSS_RECORD": "native-coverage-loss-record.json",
        "SEMANTIC_REFERENTIAL_INTEGRITY_REPORT": "referential-integrity.json",
    }
    for name in names.values():
        if not (root / name).exists():
            dump(root / name, {"synthetic": True})
    members = []
    for path in root.iterdir():
        role = next((role for role, name in names.items() if name == path.name), "IMMUTABLE_SUPPORTING_EVIDENCE")
        members.append(
            {
                "path": path.name,
                "role": role,
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    manifest_sha = dump(
        root / "package-manifest.json",
        {
            "manifest_version": "final-scientific-package-v2",
            "digest_policy": custody._PACKAGE_DIGEST_POLICY,
            "members": members,
        },
    )
    integrity = {
        "integrity_version": "final-scientific-package-v2",
        "manifest_digest": manifest_sha,
        "manifest_digest_policy": custody._PACKAGE_MANIFEST_POLICY,
        "package_set_digest_policy": custody._PACKAGE_SET_POLICY,
        "validator_results": {"synthetic": "PASS"},
        **{
            k: "a" * 64
            for k in (
                "package_set_digest",
                "content_seal",
                "custody_seal",
                "source_classpath_runtime_pre_digest",
                "source_classpath_runtime_post_digest",
            )
        },
        **{key + "_sha256": resources[key]["sha256"] for key in ("authority", "approval", "registry")},
    }
    integrity_sha = dump(root / "package-integrity.json", integrity)
    package = {
        "execution_id": record["execution_id"],
        "package_root": str(root),
        "package_manifest_sha256": manifest_sha,
        "package_integrity_sha256": integrity_sha,
        "ledger_terminal_state": "PUBLISHED",
        "canonical_bundle_sha256": canonical_sha,
        "java_extension_sha256": extension_sha,
        "package_member_count": len(members) + 2,
        "package_bytes": sum(p.stat().st_size for p in root.iterdir()),
    }
    subjects = []
    repeated = []
    for subject_id in custody.EXPECTED_MONOLITHS:
        p = dict(package, execution_id=f"execution:{subject_id}-final-r10-1")
        subjects.append(
            {
                "subject_id": subject_id,
                "revision": "1" * 40,
                "tree": "2" * 40,
                "route": "STAGE7_MONOLITH",
                "final_integrity_status": "PASS",
                "silent_loss": 0,
                "selected_predecessor": p,
                "packages": [p],
                "canonical_bundle_sha256": canonical_sha,
                "java_extension_sha256": extension_sha,
            }
        )
        repeated.append(
            {
                "subject_id": subject_id,
                "canonical_repeatability": "BYTE_IDENTICAL",
                "unexpected_differing_members": [],
                "canonical_bundle_sha256": canonical_sha,
                "java_extension_sha256": extension_sha,
            }
        )
    index = {
        "gate": selected.PARSER_GATE,
        "campaign_gate": selected.CAMPAIGN_GATE,
        "status": "PASS",
        "campaign_id": "synthetic-r10",
        "implementation": selected.IMPLEMENTATION,
        "immutable_controls": controls,
        "subjects": subjects,
    }
    monkeypatch.setattr(selected, "INDEX_SHA256", dump(inputs / "index.json", index))
    monkeypatch.setattr(selected, "REPEATABILITY_SHA256", dump(inputs / "repeatability.json", {"subjects": repeated}))
    dump(
        inputs / "selected-packages.json",
        {
            "schema_version": selected.INPUT_MODE,
            "role": "ADAPTER_OWNED_SELECTED_PACKAGE_BINDING",
            "subjects": list(custody.EXPECTED_MONOLITHS),
            "resources": resources,
        },
    )
    return inputs, root


@pytest.mark.parametrize("method", ["rldec", "mo2om", "msextractor", "hierdec", "magnet", "data-centric", "monoembed"])
def test_public_selected_seven_methods(tmp_path, monkeypatch, method):
    inputs, _ = fixture_selection(tmp_path, monkeypatch)
    monkeypatch.setattr(ExportContext, "open", classmethod(lambda *a: pytest.fail("forbidden full-export intake")))
    outcome = run_adapter(
        input_root=inputs,
        output_root=tmp_path / "output",
        method=method,
        subject_id="foodfrenzy",
        input_mode=selected.INPUT_MODE,
    )
    from m2m_adapters.core.semantic_verification import _Oracle

    original = _Oracle.__init__

    def memory_oracle(self, index):
        original(self, index)
        self._selected_storage = False

    # Same synthetic bytes and output, independently replayed with original
    # in-memory storage. The persisted complete observation payload must match.
    with monkeypatch.context() as patch:
        patch.setattr(_Oracle, "__init__", memory_oracle)
        result = verify_run_directory(outcome.run_root, input_root=inputs, input_mode=selected.INPUT_MODE)
    assert result["verification_level"] == "FULL_SEMANTIC_VERIFICATION_PASSED"
    assert result["method_evidence"]["method"] == method
    assert result["method_evidence"]["input_mode"] == selected.INPUT_MODE
    assert outcome.verification_receipt is not None
    payload = json.loads(outcome.verification_receipt.method_evidence_json)
    assert payload == result["method_evidence"]
    assert payload["requirement_observations"]
    if method == "rldec":
        assert payload["combined_projection"]["sum"] > 0
        assert payload["counts"]["structural_contributions"] > 0
        assert "historical_broad" not in payload


@pytest.mark.parametrize("case", ["gate", "identity", "root", "role", "hash", "missing", "changed", "schema"])
def test_selected_custody_fails_closed(tmp_path, monkeypatch, case):
    inputs, root = fixture_selection(tmp_path, monkeypatch)
    if case in {"gate", "identity", "root"}:
        index = json.loads((inputs / "index.json").read_text())
        if case == "gate":
            index["gate"] = "WRONG"
        elif case == "identity":
            index["subjects"][0]["selected_predecessor"]["execution_id"] = "wrong"
        else:
            index["subjects"][0]["packages"][0]["package_root"] = str(tmp_path / "forbidden-history")
        monkeypatch.setattr(selected, "INDEX_SHA256", dump(inputs / "index.json", index))
    elif case == "role":
        manifest = json.loads((root / "package-manifest.json").read_text())
        manifest["members"][0]["role"] = "WRONG"
        dump(root / "package-manifest.json", manifest)
    elif case == "hash":
        with (root / "canonical-bundle.json").open("a") as stream:
            stream.write(" ")
    elif case == "missing":
        (root / "java-static-semantics-extension.json").unlink()
    elif case == "schema":
        (inputs / "base_schema.json").write_text("{}")
    else:
        context = selected.SelectedPackageContext.open(inputs)
        context.load_subject("foodfrenzy")
        (root / "canonical-bundle.json").write_text("{}")
        with pytest.raises(ParserPackageError):
            context.check_current()
        return
    with pytest.raises((ParserPackageError, FileNotFoundError)):
        selected.SelectedPackageContext.open(inputs).load_subject("foodfrenzy")


def test_selected_resealed_writer_corruption_rejected(tmp_path, monkeypatch):
    from m2m_adapters.cli import main

    inputs, _ = fixture_selection(tmp_path, monkeypatch)
    outcome = run_adapter(
        input_root=inputs,
        output_root=tmp_path / "output",
        method="monoembed",
        subject_id="foodfrenzy",
        input_mode=selected.INPUT_MODE,
    )
    path = outcome.run_root / "analysis/foodfrenzy/typeData.json"
    command = [
        "verify-run",
        "--run-root",
        str(outcome.run_root),
        "--input-root",
        str(inputs),
        "--input-mode",
        selected.INPUT_MODE,
    ]
    assert main(command) == 0
    document = json.loads(path.read_text())
    document[0]["content"] = "corrupted independent source content"
    dump(path, document)
    write_scientific_checksums(outcome.run_root)
    write_package_checksums(outcome.run_root)
    with pytest.raises(ValueError):
        verify_run_directory(outcome.run_root, input_root=inputs, input_mode=selected.INPUT_MODE)
    assert main(command) != 0


def test_selected_dangling_endpoint_is_invalid(tmp_path, monkeypatch):
    def dangling(canonical, extension):
        extension["extensions"][0]["payload"]["structural_relations"][0]["resolved_target"] = "type:missing"

    inputs, _ = fixture_selection(tmp_path, monkeypatch, mutate=dangling)
    outcome = run_adapter(
        input_root=inputs,
        output_root=tmp_path / "output",
        method="rldec",
        subject_id="foodfrenzy",
        input_mode=selected.INPUT_MODE,
    )
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    assert (
        verify_run_directory(outcome.run_root, input_root=inputs)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


def test_selected_valid_excluded_endpoint_retains_scope_loss(tmp_path, monkeypatch):
    def excluded(canonical, extension):
        # The canonical endpoint and its TYPE owner remain valid. This
        # executable is excluded only by MAGNET's selected native universe.
        for entity in canonical["executables"]:
            if entity["entity_id"] == "exec:z":
                entity["implicit"] = True

    inputs, _ = fixture_selection(tmp_path, monkeypatch, mutate=excluded)
    outcome = run_adapter(
        input_root=inputs,
        output_root=tmp_path / "output",
        method="magnet",
        subject_id="foodfrenzy",
        input_mode=selected.INPUT_MODE,
    )
    assert outcome.terminal == "EMITTED_EXPLICIT_ADAPTED_INPUT"
    loss = json.loads((outcome.run_root / "adapter-loss-ledger.json").read_text())
    assert (
        next(row for row in loss["entries"] if row["native_requirement_id"] == "MAGNET-ENDPOINT-REJECTION-UNIVERSE")[
            "affected_count"
        ]
        == 1
    )
    assert outcome.verification_receipt is not None


def test_relocated_selected_package_reauthenticates_every_member(tmp_path, monkeypatch):
    import shutil
    inputs, original = fixture_selection(tmp_path, monkeypatch)
    store = tmp_path / "relocated packages"
    target = store / "foodfrenzy" / original.parent.name / original.name
    shutil.move(original, target)
    binding = inputs / "selected-packages.json"
    dump(binding, {**json.loads(binding.read_bytes()), "package_store": str(store)})
    assert selected.SelectedPackageContext.open(inputs).load_subject("foodfrenzy").root == target
    with (target / "canonical-bundle.json").open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ParserPackageError):
        selected.SelectedPackageContext.open(inputs).load_subject("foodfrenzy")
