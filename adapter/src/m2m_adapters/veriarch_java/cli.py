"""Dedicated Java VeriArch entry point; deliberately outside the method CLI."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid

from ..resources import PACKAGE, SOURCE_LAYOUT, SOURCE_ROOT, logical_name
from . import TREATMENT
from .consumer import canonical, digest, identity, read, require, verify_manifest, write
from .intake import Intake
from .evidence import preserve_support
from .projection import transform


def implementation_binding():
    """Bind executed checkout bytes, including reused intake helpers, without a self-hash."""
    head = None
    if SOURCE_LAYOUT and (SOURCE_ROOT / ".git").exists():
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=SOURCE_ROOT, text=True).strip()
    paths = set(Path(__file__).parent.glob("*.py"))
    for name, module in tuple(sys.modules.items()):
        if name == "m2m_adapters" or name.startswith("m2m_adapters."):
            origin = getattr(module, "__file__", None)
            if origin:
                paths.add(Path(origin))
    return dict(
        schema="veriarch-java-adapter-implementation-v1",
        repository_provenance=str(PACKAGE),
        repository_head=head,
        source_identity_policy="actual source bytes; Git HEAD is not a clean-worktree claim",
        members={logical_name(p): identity(p) for p in sorted(paths)},
        interpreter=sys.executable,
        python=sys.version,
    )


def seal(root):
    members = {
        p.relative_to(root).as_posix(): identity(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != "manifest.json"
    }
    write(root / "manifest.json", dict(schema="veriarch-java-b-manifest-v1", members=members))
    verify_manifest(root)


def publish(source, output):
    """No-clobber publication, with exact member verification before/after rename."""
    source = source.resolve(strict=True)
    output = output.resolve()
    verify_manifest(source)
    if output.exists():
        verify_manifest(output)
        require(
            read(source / "manifest.json") == read(output / "manifest.json"),
            "different existing output; request an explicit revision path",
        )
        return dict(status="VERIFIED_IDENTICAL_EXISTING", path=str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = output.parent / ("." + output.name + ".staging-" + uuid.uuid4().hex)
    shutil.copytree(source, stage)
    verify_manifest(stage)
    require(read(stage / "manifest.json") == read(source / "manifest.json"), "publication copy mismatch")
    # os.rename is no-clobber on the target Windows filesystem; check also before rename.
    require(not output.exists(), "destination appeared during publication")
    stage.rename(output)
    verify_manifest(output)
    return dict(status="PUBLISHED", path=str(output), manifest=identity(output / "manifest.json"))


def adapt(args):
    started = time.perf_counter()
    cpu = time.process_time()
    profile = read(args.profile)
    controls = read(args.controls)
    require(profile["schema"] == "veriarch-java-subject-profile-v1", "profile schema")
    require(not args.output_dir.exists(), "adapt output must be a new staging directory")
    args.work_dir.mkdir(parents=True, exist_ok=True)
    reference = read(args.identity_reference) if args.identity_reference else None
    intake = Intake(args.input_dir, profile, controls)
    tick = time.perf_counter()
    ct = time.process_time()
    raw = intake.read()
    timings = {"intake": {"wall_seconds": time.perf_counter() - tick, "cpu_seconds": time.process_time() - ct}}
    args.output_dir.mkdir(parents=True)
    (args.output_dir / "native").mkdir()
    write(args.work_dir / "authenticated-input.json", intake.binding)
    tick = time.perf_counter()
    ct = time.process_time()
    result = transform(raw, profile, reference, args.output_dir)
    preserve_support(args.input_dir, args.output_dir)
    result["coverage"] = read(args.output_dir / "coverage.json")
    timings["projection_and_write"] = {
        "wall_seconds": time.perf_counter() - tick,
        "cpu_seconds": time.process_time() - ct,
    }
    write(args.output_dir / "profile.json", profile)
    write(args.output_dir / "input-provenance.json", intake.binding)
    native_bindings = read(args.consumer_bindings)
    members = {}
    for row in native_bindings["members"]:
        name = row["archive_member"].removeprefix("source/")
        actual = identity(args.runtime_root / name)
        require(actual["sha256"] == row["sha256"], "receiving snapshot does not match handoff")
        members[name] = actual
    write(
        args.output_dir / "runtime-binding.json",
        dict(
            schema="veriarch-java-runtime-binding-v1",
            members=members,
            runtime_root_provenance=str(args.runtime_root),
            interpreter_provenance=str(args.consumer_python),
            dependency="Explicit runtime_root containing these unchanged modules; no A scientific data required",
        ),
    )
    scientific = dict(
        treatment=TREATMENT,
        subject=profile["subject_id"],
        commit=profile["commit"],
        tree=profile["tree"],
        canonical_sha256=profile["canonical_bundle_sha256"],
        extension_sha256=profile["java_extension_sha256"],
        profile_sha256=digest(profile),
        source_index_sha256=identity(args.output_dir / "native/source-index.json")["sha256"],
        facts_sha256=identity(args.output_dir / "facts.jsonl")["sha256"],
        projection_sha256=digest(result["projection"]),
    )
    preparation_id = "parser-b:" + digest(scientific)
    roles = {
        "native_evidence": "native/native-evidence.jsonl",
        "source_scope": "native/source-scope.json",
        "implementation_binding": "implementation-binding.json",
        "context": "native/context.json",
        "weighted_graph": "native/weighted-graph.json",
        "metric_view": "native/metric-view.json",
        "cards": "native/source-cards.json",
        "components": "native/components.json",
        "projection": "native/projection.json",
        "text_input": "native/text-input.json",
        "text": "native/text.json",
        "vectors": "native/vectors.npy",
        "idf": "native/idf.npy",
        "source_index": "native/source-index.json",
        "facts": "facts.jsonl",
        "mapping": "mapping.jsonl",
        "coverage": "coverage.json",
        "consumer": "consumer.py",
        "runtime_binding": "runtime-binding.json",
        "profile": "profile.json",
        "provenance": "input-provenance.json",
    }
    descriptor = dict(
        schema="veriarch-java-b-input-v1",
        treatment=TREATMENT,
        subject_id=profile["subject_id"],
        preparation_id=preparation_id,
        baseline_required=True,
        chosen_k=None,
        roles=roles,
        scientific_binding=scientific,
        technical_placeholder=dict(
            status="TECHNICAL_PLACEHOLDER_ONLY",
            reason="MetricContext requires PilotConfig; no owners exist",
            service_ids=profile["technical_placeholder_service_ids"],
        ),
        future_profile=profile["future_profile"],
        readiness="PREPARED_PENDING_NATIVE_CHECK",
        comparison="Common FQN/type/path universe; exact B originals retained; see per-file A/B byte comparison",
    )
    write(args.output_dir / "veriarch-input.json", descriptor)
    shutil.copyfile(Path(__file__).with_name("consumer.py"), args.output_dir / "consumer.py")
    command = [
        str(args.consumer_python),
        "-B",
        str(args.output_dir / "consumer.py"),
        "materialize",
        "--input-dir",
        str(args.output_dir),
        "--runtime-root",
        str(args.runtime_root),
        "--output",
        str(args.work_dir / "native-materialization.json"),
    ]
    tick = time.perf_counter()
    done = subprocess.run(command, text=True, capture_output=True)
    write(
        args.work_dir / "materialize-command.json",
        dict(command=command, returncode=done.returncode, stdout=done.stdout, stderr=done.stderr),
    )
    require(done.returncode == 0, "native materialization failed: " + done.stderr)
    native = read(args.work_dir / "native-materialization.json")
    timings["native_subprocess"] = {
        "wall_seconds": time.perf_counter() - tick,
        "cpu_seconds": None,
        "cpu_scope": "separate interpreter",
    }
    binding = read(args.output_dir / "runtime-binding.json")
    binding["members"].update(native.pop("runtime_members"))
    write(args.output_dir / "runtime-binding.json", binding)
    (args.output_dir / "README.md").write_text(
        "# Java Parser-B input for VeriArch\n\nUnassigned prepared input. Baseline required; chosen k is null.\n\n"
        "Run the copied bridge using the existing consumer interpreter and an explicit authenticated runtime root:\n\n"
        "```powershell\n& '"
        + str(args.consumer_python)
        + "' -B '"
        + str(args.published_path / "consumer.py")
        + "' load --input-dir '"
        + str(args.published_path)
        + "' --runtime-root '"
        + str(args.runtime_root)
        + "'\n```\n\n"
        "API: configure_runtime(runtime_root, read(input_dir / 'runtime-binding.json')); load_prepared(input_dir, runtime_root).\n"
        "After a separately authorized B source-assisted baseline decision, call bind_partition(input_dir, configuration, complete_assignment, runtime_root).\n"
        "The configuration is the strict native PilotConfig record. Assignments are a list of entity_id/service_id records; duplicates, incomplete membership, split components and invalid occupancy fail.\n"
        "CLI: consumer.py bind --input-dir INPUT --runtime-root RUNTIME --configuration CONFIG.json --assignment ASSIGNMENTS.json --output NEW_COLD_SNAPSHOT.json.\n"
        "All scientific members use relative paths. Absolute provenance paths are never reopened by the consumer. The runtime must be provided separately; no parser or model fallback exists.\n\n"
        "D retains distinct local declared METHOD_CALL sites, including self calls. S uses the declared eight typed families plus exact local constructor support. G is nonself undirected max(1, distinct method sites either direction), with no structural bonus.\n"
        "Cards preserve at most 512 UTF-8 bytes of the B TYPE span. Full original source occurs under source/; facts retain source spans and hashes in place of duplicated full source excerpts.\n"
        "B CRLF and A LF are separately identified when present. B original hashes, bytes and coordinates are unchanged.\n"
        "The six-service config is TECHNICAL_PLACEHOLDER_ONLY, without owners. Future profile metadata does not select a baseline or run R2.\n",
        encoding="utf-8",
        newline="\n",
    )
    intake.check_current()
    implementation = implementation_binding()
    implementation["identity_reference"] = (
        dict(path_provenance=str(args.identity_reference), **identity(args.identity_reference))
        if args.identity_reference
        else None
    )
    write(args.output_dir / "implementation-binding.json", implementation)
    seal(args.output_dir)
    write(
        args.work_dir / "adaptation-receipt.json",
        dict(
            status="MATERIALIZED_NATIVE_CHECK_PENDING",
            input=intake.binding,
            staging=str(args.output_dir),
            published_path=str(args.published_path),
            profile=str(args.profile),
            command=sys.argv,
            adapter_runtime=dict(executable=sys.executable, version=sys.version, module_origin=__file__),
            native=native,
            coverage=result["coverage"],
            timings=timings,
            total_wall_seconds=time.perf_counter() - started,
            total_cpu_seconds=time.process_time() - cpu,
            parser_extractions=0,
            model_calls=0,
            R2_runs=0,
            method_runs=0,
        ),
    )
    print(canonical(dict(status="MATERIALIZED_NATIVE_CHECK_PENDING", coverage=result["coverage"], native=native)))


def main():
    sys.dont_write_bytecode = True
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("adapt")
    for name in (
        "input-dir",
        "output-dir",
        "profile",
        "controls",
        "consumer-bindings",
        "runtime-root",
        "consumer-python",
        "work-dir",
        "published-path",
    ):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--identity-reference", type=Path)
    p = sub.add_parser("publish")
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.command == "adapt":
        adapt(args)
    else:
        print(canonical(publish(args.source, args.output)))


if __name__ == "__main__":
    main()
