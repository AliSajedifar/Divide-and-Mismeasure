"""Sequential, resumable Java10 input adaptation, outside the method registry."""

import argparse
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from .consumer import canonical, digest, identity, read, require, verify_manifest, write
from .full_selection import FULL_MODE, FULL_TREATMENT, check_selection, discover


def seal(root):
    write(
        root / "manifest.json",
        dict(
            schema="veriarch-java-b-manifest-v1",
            members={
                p.relative_to(root).as_posix(): identity(p)
                for p in sorted(root.rglob("*"))
                if p.is_file() and p != root / "manifest.json"
            },
        ),
    )


def stage_prepare(config, subject, work):
    from .full_checks import fact_retrieval, reconstruct
    from .full_intake import FullIntake
    from .full_projection import transform
    from .runtime_full_evidence import EvidenceStore

    profile = dict(config["profile"], subject_id=subject["subject_id"], commit=subject["commit"], tree=subject["tree"])
    relevant = ["full_intake.py", "full_projection.py", "projection.py", "intake.py", "full_checks.py"]
    binding = dict(
        subject=subject, profile=profile, implementation={n: identity(Path(__file__).with_name(n)) for n in relevant}
    )
    checkpoint = work / "prepare-done.json"
    out = work / "input"
    if checkpoint.exists():
        previous = read(checkpoint)
        require(
            previous["prepare_binding"] == binding,
            "prepared staging implementation/input changed; choose a new work directory",
        )
        for path, expected in read(out / "input-provenance.json")["dependencies"].items():
            require(identity(Path(path)) == expected, "prepared input dependency changed")
        return out, previous
    require(not out.exists(), "incomplete staging exists; preserve it and select a new work directory for retry")
    work.mkdir(parents=True, exist_ok=True)
    t = time.perf_counter()
    cpu = time.process_time()
    print("INTAKE " + subject["subject_id"], flush=True)
    intake = FullIntake(subject)
    raw = intake.read()
    intake_seconds = time.perf_counter() - t
    out.mkdir()
    (out / "native").mkdir()
    print("PROJECT " + subject["subject_id"], flush=True)
    result = transform(raw, profile, out)
    proof = reconstruct(result["raw_families"], result["projection"])
    # Preserve selected-run support, scope and producer receipts without another
    # canonical/source copy or merging repeated native occurrences.
    native = Path(subject["input_dir"])
    support = []
    for path in sorted(native.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(native).as_posix()
        if rel.startswith("run-2/") or path.name in ("canonical-bundle.json", "java-static-semantics-extension.json"):
            continue
        dest = out / "native-support" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        support.append(
            dict(path="native-support/" + rel, identity=identity(dest), role="SELECTED_NATIVE_SUPPORT_OR_RECEIPT")
        )
    write(out / "native/support-index.json", dict(members=support, selected_run=1, repetitions_not_merged=True))
    write(out / "profile.json", profile)
    write(out / "input-provenance.json", intake.binding)
    write(
        out / "veriarch-input.json",
        dict(
            universe_mode=FULL_MODE,
            roles={"model_evidence": "model-evidence/index.json"},
            future_profile=profile["future_profile"],
        ),
    )
    seal(out)
    store = EvidenceStore(out)
    try:
        proof2 = fact_retrieval(result["raw_families"], store)
    finally:
        store.close()
    intake.check_current()
    checkpoint_data = dict(
        status="RAW_PREPARED_AND_INDEPENDENTLY_CHECKED",
        prepare_binding=binding,
        proofs=[proof, proof2],
        coverage=read(out / "coverage.json"),
        support_files=len(support),
        timing=dict(
            intake_wall_seconds=intake_seconds,
            prepare_wall_seconds=time.perf_counter() - t,
            prepare_cpu_seconds=time.process_time() - cpu,
        ),
        raw_decode_count=1,
    )
    write(checkpoint, checkpoint_data)
    print("PREPARED " + subject["subject_id"] + " atoms=" + str(proof["atoms"]), flush=True)
    return out, checkpoint_data


def run_command(command, log):
    started = time.perf_counter()
    done = subprocess.run(command, text=True, capture_output=True)
    record = dict(
        command=command,
        returncode=done.returncode,
        stdout=done.stdout,
        stderr=done.stderr,
        wall_seconds=time.perf_counter() - started,
    )
    if log.exists():
        previous = log.with_name(log.name + ".previous-" + identity(log)["sha256"][:16])
        if not previous.exists():
            shutil.copyfile(log, previous)
    write(log, record)
    require(done.returncode == 0, "command failed; see " + str(log) + ": " + done.stderr[-5000:])
    return record


def finish(config, subject, work, out, prepared, relocate):
    from .cli import implementation_binding, publish

    runtime = Path(config["native_runtime_root"])
    renderer = Path(config["renderer_root"])
    implementation = implementation_binding()
    write(out / "implementation-binding.json", implementation)
    # Native source files name source_root_id; the root supplies build_unit_id.
    # Resolve that exact link, rather than inventing a direct source-file field.
    source_index = read(out / "native/source-index.json")
    roots = {r["id"]: r for r in prepared["coverage"]["sources"]["source_roots"]}
    for row in source_index["files"]:
        native_root = roots[row["source_root_id"]]
        require(
            row["path"] == native_root["path"] or row["path"].startswith(native_root["path"].rstrip("/") + "/"),
            "file outside declared native source root",
        )
        require(row["build_unit_id"] in (None, native_root["build_unit_id"]), "source/root build-unit conflict")
        row["build_unit_id"] = native_root["build_unit_id"]
    for row in source_index["types"]:
        if row.get("source_root_id"):
            row["build_unit_id"] = roots[row["source_root_id"]]["build_unit_id"]
    write(out / "native/source-index.json", source_index)
    shutil.copyfile(Path(__file__).with_name("consumer.py"), out / "consumer.py")
    native_members = {
        p.relative_to(runtime).as_posix(): identity(p) for p in sorted((runtime / "veriarch").glob("*.py"))
    }
    renderer_members = {
        n: identity(renderer / n)
        for n in (
            "tm_compare/__init__.py",
            "tm_compare/common.py",
            "tm_compare/evidence.py",
            "tm_compare/initializer.py",
            "tm_compare/full_evidence.py",
        )
    }
    write(
        out / "runtime-binding.json",
        dict(schema="veriarch-java-runtime-binding-v1", members=native_members, runtime_root_provenance=str(runtime)),
    )
    write(
        out / "renderer-binding.json",
        dict(
            schema="veriarch-java-full-renderer-binding-v1",
            members=renderer_members,
            renderer_root_provenance=str(renderer),
        ),
    )
    profile = read(out / "profile.json")
    projection = read(out / "native/projection.json")
    scientific = dict(
        treatment=FULL_TREATMENT,
        subject=subject["subject_id"],
        commit=subject["commit"],
        tree=subject["tree"],
        canonical_sha256=subject["canonical_bundle_sha256"],
        profile_sha256=digest(profile),
        source_index_sha256=identity(out / "native/source-index.json")["sha256"],
        facts_sha256=identity(out / "facts.jsonl")["sha256"],
        projection_sha256=digest(projection),
        implementation_sha256=identity(out / "implementation-binding.json")["sha256"],
        model_evidence_sha256=identity(out / "model-evidence/index.json")["sha256"],
        renderer_sha256=digest(renderer_members),
    )
    prep = "parser-b:" + digest(scientific)
    roles = {
        k: v
        for k, v in [
            ("context", "native/context.json"),
            ("weighted_graph", "native/weighted-graph.json"),
            ("metric_view", "native/metric-view.json"),
            ("cards", "native/source-cards.json"),
            ("components", "native/components.json"),
            ("projection", "native/projection.json"),
            ("text_input", "native/text-input.json"),
            ("text", "native/text.json"),
            ("vectors", "native/vectors.npy"),
            ("idf", "native/idf.npy"),
            ("source_index", "native/source-index.json"),
            ("facts", "facts.jsonl"),
            ("mapping", "mapping.jsonl"),
            ("coverage", "coverage.json"),
            ("consumer", "consumer.py"),
            ("profile", "profile.json"),
            ("provenance", "input-provenance.json"),
            ("implementation_binding", "implementation-binding.json"),
            ("runtime_binding", "runtime-binding.json"),
            ("renderer_binding", "renderer-binding.json"),
            ("model_evidence", "model-evidence/index.json"),
            ("support", "native/support-index.json"),
        ]
    }
    descriptor = dict(
        schema="veriarch-java-b-input-v1",
        universe_mode=FULL_MODE,
        treatment=FULL_TREATMENT,
        subject_id=subject["subject_id"],
        preparation_id=prep,
        input_id=digest(scientific),
        roles=roles,
        scientific_binding=scientific,
        baseline_required=True,
        chosen_k=None,
        baseline_status="NOT_GENERATED",
        inference_status="NOT_RUN",
        r2_status="NOT_RUN",
        capacity_status="FUTURE_CAPACITY_UNVERIFIED",
        technical_placeholder=dict(
            status="TECHNICAL_PLACEHOLDER_ONLY_NO_OWNERS", service_ids=["TECHNICAL_" + str(i) for i in range(1, 7)]
        ),
        future_profile=profile["future_profile"],
        readiness="ADAPTED_FULL_INPUT_READY_BASELINE_PENDING",
        evidence_semantics="Full canonical TYPE IDs; exact nearest TYPE ownership; complete indexed facts and original source; previews are optional",
    )
    write(out / "veriarch-input.json", descriptor)
    print("NATIVE_MATERIALIZE " + subject["subject_id"], flush=True)
    command = [
        config["consumer_python"],
        "-B",
        str(out / "consumer.py"),
        "materialize",
        "--input-dir",
        str(out),
        "--runtime-root",
        str(runtime),
        "--output",
        str(work / "native.json"),
    ]
    materialize = run_command(command, work / "materialize-command.json")
    (out / "README.md").write_text(
        "Full Parser-B source-TYPE input for "
        + subject["subject_id"]
        + "\n\nUnassigned; baseline required, chosen_k=null.\n"
        "Use consumer.py load with --input-dir and --runtime-root. Full evidence: consumer.py evidence --input-dir INPUT --runtime-root RUNTIME --renderer-root RENDERER --include-context --output NEW.json.\n"
        "Omitting --atom-id retrieves every atom; supplying exact IDs retrieves complete requested atoms. The initializer rejects partial retrieval.\n"
        "API: open_model_evidence(input_dir,renderer_root) returns the actual tm_compare.evidence module and authenticated store; evidence.assemble(input_dir,include_context=True,store=store).\n"
        "Exact callable bodies: store.body(atom_id,member_id). Additional source/producer support: store.support(member_path). Close store after use.\n"
        "A separately supplied native configuration and complete assignment may be passed to bind_partition; this input supplies no owners or chosen k.\n"
        "Native runtime and tm_compare source modules are external dependencies with exact file bindings in runtime-binding.json and renderer-binding.json.\n"
        "Original Parser caches and absolute provenance paths are not reopened by consumers. Capacity/tokenizer/model execution is unverified.\n",
        encoding="utf-8",
    )
    seal(out)
    verify_manifest(out)
    print("ACTUAL_RECEIVER_AND_RENDERER " + subject["subject_id"], flush=True)
    command = [
        config["consumer_python"],
        "-B",
        str(Path(__file__).with_name("full_native_checks.py")),
        "--input-dir",
        str(out),
        "--runtime-root",
        str(runtime),
        "--renderer-root",
        str(renderer),
        "--scratch",
        str(work / "loader-fixture" / descriptor["input_id"][:16]),
        "--result",
        str(work / "native-checks.json"),
        "--forbid-read",
        config["input_root"],
    ]
    if relocate:
        command.append("--relocate")
    receiving = run_command(command, work / "native-check-command.json")
    checks = read(work / "native-checks.json")
    require(checks["status"] == "PASS", "actual receiver checks failed")
    destination = Path(config["output_root"]) / subject["subject_id"] / "parser_b_full" / descriptor["input_id"]
    publication = publish(out, destination)
    # Actual published bytes, independent of semantic checks performed above.
    verify_manifest(destination)
    print("PUBLISHED " + subject["subject_id"] + " " + str(destination), flush=True)
    result = dict(
        subject_id=subject["subject_id"],
        cohort=subject["cohort"],
        status="ADAPTED_FULL_INPUT_READY_BASELINE_PENDING",
        input_selection_status="AUTHENTICATED_FINAL_PUBLISHED",
        adaptation_status="PASS",
        consumer_load_status="PASS",
        model_evidence_status="PASS_ACTUAL_FULL_RENDERER",
        capacity_status="FUTURE_CAPACITY_UNVERIFIED",
        baseline_status="NOT_GENERATED",
        chosen_k=None,
        inference_status="NOT_RUN",
        r2_status="NOT_RUN",
        selected=subject,
        input_id=descriptor["input_id"],
        path=str(destination),
        descriptor=str(destination / "veriarch-input.json"),
        manifest=identity(destination / "manifest.json"),
        coverage=prepared["coverage"],
        roles=roles,
        proofs=prepared["proofs"],
        native=read(work / "native.json"),
        checks=checks,
        timing=dict(
            **prepared["timing"],
            materialize_wall_seconds=materialize["wall_seconds"],
            native_check_wall_seconds=receiving["wall_seconds"],
        ),
        publication=publication,
    )
    write(work / "completed.json", result)
    return result


def worker(config, subject, work, prepare_only=False, relocate=False):
    if (work / "completed.json").exists():
        previous = read(work / "completed.json")
        require(previous["selected"] == subject, "completed selection changed")
        verify_manifest(Path(previous["path"]))
        return previous
    stage_work = work
    relevant = ["full_intake.py", "full_projection.py", "projection.py", "intake.py", "full_checks.py"]
    current = {n: identity(Path(__file__).with_name(n)) for n in relevant}
    if (work / "input").exists():
        previous = read(work / "prepare-done.json") if (work / "prepare-done.json").exists() else None
        if previous is None or previous["prepare_binding"]["implementation"] != current:
            stage_work = work / ("revision-" + digest(current)[:16])
    out, prepared = stage_prepare(config, subject, stage_work)
    result = prepared if prepare_only else finish(config, subject, stage_work, out, prepared, relocate)
    if not prepare_only and stage_work != work:
        write(work / "completed.json", result)
    return result


def main():
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["discover", "batch", "worker", "prepare"])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--subject")
    parser.add_argument("--relocate", action="store_true")
    parser.add_argument("--input-root", type=Path)
    parser.add_argument("--consumer-python", type=Path, help="Interpreter for the selected VeriArch receiver")
    parser.add_argument("--renderer-root", type=Path)
    parser.add_argument("--output-root", type=Path)
    args = parser.parse_args()
    if args.command == "discover":
        if not all((args.input_root, args.renderer_root, args.output_root, args.consumer_python)):
            parser.error("discover requires --input-root, --renderer-root, --output-root and --consumer-python")
        write(args.config, discover(args.input_root.resolve(), args.renderer_root.resolve(), args.output_root.resolve(), args.consumer_python))
        return
    config = read(args.config)
    check_selection(config)
    require(args.work_dir, "work-dir required")
    args.work_dir.mkdir(parents=True, exist_ok=True)
    if args.command in ("prepare", "worker"):
        subject = next(s for s in config["subjects"] if s["subject_id"] == args.subject)
        worker(config, subject, args.work_dir, args.command == "prepare", args.relocate)
        return
    rows = []
    started = time.perf_counter()
    for i, subject in enumerate(config["subjects"]):
        work = args.work_dir / "subjects" / subject["subject_id"]
        work.mkdir(parents=True, exist_ok=True)
        command = [
            sys.executable,
            "-B",
            "-m",
            "m2m_adapters.veriarch_java.full_batch",
            "worker",
            "--config",
            str(args.config),
            "--work-dir",
            str(work),
            "--subject",
            subject["subject_id"],
        ]
        if i == 0:
            command.append("--relocate")
        print("SUBJECT " + subject["subject_id"], flush=True)
        tick = time.perf_counter()
        with (work / "worker.log").open("w", encoding="utf-8") as log:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in process.stdout:
                log.write(line)
                log.flush()
                print(line, end="", flush=True)
            returncode = process.wait()
        write(
            work / "worker-command.json",
            dict(command=command, returncode=returncode, wall_seconds=time.perf_counter() - tick),
        )
        if returncode:
            row = dict(
                subject_id=subject["subject_id"],
                cohort=subject["cohort"],
                status="ADAPTATION_BLOCKED",
                selected=subject,
                path=None,
                descriptor=None,
                chosen_k=None,
                baseline_status="NOT_GENERATED",
                inference_status="NOT_RUN",
                r2_status="NOT_RUN",
                blocker=dict(
                    command_log=str(work / "worker.log"),
                    last_lines=(work / "worker.log").read_text(encoding="utf-8").splitlines()[-25:],
                ),
            )
        else:
            row = read(work / "completed.json")
        rows.append(row)
        pending = [
            dict(subject_id=s["subject_id"], cohort=s["cohort"], status="PENDING_IN_THIS_BATCH", chosen_k=None)
            for s in config["subjects"][i + 1 :]
        ]
        index = dict(
            schema="veriarch-java10-full-input-index-v1",
            profile=FULL_MODE,
            subjects=rows + pending,
            ready=sum(r["status"] == "ADAPTED_FULL_INPUT_READY_BASELINE_PENDING" for r in rows),
            blocked=sum(r["status"] == "ADAPTATION_BLOCKED" for r in rows),
            baseline_status="NOT_GENERATED",
            inference_status="NOT_RUN",
            r2_status="NOT_RUN",
            configuration=dict(path=str(args.config), **identity(args.config)),
            updated_utc=datetime.now(UTC).isoformat(),
        )
        target = Path(config["output_root"]) / "java10-index.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            existing = read(target)
            require(
                existing.get("schema") == "veriarch-java10-full-input-index-v1"
                and existing.get("profile") == FULL_MODE,
                "refuse unrelated existing index",
            )
            require(
                {r["subject_id"] for r in existing["subjects"]} == {s["subject_id"] for s in config["subjects"]},
                "refuse differing existing cohort index",
            )
        temporary = target.with_name("java10-index.json.new")
        write(temporary, index)
        temporary.replace(target)
        write(args.work_dir / "batch-state.json", index)
    write(
        args.work_dir / "batch-receipt.json",
        dict(
            command=sys.argv, wall_seconds=time.perf_counter() - started, ready=index["ready"], blocked=index["blocked"]
        ),
    )
    print(canonical(dict(ready=index["ready"], blocked=index["blocked"])), flush=True)


if __name__ == "__main__":
    main()
