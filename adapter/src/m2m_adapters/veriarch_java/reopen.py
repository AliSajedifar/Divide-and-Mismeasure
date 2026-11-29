"""Final portable bridge check; reuse the same isolated test assignment."""

import argparse
import importlib.util
from pathlib import Path
import sys
import time


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("input-dir", "runtime-root", "fixture-dir", "result"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--forbid-read", action="append", default=[])
    args = ap.parse_args()
    sys.dont_write_bytecode = True
    tick = time.perf_counter()
    cpu = time.process_time()
    spec = importlib.util.spec_from_file_location("parser_b_consumer", args.input_dir / "consumer.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    c.install_data_only_guard()
    runtime = args.runtime_root.absolute()
    forbidden = [Path(p).absolute() for p in args.forbid_read]

    def audit(event, values):
        if event == "open" and isinstance(values[0], (str, bytes)):
            path = Path(values[0]).absolute()
            if any(path.is_relative_to(f) for f in forbidden) and not path.is_relative_to(runtime):
                raise RuntimeError("FORBIDDEN_ORIGINAL_DATA_READ:" + str(path))

    sys.addaudithook(audit)
    p = c.load_prepared(args.input_dir, runtime)
    native = {r["record"]["reference"] for r in p["native_evidence"] if r["kind"] == "NATIVE_EVIDENCE"}
    referenced = set()

    def visit(value):
        if isinstance(value, list):
            for v in value:
                visit(v)
        elif isinstance(value, dict):
            for k, v in value.items():
                if k == "native_evidence_reference":
                    referenced.add(v)
                else:
                    visit(v)

    visit(p["facts"])
    c.require(referenced <= native, "portable native evidence reference closure")
    c.require(p["source_scope"]["source_scope"]["ledger"]["conserved"], "portable scope conservation")
    for row in p["facts"]:
        if row["family"] == "invocation_sites":
            s = row["record"]["span"]
            c.require(s["start_utf8_byte"] < s["end_utf8_byte"], "actual site lacks source span")
    config = c.read(args.fixture_dir / "configuration.TEST_ONLY_NOT_BASELINE.json")
    assignment = c.read(args.fixture_dir / "assignment.TEST_ONLY_NOT_BASELINE.json")
    original = c.read(args.fixture_dir / "snapshot.TEST_ONLY_NOT_BASELINE.json")
    arm = c.bind_partition(args.input_dir, config, assignment, runtime)
    from veriarch.vgr_import import restore, project_state

    info = restore(arm["snapshot"], {})
    state = project_state(arm["snapshot"], {})
    c.require(info["state"].state_id == original["snapshot"]["start"]["parent_state_id"], "test assignment changed")
    zeros = (
        "edits",
        "inherited_movements",
        "inherited_attempts",
        "inherited_history_events",
        "inherited_revisions",
        "new_starts",
        "fresh_scans",
        "commits",
    )
    c.require(all(state[x] == 0 for x in zeros), "nonzero work")
    c.require(
        arm["snapshot"]["input"] == original["snapshot"]["input"] and arm["metric_view"] == original["metric_view"],
        "final code changed native payload",
    )
    # A rehashed container must still reject a stale scientific projection binding.
    projection_path = args.input_dir / "native/projection.json"
    manifest_path = args.input_dir / "manifest.json"
    saved = projection_path.read_bytes()
    manifest_bytes = manifest_path.read_bytes()
    try:
        bad = c.read(projection_path)
        bad["weighted_edges"][0]["weight"] += 1
        c.write(projection_path, bad)
        manifest = c.read(manifest_path)
        manifest["members"]["native/projection.json"] = c.identity(projection_path)
        c.write(manifest_path, manifest)
        try:
            c.load_prepared(args.input_dir, runtime)
        except ValueError as error:
            c.require("scientific projection" in str(error), "unexpected stale-projection failure")
        else:
            raise AssertionError("coherently rehashed stale projection accepted")
    finally:
        projection_path.write_bytes(saved)
        manifest_path.write_bytes(manifest_bytes)
    c.verify_manifest(args.input_dir)
    result = dict(
        status="PASS",
        command=sys.argv,
        scope="final portable bridge; identical TEST_ONLY_NOT_BASELINE assignment reused",
        manifest=c.identity(manifest_path),
        bridge=c.identity(args.input_dir / "consumer.py"),
        source_files=len(p["sources"]),
        components=len(p["components"]),
        native_evidence_records=len(native),
        resolved_native_references=len(referenced),
        stale_projection_rejected_after_container_rehash=True,
        native_input_and_metric_view_identical_to_prior_seam=True,
        zero_counters={k: state[k] for k in zeros},
        modules=c.runtime_origins(runtime),
        interpreter=sys.executable,
        python=sys.version,
        wall_seconds=time.perf_counter() - tick,
        cpu_seconds=time.process_time() - cpu,
        forbidden_data_roots=args.forbid_read,
    )
    c.write(args.result, result)
    print(c.canonical(dict(status="PASS", wall_seconds=result["wall_seconds"])))


if __name__ == "__main__":
    main()
