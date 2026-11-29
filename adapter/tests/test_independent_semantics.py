from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_indexes import _contract

from m2m_adapters.core.custody import ExportContext
from m2m_adapters.core.indexes import SubjectIndex
from m2m_adapters.core.publication import verify_run_directory
from m2m_adapters.run import execute_adapter


def test_current_schema_override_requires_exact_declared_schema_bytes(tmp_path, monkeypatch):
    import shutil

    from m2m_adapters.core.governance import schema_directory
    from m2m_adapters.core.publication import verify_run_with_receipt

    contract, outcome = _run_raw(tmp_path, monkeypatch)
    selected = tmp_path / "selected-schemas"
    shutil.copytree(schema_directory(), selected)
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root, schema_dir=selected)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )
    (selected / "run-manifest-v3.schema.json").write_text("{}", encoding="utf8")
    # A checksum reseal cannot authorize a verifier policy outside the profile.
    _reseal(outcome.run_root)
    for verify in (verify_run_directory, verify_run_with_receipt):
        with pytest.raises(ValueError, match="schema override differs"):
            verify(outcome.run_root, input_root=contract.root, schema_dir=selected)


def test_dcp_partial_failure_uses_canonical_entity_order(tmp_path, monkeypatch):
    from test_data_centric_contract import _annotation

    def two_tables(canonical, extension):
        for entity in canonical["entities"]:
            if entity["kind"] == "TYPE":
                entity["semantic_key"] = "z-last" if entity["id"] == "type:a" else "a-first"
        canonical["annotation_facts"].extend(
            [
                _annotation("ann:entity:z", "type:z", "Entity"),
                _annotation("ann:table:z", "type:z", "Table", "zones"),
            ]
        )

    contract, outcome = _run_raw(tmp_path, monkeypatch, "data-centric", mutate=two_tables)
    assert outcome.terminal == "UNSUPPORTED_MANDATORY_EVIDENCE"
    order = json.loads((outcome.run_root / "entity-order-manifest.json").read_text())
    assert [row["canonical_id"] for row in order["entries"]] == ["type:a", "type:z"]
    inventory = json.loads((outcome.run_root / "dcp-evidence-inventory.json").read_text())
    assert [row["canonical_id"] for row in inventory["gates"]] == ["type:z", "type:a"]
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


@pytest.mark.parametrize("case", ["source", "target", "kind", "exact_kind"])
def test_raw_invalid_invocation_witness_is_reproduced(tmp_path, monkeypatch, case):
    def invalid_invocation(canonical, extension):
        relation = canonical["relations"][0]
        site = canonical["invocation_sites"][0]
        if case == "source":
            relation["source_id"] = None
        elif case == "target":
            relation["declared_target"]["target"]["stable_id"] = None
            relation["target_reference"]["stable_id"] = None
        elif case == "kind":
            site["kind"] = "UNKNOWN_KIND"
        elif case == "exact_kind":
            extension["extensions"][0]["payload"]["invocation_details"][0]["exact_kind"] = "UNKNOWN_KIND"

    contract, outcome = _run_raw(tmp_path, monkeypatch, "msextractor", mutate=invalid_invocation)
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    failure = json.loads((outcome.run_root / "structured-failure.json").read_text())
    if case in {"source", "target"}:
        witness = failure["parser_diagnostics"][0]
        assert witness["reason_code"] == "CANONICAL_ENDPOINT_MISSING_ID"
        assert witness["fact_id"] == "relation:local"
        assert witness["source_document"] == "canonical.json"
        assert witness["source_pointer"] == "/relations/0"
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


