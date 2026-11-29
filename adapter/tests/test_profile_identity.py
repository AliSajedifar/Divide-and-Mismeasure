from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest

import m2m_adapters.core.profile as profile
import m2m_adapters.registry as registry
from m2m_adapters.core.historical import load_historical_anchors


def test_profile_and_registry_results_are_fresh_mutation_safe_values() -> None:
    original = copy.deepcopy(profile.load_scientific_profile())
    altered = profile.load_scientific_profile()
    altered["active_methods"].clear()
    assert profile.load_scientific_profile() == original
    first = registry.method_registry()
    first.clear()
    assert tuple(registry.method_registry()) == profile.ACTIVE_METHOD_ORDER


def test_implementation_identity_binds_source_lock_and_all_contract_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "package"
    package.mkdir()
    (package / "main.py").write_bytes(b"VALUE = 1\n")
    monkeypatch.setattr(profile, "_PACKAGE_ROOT", package)
    baseline = profile.build_scientific_implementation_manifest()
    paths = {row["path"] for row in baseline["files"]}
    assert {
        "requirements-runtime.lock",
        "configs/historical-campaign-anchors-v1.json",
        "configs/lineage-policy-v3.json",
        "schemas/adapted-runner-contract-v3.schema.json",
        "schemas/run-manifest.schema.json",
    } <= paths
    (package / "README.md").write_bytes(b"Documentation only\n")
    (package / "notes.rst").write_bytes(b"More documentation\n")
    assert profile.build_scientific_implementation_manifest() == baseline
    (package / "main.py").write_bytes(b"VALUE = 2\n")
    changed = profile.build_scientific_implementation_manifest()
    assert changed["scientific_implementation_sha256"] != baseline["scientific_implementation_sha256"]


def test_implementation_framing_is_independently_reconstructed() -> None:
    manifest = profile.build_scientific_implementation_manifest()
    digest = hashlib.sha256(b"M2M-SCIENTIFIC-IMPLEMENTATION-MANIFEST-V1\n")
    paths = []
    for row in manifest["files"]:
        paths.append(row["path"])
        digest.update(f"{row['path']}\0{row['bytes']}\0{row['sha256']}\n".encode())
    assert paths == sorted(paths, key=str.encode)
    assert len(paths) == len(set(paths))
    assert digest.hexdigest() == manifest["scientific_implementation_sha256"]


def test_historical_anchor_identity_and_complete_seal_inventory() -> None:
    anchors = load_historical_anchors()
    assert len({row["campaign_id"] for row in anchors["campaigns"]}) == 2
    assert [len(row["cells"]) for row in anchors["campaigns"]] == [35, 35]
    for campaign in anchors["campaigns"]:
        for cell in campaign["cells"]:
            assert cell["scientific_checksum"] == cell["scientific_checksum_manifest"]["sha256"]
            assert cell["package_checksum_manifest"]["listed_member_count"] > 0


def test_historical_anchor_config_cannot_be_resealed_as_a_new_historical_truth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import m2m_adapters.core.historical as historical

    anchors = load_historical_anchors()
    anchors["campaigns"][0]["summary"]["sha256"] = "0" * 64
    path = tmp_path / "changed-anchors.json"
    path.write_text(json.dumps(anchors), encoding="utf-8")
    monkeypatch.setattr(historical, "_data_path", lambda *_args: path)
    with pytest.raises(ValueError, match="anchor configuration bytes changed"):
        historical.load_historical_anchors()
