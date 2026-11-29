"""Exercise the actual native and renderer seams; no Parser/model fallback."""

import argparse
import hashlib
import importlib.util
import shutil
import sys
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path


def run(args):
    started = time.perf_counter()
    cpu = time.process_time()
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("parser_b_consumer", args.input_dir / "consumer.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    c.install_data_only_guard()
    forbidden = [Path(p).absolute() for p in args.forbid_read]
    runtime = args.runtime_root.resolve()
    renderer = args.renderer_root.resolve()

    def audit(event, values):
        if event == "open" and isinstance(values[0], (str, bytes)):
            path = Path(values[0]).absolute()
            if any(path.is_relative_to(p) for p in forbidden):
                raise RuntimeError("FORBIDDEN_ORIGINAL_DATA_READ:" + str(path))

    sys.addaudithook(audit)
    root = args.input_dir.resolve()
    args.scratch.mkdir(parents=True, exist_ok=True)
    checks = []

    def passed(check, **values):
        checks.append(dict(check=check, status="PASS", **values))

    p = c.load_prepared(root, runtime)
    axis = list(p["context"].row_ids)
    passed(
        "ACTUAL_LOAD_PREPARED",
        atoms=len(axis),
        edges=len(p["graph"].edges),
        directed_sites=len(p["view"].calls),
        preparation_id=p["descriptor"]["preparation_id"],
        context_id=p["context"].context_id,
        weighted_context_id=p["graph"].context_id,
        baseline_required=True,
        chosen_k=None,
    )
    import numpy as np
    from veriarch.pilot_text import TfidfSettings, prepare_text

    ti = c.read(root / "native/text-input.json")
    numerical = prepare_text(
        dict(
            entities=ti["entities"],
            observations=[],
            files=[dict(f, source_text=p["sources"][f["path"]].decode(f["encoding"])) for f in ti["files"]],
        ),
        TfidfSettings(),
    )
    c.require(
        numerical["entity_order"] == axis
        and np.array_equal(numerical["vectors"], p["vectors"])
        and np.array_equal(numerical["idf"], p["idf"]),
        "pure native text recomputation",
    )
    c.require(
        numerical["vocabulary"] == p["text"]["vocabulary"] and numerical["settings"] == p["text"]["settings"],
        "pure native text recipe",
    )
    passed(
        "ACTUAL_PURE_NATIVE_TEXT_RECOMPUTATION",
        shape=list(p["vectors"].shape),
        dtype=str(p["vectors"].dtype),
        issues=numerical["issues"],
        vocabulary_sha256=c.digest(numerical["vocabulary"]),
        zero_rows=int(np.count_nonzero(np.linalg.norm(p["vectors"], axis=1) == 0)),
    )
    del numerical
    evidence, store = c.open_model_evidence(root, renderer)
    try:
        rendered = evidence.assemble(root, include_context=True, store=store)
        c.require(
            rendered["requested_atoms"] == axis
            and rendered["retrieval"]["remaining_atoms"] == 0
            and rendered["retrieval"]["omitted_requested_records"] == 0,
            "actual complete renderer axis",
        )
        reached = set()
        families = Counter()
        bodies = 0
        absent = 0
        body_bytes = 0
        for atom in rendered["full_atoms"]:
            c.require(atom["type"]["atom"] == atom["atom_id"] and atom["mass"] == 1, "actual source TYPE identity")
            c.require(
                hashlib.sha256(atom["source"]["text"].encode()).hexdigest() == atom["source"]["sha256"],
                "actual full source hash",
            )
            for fact in atom["facts"]:
                reached.add(fact["locator"]["record_index"])
            for body in atom["callable_bodies"]:
                value = store.body(atom["atom_id"], body["native_id"])
                if body["body_status"] == "AVAILABLE":
                    c.require(
                        value["status"] == "AVAILABLE"
                        and value["sha256"] == body["body_sha256"]
                        and value["utf8_bytes"] == body["body_utf8_bytes"],
                        "actual complete body retrieval",
                    )
                    bodies += 1
                    body_bytes += value["utf8_bytes"]
                else:
                    c.require(value["status"] == "ABSENT_AS_RECORDED", "body absence invented")
                    absent += 1
        for fact in rendered["global_context"]:
            reached.add(fact["locator"]["record_index"])
        c.require(reached == set(range(len(store.index["records"]))), "actual renderer dropped indexed facts")
        for locator in store.index["records"]:
            families[locator["family"]] += 1
        expected = c.read(root / "coverage.json")["raw_families"]
        c.require({k: families[k] for k in expected} == expected, "actual renderer family coverage")
        support = c.read(root / "native/support-index.json")
        support_bytes = 0
        sidecar_refs = set()
        used_refs = set()

        def references(value):
            if isinstance(value, list):
                for v in value:
                    references(v)
            elif isinstance(value, dict):
                for key, v in value.items():
                    if key == "native_evidence_reference":
                        used_refs.add(v)
                    elif isinstance(v, (dict, list)):
                        references(v)

        for n in range(len(store.index["records"])):
            references(store.record(n)["record"])
        for row in support["members"]:
            content = store.support(row["path"])
            support_bytes += content["identity"]["bytes"]
            if row["path"].endswith("evidence-sidecar.json"):
                sidecar = content["content"]
                sidecar_refs.update(r["reference"] for r in sidecar["records"])
                c.require(
                    all(r["evidence_reference"] in sidecar_refs for r in sidecar["links"]),
                    "native support link closure",
                )
        c.require(used_refs <= sidecar_refs, "canonical native support references missing")
        from tm_compare.initializer import evidence_mass_bounds, request

        payload = request("I1", rendered)
        c.require(
            rendered["text"] in payload["prompt"] and str(len(axis)) + " must be assigned" in payload["prompt"],
            "actual initializer evidence data path",
        )
        c.require(evidence_mass_bounds(rendered) == (1, len(axis) // 2), "actual full input bounds")
        partial = evidence.assemble(root, atom_ids=[axis[0]], store=store)
        try:
            request("I1", partial)
        except ValueError as exc:
            c.require("COMPLETE_EVIDENCE" in str(exc), "unexpected partial-evidence error")
        else:
            raise AssertionError("initializer accepted incomplete evidence")
        passed(
            "ACTUAL_TM_COMPARE_FULL_RENDERER_AND_INITIALIZER_DATA",
            renderer_origin=evidence.__file__,
            atoms=len(rendered["full_atoms"]),
            unique_fact_records=len(reached),
            family_counts=dict(families),
            full_bodies=bodies,
            absent_bodies=absent,
            full_body_utf8_bytes=body_bytes,
            rendered_utf8_bytes=rendered["rendered_utf8_bytes"],
            rendered_sha256=hashlib.sha256(rendered["text"].encode()).hexdigest(),
            request_payload_sha256=c.digest(payload),
            request_prompt_utf8_bytes=len(payload["prompt"].encode()),
            provider_request_sent=False,
            capacity_status="FUTURE_CAPACITY_UNVERIFIED",
            complete_source=True,
            complete_requested_facts=True,
            support_files=len(support["members"]),
            support_bytes=support_bytes,
            native_reference_count=len(used_refs),
            missing_native_references=0,
            partial_initializer_rejected=True,
        )
        del rendered, payload, partial
    finally:
        store.close()
    from veriarch.pilot_contracts import PilotConfig
    from veriarch.vgr_import import project_state, restore

    services = ("LOADER_FIXTURE_NOT_P0_1", "LOADER_FIXTURE_NOT_P0_2", "LOADER_FIXTURE_NOT_P0_3")
    config = PilotConfig(tuple(axis), services).to_dict()
    assignment = [dict(entity_id=ident, service_id=services[i % 3]) for i, ident in enumerate(axis)]
    c.write(args.scratch / "configuration.LOADER_FIXTURE_NOT_P0.json", config)
    c.write(args.scratch / "assignment.LOADER_FIXTURE_NOT_P0.json", assignment)
    arm = c.bind_partition(root, config, assignment, runtime)
    arm["purpose"] = "LOADER_FIXTURE_NOT_P0"
    c.write(args.scratch / "snapshot.LOADER_FIXTURE_NOT_P0.json", arm)
    restored = restore(arm["snapshot"], {})
    state = project_state(arm["snapshot"], {})
    zero = (
        "edits",
        "inherited_movements",
        "inherited_attempts",
        "inherited_history_events",
        "inherited_revisions",
        "new_starts",
        "fresh_scans",
        "commits",
    )
    c.require(
        all(state[k] == 0 for k in zero) and not state["rounds"] and not state["assessments"],
        "cold state inherited work",
    )
    c.require(
        restored["contract"].hard_valid(restored["state"]) and restored["contract"].guard(restored["state"]),
        "actual native fixture validity",
    )
    c.require(arm["metric_view"]["calls"] == [list(x) for x in p["view"].calls], "late binding changes D")
    c.require(arm["snapshot"]["input"]["original"]["source_cards"] == p["cards"], "late binding changes cards")
    c.require(
        arm["snapshot"]["input"]["original"]["context"]["context_id"] != p["context"].context_id,
        "late context not rebound",
    )
    passed(
        "ACTUAL_WEIGHTED_LOAD_BIND_RESTORE_PROJECT",
        purpose="LOADER_FIXTURE_NOT_P0",
        fixture_service_count=3,
        native_progress_order_arithmetic=True,
        scientific_scoring=False,
        zero_counters={k: state[k] for k in zero},
        late_context_rebound=True,
        fixture_path=str(args.scratch),
    )
    bad = [*assignment, dict(entity_id="UNKNOWN_NATIVE_OWNER", service_id=services[0])]
    try:
        c.bind_partition(root, config, bad, runtime)
    except (ValueError, KeyError):
        passed("REJECT_UNKNOWN_OWNER")
    else:
        raise AssertionError("unknown owner accepted")
    from veriarch.v3_contract import context_from_record, context_record

    stale = deepcopy(context_record(p["context"]))
    stale["pair_cosines"][0][2] = 0.123456789
    try:
        context_from_record(stale)
    except ValueError:
        passed("REJECT_STALE_NATIVE_BINDING")
    else:
        raise AssertionError("stale binding accepted")
    if args.relocate:
        relocated = args.scratch / "relocated-full-input"
        c.require(not relocated.exists(), "fixture relocation exists")
        shutil.copytree(root, relocated)
        q = c.load_prepared(relocated, runtime)
        re, rs = c.open_model_evidence(relocated, renderer)
        try:
            example = re.assemble(relocated, atom_ids=[axis[-1]], store=rs)
            c.require(
                example["full_atoms"][0]["atom_id"] == axis[-1]
                and q["view"].identity == p["view"].identity
                and q["graph"].context_id == p["graph"].context_id,
                "relocation changes evidence",
            )
        finally:
            rs.close()
        victim = relocated / "native/source-cards.json"
        original = victim.read_bytes()
        victim.write_bytes(original + b" ")
        try:
            c.verify_manifest(relocated)
        except ValueError:
            passed("REJECT_TAMPERED_RELOCATED_MEMBER")
        else:
            raise AssertionError("tampering accepted")
        finally:
            victim.write_bytes(original)
        c.verify_manifest(relocated)
        passed(
            "REAL_WINDOWS_RELOCATION",
            path=str(relocated),
            original_parser_roots_denied=args.forbid_read,
            linux_executed=False,
        )
    # Probe genuine entrypoints before their bodies; never replace the consumer.
    from tm_compare.initializer import run as initializer_run
    from veriarch.pilot_java import parse_project
    from veriarch.v3_engine import evaluate_candidates

    for name, function, arguments in [
        ("actual_parser", parse_project, (None,)),
        ("actual_model_initializer", initializer_run, (None, None, None, None, None)),
        ("actual_candidate_scan", evaluate_candidates, (None, None)),
    ]:
        try:
            function(*arguments)
        except RuntimeError as exc:
            c.require("DATA_ONLY_FORBIDDEN:" in str(exc), "unexpected entrypoint probe error")
            passed("GUARD_" + name, error=str(exc))
        else:
            raise AssertionError("forbidden entrypoint not blocked")
        finally:
            c.install_data_only_guard()
    c.verify_manifest(root)
    origins = c.runtime_origins(runtime)
    bound = c.read(root / "runtime-binding.json")["members"]
    c.require(all(bound.get(k) == v for k, v in origins.items()), "unbound runtime closure")
    renderer_bound = c.read(root / "renderer-binding.json")["members"]
    renderer_origins = {}
    for name, module in tuple(sys.modules.items()):
        if name == "tm_compare" or name.startswith("tm_compare."):
            path = Path(module.__file__).resolve()
            relative = path.relative_to(renderer).as_posix()
            c.require(renderer_bound.get(relative) == c.identity(path), "unbound renderer closure")
            renderer_origins[relative] = c.identity(path)
    passed("EXACT_RUNTIME_ORIGINS_AND_TERMINAL_PAYLOAD_BYTES", runtime=origins, renderer=renderer_origins)
    passed(
        "FUNCTION_ENTRY_GUARD_MECHANISM",
        mechanism="sys.monitoring.PY_START" if hasattr(sys, "monitoring") else "sys.setprofile",
        native_numeric_kernels_modified=False,
    )
    result = dict(
        status="PASS",
        checks=checks,
        command=sys.argv,
        wall_seconds=time.perf_counter() - started,
        cpu_seconds=time.process_time() - cpu,
        environment=dict(executable=sys.executable, python=sys.version, numpy=np.__version__),
        work=dict(
            parser_extractions=0,
            model_calls=0,
            candidate_scans=0,
            r2_runs=0,
            scientific_baselines=0,
            loader_fixtures=1,
            native_loader_arithmetic=True,
        ),
    )
    c.write(args.result, result)
    print(c.canonical(dict(status="PASS", checks=len(checks), wall_seconds=result["wall_seconds"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input-dir", "runtime-root", "renderer-root", "scratch", "result"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--forbid-read", action="append", default=[])
    parser.add_argument("--relocate", action="store_true")
    run(parser.parse_args())
