"""Portable native-evidence joins and source-scope support; no numeric policy."""

from pathlib import Path

from ..core.custody import load_json_strict
from .consumer import canonical, identity, read, require, write
from .intake import unique


def preserve_support(input_dir, output):
    input_dir, output = Path(input_dir), Path(output)
    manifest = read(input_dir / "package-manifest.json")
    members = unique(manifest["members"], "path")

    def authenticated(name):
        require(
            identity(input_dir / name) == {k: members[name][k] for k in ("bytes", "sha256")},
            "support member authentication",
        )
        return load_json_strict(input_dir / name)

    native = authenticated("evidence-sidecar.json")
    records = unique(native["records"], "reference")
    require(all(link["evidence_reference"] in records for link in native["links"]), "native sidecar reference closure")
    used = set()

    def collect(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if k == "native_evidence_reference":
                    used.add(v)
                else:
                    collect(v)
        elif isinstance(value, list):
            for v in value:
                collect(v)

    import json

    with (output / "facts.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            collect(json.loads(line))
    require(used <= set(records), "canonical native evidence reference missing from sidecar")
    with (output / "native/native-evidence.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(
            canonical(
                dict(
                    kind="NATIVE_EVIDENCE_HEADER",
                    analysis_id=native["analysis_id"],
                    execution_id=native["execution_id"],
                    provider_id=native["provider_id"],
                    descriptor_hash=native["descriptor_hash"],
                    sidecar_identity=identity(input_dir / "evidence-sidecar.json"),
                    absolute_native_handles="provenance only, never opened",
                )
            )
            + "\n"
        )
        for row in native["records"]:
            stream.write(canonical(dict(kind="NATIVE_EVIDENCE", record=row)) + "\n")
        for row in native["links"]:
            stream.write(canonical(dict(kind="NATIVE_LINK", record=row)) + "\n")
    scope = authenticated("java-path-scope-ledger.json")
    loss = authenticated("native-coverage-loss-record.json")
    require(
        scope["canonical_bundle_sha256"]
        == loss["canonical_bundle_sha256"]
        == members["canonical-bundle.json"]["sha256"],
        "source-scope canonical binding",
    )
    require(
        scope["ledger"]["conserved"] and loss["conserved"] and loss["silent_loss_count"] == 0,
        "source/candidate conservation",
    )
    write(output / "native/source-scope.json", dict(source_scope=scope, native_coverage=loss))
    result = dict(
        native_records=len(records),
        native_links=len(native["links"]),
        canonical_used_native_references=len(used),
        missing_native_references=0,
        source_scope=scope["ledger"]["terminal_counts"],
        discovered_java_paths=scope["ledger"]["discovered_java_paths"],
        candidate_conservation=loss,
    )
    coverage = read(output / "coverage.json")
    coverage["portable_support"] = result
    write(output / "coverage.json", coverage)
    return result