@pytest.mark.parametrize("first", ["target", "local", "initializer"])
def test_public_rldec_lineage_corroborates_target_when_source_fails_first(tmp_path, monkeypatch, first):
    from m2m_adapters.core.lineage_predicates import prove_native_repairs

    def missing_endpoints(canonical, extension):
        relation = extension["extensions"][0]["payload"]["structural_relations"][0]
        relation["resolved_target"] = "type:missing"
        if first != "target":
            relation["source_declaration_id"] = f"{first}:missing"

    contract, outcome = _run_raw(tmp_path, monkeypatch, "rldec", mutate=missing_endpoints)
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    result = verify_run_directory(outcome.run_root, input_root=contract.root)
    assert result["verification_level"] == "FULL_SEMANTIC_VERIFICATION_PASSED"
    evidence = result["method_evidence"]
    witness = evidence["invalid_witness"][0]
    assert witness["endpoint_id"] == ("type:missing" if first == "target" else f"{first}:missing")
    assert witness["expected_kind"] == ("TYPE" if first == "target" else None)
    target = evidence["structural_target_evidence"]
    assert target["target_id"] == "type:missing" and target["canonical_target_count"] == 0
    assert target["expected_kind"] == "TYPE"
    assert target["source_pointer"] == witness["source_pointer"]
    proofs = prove_native_repairs(
        method="rldec", parent_root=tmp_path / "unused-parent", current_root=outcome.run_root, evidence=evidence
    )
    assert proofs["RLDEC_EXACT_CONSUMED_REFERENCE_FAILURE"]["removed_item_count"] == 1
    assert not list(outcome.run_root.glob("*.parquet"))
    assert outcome.scientific_claim["adapter_entity_coverage_numerator"] is None
    assert outcome.scientific_claim["adapter_entity_coverage_denominator"] is None


@pytest.mark.parametrize(
    "target,context",
    [("type:z", "admitted"), ("field:a", "admitted"), ("type:z", "other_fact"), ("type:z", "excluded")],
)
def test_public_rldec_source_failure_cannot_authorize_lineage_for_present_target(
    tmp_path, monkeypatch, target, context
):
    from m2m_adapters.core.lineage_predicates import prove_native_repairs

    def missing_source_only(canonical, extension):
        relation = extension["extensions"][0]["payload"]["structural_relations"][0]
        relation["source_declaration_id"] = "local:missing"
        relation["resolved_target"] = target
        if context == "other_fact":
            extension["extensions"][0]["payload"]["structural_relations"][1].update(
                resolution_status="RESOLVED_LOCAL", resolved_target="type:other-missing", terminal="EMITTED"
            )
        elif context == "excluded":
            for entity in canonical["entities"]:
                if entity["id"] in {"type:z", "exec:z"}:
                    entity["inclusion_state"] = "EXCLUDED"

    contract, outcome = _run_raw(tmp_path, monkeypatch, "rldec", mutate=missing_source_only)
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    result = verify_run_directory(outcome.run_root, input_root=contract.root)
    assert result["verification_level"] == "FULL_SEMANTIC_VERIFICATION_PASSED"
    assert result["method_evidence"]["invalid_witness"][0]["endpoint_id"] == "local:missing"
    assert result["method_evidence"]["invalid_witness"][0]["fact_id"] == "struct:local"
    assert "structural_target_evidence" not in result["method_evidence"]
    with pytest.raises(ValueError, match="same-fact dangling TYPE-target"):
        prove_native_repairs(
            method="rldec",
            parent_root=tmp_path / "unused-parent",
            current_root=outcome.run_root,
            evidence=result["method_evidence"],
        )


def test_unknown_raw_resolution_vocabulary_discards_unpublishable_staging(tmp_path, monkeypatch):
    from m2m_adapters.core.contracts import ParserPackageError

    def unknown_status(canonical, extension):
        canonical["invocation_sites"][0]["declared_target"]["status"] = "UNKNOWN_STATE"

    with pytest.raises(ParserPackageError, match="unknown Parser resolution status"):
        _run_raw(tmp_path, monkeypatch, "msextractor", mutate=unknown_status)
    assert not list((tmp_path / "output").rglob("run-manifest.json"))


