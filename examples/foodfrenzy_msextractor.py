"""Run the local Java MSExtractor small profile and prepare an ordinary Evaluation request."""
import argparse
from collections import Counter
from pathlib import Path
import sys
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path, help="Semantically verified Adapter r10 run")
    parser.add_argument("--canonical", required=True, type=Path, help="Exact run-1 canonical-bundle.json")
    parser.add_argument("--out", required=True, type=Path, help="New external work directory")
    args = parser.parse_args()
    methods = Path(__file__).resolve().parents[1] / "methods"
    sys.path.insert(0, str(methods / "scripts"))
    from adapter_package import Package, destination, read, require, save, sha

    pkg = Package(args.package, "msextractor")
    require(pkg.subject == "foodfrenzy" and pkg.manifest["parser"]["input_mode"] == "r10-selected-packages-v1",
            "Select the FoodFrenzy Java r10 package")
    source = args.canonical.resolve(strict=True)
    require(sha(source) == pkg.manifest["parser"]["canonical_sha256"], "Canonical source differs from Adapter input")
    data = read(source)
    snapshot, = data["repository_snapshots"]
    population = {e["id"] for e in data["entities"] if e["kind"] == "TYPE" and e["inclusion_state"] == "INCLUDED"}
    rows = [{"ordinal": r["ordinal"], "native_key": r["native_alias"], "canonical_id": r["canonical_id"]}
            for r in pkg.order["entries"]]
    require({r["canonical_id"] for r in rows} == population and len(set(pkg.names)) == len(rows),
            "The complete Java TYPE population and unique native aliases are required")
    require(data["coverage"]["conserved"] and data["coverage"]["conservation_checks"]["entity.declaration"],
            "Incomplete native declaration inventory")
    out = args.out.resolve()
    require(not out.is_relative_to(methods.parent), "Choose an external output directory")
    native_input = source.parent if source.with_name("package-integrity.json").is_file() else source
    destination(out, True, pkg.root, native_input)
    config_path = methods / "msextractor/examples/small.json"
    config = read(config_path)
    launcher = methods / "msextractor/scripts/run_search.py"
    flags = ["--package", str(pkg.root), "--out", str(out / "search"), "--config", str(config_path)]
    for action in ("run", "check"):
        subprocess.run([sys.executable, "-I", "-B", str(launcher), action, *flags], check=True)
    assignment, = out.glob("search/native/foodfrenzy/*/decomposition.json")
    result = read(assignment)
    require(Counter(c for g in result["partitions"] for c in g["classes"]) == Counter(pkg.names),
            "Saved partition does not cover the bound native axis")
    save(out / "axis.json", {"schema_version": "mono2micro_native_axis_v1", "source_snapshot_id": snapshot["id"],
                              "rows": rows})
    save(out / "request.json", {
        "schema_version": "mono2micro_eval_request_v1", "profile_id": "mono2micro_static_candidate_v1.3",
        "projects": [{"subject_id": pkg.subject, "source_snapshot_id": snapshot["id"], "inventory_complete": True,
                      "evidence_format": "java-canonical-2.1", "evidence": {"path": str(source), "sha256": sha(source)}}],
        "runs": [{"run_id": pkg.manifest["run_id"] + "-seed0-small", "subject_id": pkg.subject,
                  "method_id": "msextractor", "native_format_id": "msextractor-v1", "seed": config["seed"],
                  "condition": pkg.manifest["treatment_id"], "artifacts": {"assignment": {
                      "path": assignment.relative_to(out).as_posix(), "sha256": sha(assignment)}},
                  "binding": {"kind": "preserved-axis-v1", "artifact": {"path": "axis.json", "sha256": sha(out / "axis.json")}}}]
    })
    print(f"{len(rows)} types, {len(result['partitions'])} partitions, {config['ngen']} generations. {out / 'request.json'}")


if __name__ == "__main__":
    main()