@pytest.mark.parametrize(
    "carrier,exact",
    [
        ("METHOD_CALL", "METHOD_INVOCATION"),
        ("CONSTRUCTOR_CALL", "CONSTRUCTOR_INVOCATION"),
        ("CONSTRUCTOR_CALL", "EXPLICIT_CONSTRUCTOR_INVOCATION"),
        ("CONSTRUCTOR_CALL", "ENUM_CONSTANT_CONSTRUCTION"),
        ("METHOD_REFERENCE", "METHOD_REFERENCE"),
        ("METHOD_REFERENCE", "CONSTRUCTOR_REFERENCE"),
    ],
)
def test_legitimate_invocation_carrier_pairs_remain_readable(tmp_path, carrier, exact):
    from m2m_adapters.core.semantic_verification import _calls, _Oracle

    def pairing(canonical, extension):
        canonical["invocation_sites"][0]["kind"] = carrier
        extension["extensions"][0]["payload"]["invocation_details"][0]["exact_kind"] = exact

    contract = raw_contract(tmp_path / "parser", mutate=pairing)
    index = SubjectIndex(contract)
    try:
        assert next(row for row in index.invocation_resolution_facts() if row["id"] == "site:local")["kind"] == exact
        calls, _ = _calls(_Oracle(index))
        assert len(calls) == 1 and calls[0].carrier_kind == carrier and calls[0].kind == exact
    finally:
        index.close()


@pytest.mark.parametrize(
    "carrier,exact",
    [
        ("METHOD_CALL", "CONSTRUCTOR_REFERENCE"),
        ("METHOD_REFERENCE", "METHOD_INVOCATION"),
    ],
)
def test_contradictory_legal_invocation_tokens_produce_reproduced_invalid_witness(
    tmp_path, monkeypatch, carrier, exact
):
    def pairing(canonical, extension):
        canonical["invocation_sites"][0]["kind"] = carrier
        extension["extensions"][0]["payload"]["invocation_details"][0]["exact_kind"] = exact

    contract, outcome = _run_raw(tmp_path, monkeypatch, "msextractor", mutate=pairing)
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    failure = json.loads((outcome.run_root / "structured-failure.json").read_text())
    assert "invocation carrier/exact-kind pair" in failure["message"]
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


def test_reference_kind_exclusion_is_separate_from_selected_endpoint_exclusion(tmp_path, monkeypatch):
    def excluded_reference(canonical, extension):
        canonical["invocation_sites"][0]["kind"] = "METHOD_REFERENCE"
        extension["extensions"][0]["payload"]["invocation_details"][0]["exact_kind"] = "METHOD_REFERENCE"
        next(row for row in canonical["executables"] if row["entity_id"] == "exec:a")["implicit"] = True

    contract, outcome = _run_raw(tmp_path, monkeypatch, "magnet", mutate=excluded_reference)
    losses = json.loads((outcome.run_root / "adapter-loss-ledger.json").read_text())["entries"]
    by_requirement = {row["native_requirement_id"]: row for row in losses}
    assert by_requirement["MAGNET-CARRIER-KIND-EXCLUSION"]["affected_count"] == 1
    assert by_requirement["MAGNET-ENDPOINT-REJECTION-UNIVERSE"]["affected_count"] == 0
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


@pytest.mark.parametrize(
    "method,requirement",
    [
        ("rldec", "RL-C16-INVOCATION-CARRIER"),
        ("rldec", "RL-C16-STRUCTURAL-CARRIER"),
        ("msextractor", "MSE-C13"),
        ("hierdec", "HD-06"),
        ("magnet", "MAGNET-ENDPOINT-REJECTION-WEAK"),
    ],
)
def test_carrier_severity_follows_atomic_policy_at_every_exclusion_ratio(method, requirement):
    from m2m_adapters.adapters.matrix_common import carrier_resolution_loss
    from m2m_adapters.core.requirements import requirement_for_loss
    from m2m_adapters.registry import get_method

    authority = requirement_for_loss(method, requirement, "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED")
    for affected, denominator in ((1, 100), (1, 10), (1, 2), (1, 1), (0, 100), (0, 0)):
        facts = [
            {"id": f"fact:{ordinal}", "resolution_status": "UNRESOLVED" if ordinal < affected else "RESOLVED_LOCAL"}
            for ordinal in range(denominator)
        ]
        row = carrier_resolution_loss(
            get_method(method),
            "foodfrenzy",
            facts,
            requirement=requirement,
            source_family="fixture",
            native_target="fixture",
        )
        assert row["severity"] == (authority["severity_rule"] if affected else "S0_NONE")
        assert row["affected_count"] == affected
        assert row["denominator"] == denominator


def raw_contract(path: Path, *, invalid: bool = False, named_empty: bool = False, mutate=None):
    path.mkdir(parents=True)
    contract = _contract(path)
    canonical = json.loads(contract.canonical_path.read_text())
    extension = json.loads(contract.extension_path.read_text())
    canonical["scope_decisions"] = []
    for row in canonical["java_types"]:
        row["nesting_kind"] = "TOP_LEVEL"
    for row in canonical["executables"]:
        row["executable_kind"] = "METHOD"
    canonical["lexical_facts"] = [
        {
            "id": "lexical:a",
            "semantic_key": "lexical-key:a",
            "target_id": "type:a",
            "raw_text": "Account Balance",
            "span": {"file_id": "file:a", "start_utf8_byte": 0},
        }
    ]
    from test_data_centric_contract import _annotation

    def annotation(identifier, kind, target, name=None):
        return _annotation(identifier, target, kind, name)

    canonical["annotation_facts"] = [
        annotation("ann:entity", "Entity", "type:a"),
        annotation("ann:table", "Table", "type:a", "accounts"),
        annotation("ann:column", "Column", "field:a", "account_id"),
        annotation("ann:id", "Id", "field:a"),
    ]
    if invalid:
        extension["extensions"][0]["payload"]["structural_relations"][0]["resolved_target"] = "type:missing"
    if named_empty:
        next(row for row in canonical["entities"] if row["kind"] == "TYPE")["exact_source_slice"] = ""
    if mutate is not None:
        mutate(canonical, extension)
    for raw_entity in canonical["entities"]:
        raw_entity["span"]["end_utf8_byte"] = raw_entity["span"]["start_utf8_byte"] + len(
            raw_entity["exact_source_slice"].encode()
        )
    contract.canonical_path.write_text(json.dumps(canonical), encoding="utf8")
    contract.extension_path.write_text(json.dumps(extension), encoding="utf8")
    terminals = (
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
    ledger = {
        "artifact_version": "java-path-scope-package-v1",
        "ledger": {
            "contract_version": "java-path-scope-v1",
            "entries": [
                {"path": row["path"], "terminal": "ADMITTED_PRODUCTION", "authority_basis": "fixture production root"}
                for row in canonical["source_files"]
            ],
            "discovered_java_paths": 2,
            "terminal_counts": {key: 2 if key == "ADMITTED_PRODUCTION" else 0 for key in terminals},
            "conserved": True,
        },
    }
    (path / "path-scope.json").write_text(json.dumps(ledger), encoding="utf8")
    contract.manifest.update(
        {
            "subject_id": "foodfrenzy",
            "display_name": "foodfrenzy",
            "system_kind": "MONOLITH",
            "repository_identity": "https://example.invalid/fixture.git",
            "repository_revision": "1" * 40,
            "repository_tree": "2" * 40,
            "available_fact_families": [*canonical, *extension["extensions"][0]["payload"]],
        }
    )
    contract.semantic.update(
        {
            "canonical_sha256": hashlib.sha256(contract.canonical_path.read_bytes()).hexdigest(),
            "extension_sha256": hashlib.sha256(contract.extension_path.read_bytes()).hexdigest(),
            "path_scope_ledger_path": "path-scope.json",
        }
    )
    return contract


@pytest.mark.parametrize("method", ["rldec", "msextractor", "hierdec", "mo2om", "magnet", "data-centric", "monoembed"])
def test_public_independent_verification_from_raw_files(tmp_path, monkeypatch, method):
    contract = raw_contract(tmp_path / "parser")
    monkeypatch.setattr(
        ExportContext, "open", classmethod(lambda cls, root: SimpleNamespace(load_subject=lambda subject: contract))
    )
    index = SubjectIndex(contract)
    try:
        outcome = execute_adapter(index=index, method=method, input_root=contract.root, output_root=tmp_path / "output")
    finally:
        index.close()
    result = verify_run_directory(outcome.run_root, input_root=contract.root)
    assert result["verification_level"] == "FULL_SEMANTIC_VERIFICATION_PASSED"
    assert result["method_evidence"]["method"] == method
    assert outcome.verification_receipt is not None


def _run_raw(tmp_path, monkeypatch, method="monoembed", *, invalid=False, named_empty=False, mutate=None):
    contract = raw_contract(tmp_path / "parser", invalid=invalid, named_empty=named_empty, mutate=mutate)

    def open_fixture(cls, root):
        assert Path(root).resolve() == contract.root.resolve()

        def load_subject(subject):
            assert subject == contract.subject_id
            return contract

        return SimpleNamespace(load_subject=load_subject)

    monkeypatch.setattr(ExportContext, "open", classmethod(open_fixture))
    index = SubjectIndex(contract)
    try:
        outcome = execute_adapter(index=index, method=method, input_root=contract.root, output_root=tmp_path / "output")
    finally:
        index.close()
    return contract, outcome


def _change_execution_record(root):
    from m2m_adapters.core.publication import write_package_checksums
    from m2m_adapters.core.serialization import write_json

    path = root / "execution-record.json"
    record = json.loads(path.read_text())
    record["command"] = ["changed-after-verification"]
    write_json(path, record)
    write_package_checksums(root)


def test_receipt_rejects_reconstruction_and_resealed_changes(tmp_path, monkeypatch):
    from dataclasses import replace

    from m2m_adapters.core.publication import revalidate_verification_receipt

    contract, outcome = _run_raw(tmp_path, monkeypatch)
    receipt = outcome.verification_receipt
    assert (
        revalidate_verification_receipt(receipt, run_root=outcome.run_root, input_root=contract.root)[
            "verification_level"
        ]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )
    with pytest.raises(ValueError, match="not issued"):
        revalidate_verification_receipt(replace(receipt), run_root=outcome.run_root, input_root=contract.root)
    _change_execution_record(outcome.run_root)
    with pytest.raises(ValueError, match="checksums changed"):
        revalidate_verification_receipt(receipt, run_root=outcome.run_root, input_root=contract.root)


def test_final_publication_revalidates_after_receipt_issuance(tmp_path, monkeypatch):
    import m2m_adapters.core.publication as publication

    original = publication.verify_run_with_receipt

    def altered_after_issuance(root, **kwargs):
        result = original(root, **kwargs)
        _change_execution_record(Path(root))
        return result

    monkeypatch.setattr(publication, "verify_run_with_receipt", altered_after_issuance)
    with pytest.raises(ValueError, match="checksums changed"):
        _run_raw(tmp_path, monkeypatch)
    assert not list((tmp_path / "output").rglob("run-manifest.json"))


def test_receipt_cannot_bind_bytes_changed_during_verification(tmp_path, monkeypatch):
    import m2m_adapters.core.semantic_verification as semantics

    contract, outcome = _run_raw(tmp_path, monkeypatch)
    original = semantics.verify_current_method_semantics

    def altered_during_verification(root, *args):
        result = original(root, *args)
        _change_execution_record(Path(root))
        return result

    monkeypatch.setattr(semantics, "verify_current_method_semantics", altered_during_verification)
    with pytest.raises(ValueError, match="changed during verification"):
        verify_run_directory(outcome.run_root, input_root=contract.root)


def test_parser_change_during_raw_reconstruction_is_rejected(tmp_path, monkeypatch):
    import m2m_adapters.core.semantic_verification as semantics

    contract, outcome = _run_raw(tmp_path, monkeypatch)
    original = semantics._verify_atomic_claims

    def changed_parser(*args):
        result = original(*args)
        contract.canonical_path.write_bytes(contract.canonical_path.read_bytes() + b"\n")
        return result

    monkeypatch.setattr(semantics, "_verify_atomic_claims", changed_parser)
    with pytest.raises(ValueError, match="Parser dependency changed during"):
        verify_run_directory(outcome.run_root, input_root=contract.root)


def test_invalid_parser_witness_is_reproduced_and_nulls_are_preserved(tmp_path, monkeypatch):
    contract, outcome = _run_raw(tmp_path, monkeypatch, "rldec", invalid=True)
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    failure = json.loads((outcome.run_root / "structured-failure.json").read_text())
    witness = failure["parser_diagnostics"][0]
    assert witness["endpoint_id"] == "type:missing"
    assert witness["source_id"] and witness["target_id"] == "type:missing"
    assert witness["source_file"] and witness["source_document"]
    assert witness["parser_family"] == "java_extension.structural_relations"
    statuses = json.loads((outcome.run_root / "requirement-status.json").read_text())["entries"]
    for row in statuses:
        if row["disposition"] != "NOT_APPLICABLE":
            assert row["disposition"] == "NOT_EVALUATED_DUE_TO_INVALID_INPUT"
            assert row["numerator"] is None and row["denominator"] is None and row["observed_severity"] is None
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


def test_public_execution_cannot_disable_semantic_verification(tmp_path, monkeypatch):
    contract = raw_contract(tmp_path / "parser")
    index = SubjectIndex(contract)
    try:
        with pytest.raises(ValueError, match="require independent"):
            execute_adapter(
                index=index,
                method="monoembed",
                input_root=contract.root,
                output_root=tmp_path / "output",
                verify_semantics=False,
            )
    finally:
        index.close()
    assert not (tmp_path / "output").exists()


def _reseal(root):
    from m2m_adapters.core.publication import write_package_checksums, write_scientific_checksums

    write_scientific_checksums(root)
    write_package_checksums(root)


def _rewrite_claim(root, filename, change, *, identity_prefix=None):
    from m2m_adapters.core.serialization import canonical_json_bytes, write_json

    path = root / filename
    document = json.loads(path.read_text(encoding="utf8"))
    change(document)
    if identity_prefix:
        key = f"{identity_prefix}_id"
        for row in document["entries"]:
            payload = {name: value for name, value in row.items() if name != key}
            row[key] = f"{identity_prefix}:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
        document["entries"].sort(key=lambda row: row[key].encode("utf8"))
    write_json(path, document)
    _reseal(root)


@pytest.mark.parametrize(
    "field",
    [
        "operation_id",
        "kind",
        "input_families",
        "rule",
        "output",
        "operations",
        "source_materialization",
        "method_native_preprocessing",
    ],
)
def test_public_verifier_rejects_resealed_operation_policy(tmp_path, monkeypatch, field):
    contract, outcome = _run_raw(tmp_path, monkeypatch)

    def alter(document):
        if field == "operations":
            document[field] = []
        elif field == "source_materialization":
            document[field] = "GOVERNED"
        elif field == "method_native_preprocessing":
            document[field] = "NOT_PERFORMED"
        else:
            document["operations"][0][field] = ["invented"] if field == "input_families" else "invented"

    _rewrite_claim(outcome.run_root, "transformation-manifest.json", alter)
    with pytest.raises(ValueError, match=r"operation|materialization|preprocessing"):
        verify_run_directory(outcome.run_root, input_root=contract.root)


@pytest.mark.parametrize("field", ["severity", "parser_fact_ids", "loss_scope", "native_target", "null_reason"])
def test_public_verifier_rejects_resealed_loss_claim(tmp_path, monkeypatch, field):
    contract, outcome = _run_raw(tmp_path, monkeypatch)

    def alter(document):
        row = next(r for r in document["entries"] if r["native_requirement_id"] == "ME-R10")
        row[field] = {
            "severity": "S0_NONE",
            "parser_fact_ids": ["invented:fact"],
            "loss_scope": "NATIVE_CONDITION_FIDELITY_GAP",
            "native_target": "invented-target",
            "null_reason": "invented unknown",
        }[field]

    _rewrite_claim(outcome.run_root, "adapter-loss-ledger.json", alter, identity_prefix="loss")
    with pytest.raises(ValueError, match=r"loss|known"):
        verify_run_directory(outcome.run_root, input_root=contract.root)


def test_public_verifier_rejects_extra_unclaimed_mapping(tmp_path, monkeypatch):
    contract, outcome = _run_raw(tmp_path, monkeypatch)

    def alter(document):
        row = dict(document["entries"][0])
        row["roles"] = ["EXTRA_UNCLAIMED_EVIDENCE"]
        document["entries"].append(row)

    _rewrite_claim(outcome.run_root, "parser-native-mapping-ledger.json", alter, identity_prefix="mapping")
    with pytest.raises(ValueError, match="unaccounted"):
        verify_run_directory(outcome.run_root, input_root=contract.root)


@pytest.mark.parametrize("field", ["native_location", "source_spans", "roles", "evidence_refs"])
def test_public_verifier_rejects_matrix_mapping_metadata_tamper(tmp_path, monkeypatch, field):
    contract, outcome = _run_raw(tmp_path, monkeypatch, "msextractor")

    def alter(document):
        row = next(r for r in document["entries"] if r["roles"] == ["ENTITY_AXIS"])
        row[field] = {
            "native_location": "row:999",
            "source_spans": [],
            "roles": ["EXTRA_AXIS"],
            "evidence_refs": ["invented"],
        }[field]

    _rewrite_claim(outcome.run_root, "parser-native-mapping-ledger.json", alter, identity_prefix="mapping")
    with pytest.raises(ValueError, match="mapping"):
        verify_run_directory(outcome.run_root, input_root=contract.root)


def test_mo2om_oracle_does_not_use_writer_source_iterator(tmp_path, monkeypatch):
    contract, outcome = _run_raw(tmp_path, monkeypatch, "mo2om")

    def prohibited(*args, **kwargs):
        raise AssertionError("independent oracle called writer source iterator")

    monkeypatch.setattr(SubjectIndex, "iter_source_file_contents", prohibited)
    assert (
        verify_run_directory(outcome.run_root, input_root=contract.root)["verification_level"]
        == "FULL_SEMANTIC_VERIFICATION_PASSED"
    )


def test_original_ancestor_reparse_rejected_before_public_load(tmp_path, monkeypatch):
    import m2m_adapters.core.custody as custody
    import m2m_adapters.core.publication as publication

    ancestor = tmp_path / "linked-ancestor"
    root = ancestor / "regular-child"
    root.mkdir(parents=True)
    original = custody._is_reparse_point
    monkeypatch.setattr(custody, "_is_reparse_point", lambda path: path == ancestor or original(path))
    monkeypatch.setattr(
        publication,
        "validate_governance_directory",
        lambda *args, **kwargs: pytest.fail("read through prohibited ancestor"),
    )
    from m2m_adapters.core.contracts import ParserPackageError

    with pytest.raises(ParserPackageError, match="reparse"):
        publication.verify_run_directory(root)
    with pytest.raises(ParserPackageError, match="reparse"):
        publication.AtomicRunDirectory(root, "runs/a")
    with pytest.raises(ParserPackageError, match="reparse"):
        custody.ExportContext.open(root)




def test_monoembed_named_empty_slice_fails_with_exact_reproduced_witness(tmp_path, monkeypatch):
    contract, outcome = _run_raw(tmp_path, monkeypatch, named_empty=True)
    assert outcome.terminal == "INVALID_PARSER_PACKAGE"
    result = verify_run_directory(outcome.run_root, input_root=contract.root)
    witness = result["method_evidence"]["invalid_witness"][0]
    assert witness["reason_code"] == "CANONICAL_TYPE_SLICE_ABSENT"
    assert witness["source_pointer"].endswith("/exact_source_slice")
    assert witness["source_file"] and witness["source_document"] and witness["fact_id"]


@pytest.mark.parametrize(
    "method,role",
    [
        ("magnet", "EXECUTABLE_DOCUMENT"),
        ("magnet", "ADJACENCY_ROW_AXIS"),
        ("mo2om", "NATIVE_SIMPLE_NAME_ENTITY"),
        ("monoembed", "TYPE_DOCUMENT"),
    ],
)
def test_public_verifier_rejects_omitted_contributors(tmp_path, monkeypatch, method, role):
    contract, outcome = _run_raw(tmp_path, monkeypatch, method)

    def alter(document):
        row = next(r for r in document["entries"] if role in r.get("roles", []))
        row["contributors"] = []

    _rewrite_claim(outcome.run_root, "parser-native-mapping-ledger.json", alter, identity_prefix="mapping")
    with pytest.raises(ValueError, match=r"mapping|contributor|map its exact"):
        verify_run_directory(outcome.run_root, input_root=contract.root)
