"""Independent raw-evidence reconstruction and actual guarded receiver probes.

Run as a script with the VeriArch interpreter. No Adapter imports or parser use.
"""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import importlib.util
from pathlib import Path
import shutil
import sys
import time


def run(args):
    started = time.perf_counter()
    cpu = time.process_time()
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("parser_b_consumer", args.input_dir / "consumer.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    c.install_data_only_guard()
    root = args.input_dir.resolve()
    runtime = args.runtime_root.resolve()
    # Prove the real loading seam cannot reopen upstream input/cache or A data.
    forbidden = [Path(p).absolute() for p in args.forbid_read]

    def audit(event, values):
        if event == "open" and isinstance(values[0], (str, bytes)):
            p = Path(values[0]).absolute()
            if any(p.is_relative_to(f) for f in forbidden) and not p.is_relative_to(runtime):
                raise RuntimeError("FORBIDDEN_ORIGINAL_DATA_READ:" + str(p))

    sys.addaudithook(audit)
    p = c.load_prepared(root, runtime)
    rows = []

    def passed(name, **evidence):
        rows.append(dict(check=name, status="PASS", **evidence))

    f = defaultdict(list)
    for row in p["facts"]:
        f[row["family"]].append(row["record"])

    def keyed(records, key):
        result = {}
        for record in records:
            c.require(record[key] not in result, "independent duplicate ID")
            result[record[key]] = record
        return result

    entities = keyed(f["entities"], "id")
    details = keyed(f["java.declarations"], "id")
    types = keyed(f["java_types"], "entity_id")
    source_meta = keyed(f["source_files"], "id")
    definitions = entities | details
    top = {
        i: e["qualified_name"]
        for i, e in entities.items()
        if e["kind"] == "TYPE"
        and types[i]["nesting_kind"] == "TOP_LEVEL"
        and types[i]["declaration_kind"] in {"CLASS", "INTERFACE"}
        and e["inclusion_state"] == "INCLUDED"
    }

    def owner(i):
        chain = []
        while i is not None:
            c.require(i not in chain and i in definitions, "independent broken ownership")
            chain.append(i)
            if i in top:
                return top[i]
            node = definitions[i]
            if i in types and types[i]["nesting_kind"] == "TOP_LEVEL":
                return None
            i = node.get("base_entity_id", node.get("owner_id"))
        return None

    axis = sorted(top.values())
    c.require(axis == list(p["context"].row_ids), "independently derived atom axis")
    c.require(len(top) == len(set(top.values())), "duplicate FQN")
    sources = {i: p["sources"][m["path"]] for i, m in source_meta.items()}
    index = c.read(root / "native/source-index.json")
    source_index = {x["native_id"]: x for x in index["files"]}

    def span_text(span):
        m = source_index[span["file_id"]]
        text = sources[span["file_id"]].decode(m["decode_encoding"])
        data = text.encode("utf-8")
        a, b = span["start_utf8_byte"], span["end_utf8_byte"]
        prefix = data[:a].decode()
        piece = data[a:b].decode()
        if "start_original_byte" in span:
            c.require(
                sources[span["file_id"]][span["start_original_byte"] : span["end_original_byte"]].decode(
                    m["decode_encoding"]
                )
                == piece,
                "independent original/canonical source span",
            )
        return prefix, piece

    refs = 0

    def check_slices(x):
        nonlocal refs
        if isinstance(x, list):
            for v in x:
                check_slices(v)
        elif isinstance(x, dict):
            if "exact_source_slice_reference" in x:
                r = x["exact_source_slice_reference"]
                _, text = span_text(r["span"])
                c.require(hashlib.sha256(text.encode()).hexdigest() == r["sha256"], "independent source slice hash")
                refs += 1
            for v in x.values():
                check_slices(v)

    for fact in p["facts"]:
        check_slices(fact["record"])
    passed(
        "source_preservation_and_all_indexed_source_slices",
        files=len(sources),
        verified_slice_references=refs,
        alignment=dict(Counter(x["comparison"]["status"] for x in index["files"])),
    )
    raw_sites = keyed(f["invocation_sites"], "id")
    relations = keyed([r for r in f["relations"] if "site_id" in r], "site_id")
    invocation = keyed(f["java.invocation_details"], "base_invocation_site_id")
    c.require(set(raw_sites) == set(relations) == set(invocation), "independent mirror population")
    d = {}
    s = set()
    call_counts = Counter()
    directed_counts = Counter()
    site_examples = {}
    for ident, site in raw_sites.items():
        r = relations[ident]
        target = site["declared_target"]
        c.require(r["source_id"] == site["caller_id"] and r["declared_target"] == target, "independent mirror fields")
        if target.get("target"):
            c.require(r["target_reference"] == target["target"], "independent mirror target")
        span_text(site["span"])
        if target["status"] != "RESOLVED_LOCAL":
            continue
        a, b = owner(site["caller_id"]), owner(target["target"]["stable_id"])
        if not a or not b:
            continue
        if site["kind"] == "METHOD_CALL":
            d[ident] = (a, b)
            directed_counts[a, b] += 1
            if a != b:
                call_counts[tuple(sorted((a, b)))] += 1
            if a == b:
                site_examples.setdefault("self", ident)
            declared = target.get("declaring_type_reference", {}).get("stable_id")
            receiver = site.get("receiver_static_type_reference", {}).get("stable_id")
            if declared and receiver and declared != receiver:
                site_examples.setdefault("inherited_declared_target", ident)
        elif site["kind"] == "CONSTRUCTOR_CALL" and a != b:
            s.add(tuple(sorted((a, b))))
    structural_kinds = {
        "EXTENDS",
        "IMPLEMENTS",
        "FIELD_TYPE",
        "PARAMETER_TYPE",
        "RETURN_TYPE",
        "NESTED_TYPE",
        "GENERAL_TYPE_REFERENCE",
        "CONSTRUCTS_TYPE",
    }
    for r in f["java.structural_relations"]:
        if r["kind"] not in structural_kinds or r["resolution_status"] != "RESOLVED_LOCAL" or not r.get("span"):
            continue
        _, text = span_text(r["span"])
        if not text:
            continue
        a, b = owner(r["source_declaration_id"]), owner(r["resolved_target"])
        if a and b and a != b:
            s.add(tuple(sorted((a, b))))
    expected = {pair: max(1, call_counts[pair]) for pair in s | set(call_counts)}
    observed = {(e["a"], e["b"]): e["weight"] for e in p["projection"]["weighted_edges"]}
    c.require(expected == observed, "independent G reconstruction")
    c.require(s == set(map(tuple, p["projection"]["structural_pairs"])), "independent S reconstruction")
    c.require(
        d == {v["site_id"]: (v["source"], v["target"]) for v in p["projection"]["directed_sites"]},
        "independent D reconstruction",
    )
    c.require(
        p["view"].calls
        == tuple(
            (axis.index(d[x["site_id"]][0]), axis.index(d[x["site_id"]][1])) for x in p["projection"]["directed_sites"]
        ),
        "directed native index multiplicity",
    )
    passed(
        "independent_raw_D_S_G",
        raw_sites=len(raw_sites),
        directed_sites=len(d),
        structural_pairs=len(s),
        weighted_edges=len(expected),
        total_weight=sum(expected.values()),
        self_sites=sum(a == b for a, b in d.values()),
        repeated_directed_examples=[
            dict(source=a, target=b, count=n) for (a, b), n in sorted(directed_counts.items()) if n > 1
        ][:3],
        reciprocal_examples=[
            dict(a=a, b=b, forward=n, reverse=directed_counts[b, a])
            for (a, b), n in sorted(directed_counts.items())
            if a < b and (b, a) in directed_counts
        ][:3],
        site_examples=site_examples,
    )
    for entity, card in p["cards"].items():
        _, text = span_text(card["native_span"])
        data = text.encode()
        limit = c.read(root / "profile.json")["card_utf8_byte_limit"]
        end = min(limit, len(data))
        while True:
            try:
                expected_excerpt = data[:end].decode()
                break
            except UnicodeDecodeError:
                end -= 1
        c.require(
            card["excerpt"] == expected_excerpt and card["omitted_utf8_bytes"] == len(data) - end, "card bound/omission"
        )
    import numpy as np
    from veriarch.pilot_text import prepare_text, TfidfSettings
    from veriarch.pilot_metrics import MetricContext
    from veriarch.v3_contract import context_record, context_from_record

    text_input = c.read(root / "native/text-input.json")
    parsed = dict(
        entities=text_input["entities"],
        observations=[],
        files=[dict(f, source_text=p["sources"][f["path"]].decode(f["encoding"])) for f in text_input["files"]],
    )
    numeric = prepare_text(parsed, TfidfSettings())
    c.require(
        not numeric["issues"]
        and np.array_equal(numeric["vectors"], p["vectors"])
        and np.array_equal(numeric["idf"], p["idf"]),
        "actual pure numeric text recomputation",
    )
    rebuilt = MetricContext(p["context"].preparation_id, p["context"].config, axis, p["vectors"], p["context"].edges)
    ctx = context_record(p["context"])
    c.require(
        context_record(rebuilt) == ctx == context_record(context_from_record(ctx)), "MetricContext roundtrip/rebuild"
    )
    passed(
        "native_text_cards_context_roundtrip",
        cards=len(p["cards"]),
        shape=list(p["vectors"].shape),
        dtype=str(p["vectors"].dtype),
        vector_nonzero_rows=int(np.count_nonzero(np.linalg.norm(p["vectors"], axis=1))),
    )
    witnesses = []
    requested = {"EventService", "ShowService", "VenueService", "BaseEntityService"}
    for i, e in entities.items():
        if e.get("name") not in requested or e["kind"] != "TYPE":
            continue
        parents = [
            r
            for r in f["java.structural_relations"]
            if r["kind"] in ("EXTENDS", "IMPLEMENTS") and owner(r["source_declaration_id"]) == top.get(i)
        ]
        witnesses.append(
            dict(
                entity=e["qualified_name"],
                native_id=i,
                span=e["span"],
                parents=parents,
                declarations=[x for x in f["java.declarations"] if x.get("base_entity_id") == i],
            )
        )
    c.require(len(witnesses) == len(requested), "required source/parent witnesses")
    generic = [s for s in raw_sites.values() if "BaseEntityService" in s["declared_target"].get("descriptor", "")]
    passed(
        "discriminating_declarations_and_generic_binding",
        witnesses=witnesses,
        generic_site_examples=generic[:3],
        inherited_example=site_examples.get("inherited_declared_target"),
    )
    # One isolated deterministic complete assignment; never copied into input or results.
    from veriarch.pilot_contracts import PilotConfig
    from veriarch.vgr_import import restore, project_state

    services = ("TEST_ONLY_1", "TEST_ONLY_2", "TEST_ONLY_3")
    config = PilotConfig(tuple(axis), services).to_dict()
    assignment = [dict(entity_id=x, service_id=services[i % len(services)]) for i, x in enumerate(axis)]
    args.scratch.mkdir(parents=True, exist_ok=True)
    c.write(args.scratch / "configuration.TEST_ONLY_NOT_BASELINE.json", config)
    c.write(args.scratch / "assignment.TEST_ONLY_NOT_BASELINE.json", assignment)
    arm = c.bind_partition(root, config, assignment, runtime)
    arm["purpose"] = "TEST_ONLY_NOT_BASELINE"
    c.write(args.scratch / "snapshot.TEST_ONLY_NOT_BASELINE.json", arm)
    info = restore(arm["snapshot"], {})
    state = project_state(arm["snapshot"], {})
    zero_fields = (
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
        all(state[k] == 0 for k in zero_fields) and not state["rounds"] and not state["assessments"],
        "inherited/nonzero work",
    )
    c.require(
        info["contract"].hard_valid(info["state"]) and info["contract"].guard(info["state"]), "native hard validity"
    )
    c.require(
        info["contract"].commit_limit == 15 and info["contract"].scan_limit == 220, "native future profile binding"
    )
    newctx = arm["snapshot"]["input"]["original"]["context"]
    c.require(
        newctx["context_id"] != ctx["context_id"] and newctx["evidence_sha256"] != ctx["evidence_sha256"],
        "stale late-bound context identity",
    )
    c.require(
        info["contract"].graph.context_id != p["graph"].context_id
        and arm["metric_view"]["evaluation_view_id"] != p["view"].identity,
        "stale graph/view binding",
    )
    c.require(
        arm["metric_view"]["calls"] == [list(x) for x in p["view"].calls]
        and arm["snapshot"]["input"]["original"]["source_cards"] == p["cards"],
        "late binding changes D/cards",
    )
    passed(
        "actual_weighted_load_vgr_restore_project_state",
        purpose="TEST_ONLY_NOT_BASELINE",
        configuration_k=3,
        zero_counters={k: state[k] for k in zero_fields},
        native_validity=True,
        context_graph_view_rebound=True,
        isolated_snapshot=str(args.scratch / "snapshot.TEST_ONLY_NOT_BASELINE.json"),
        no_candidate_scan=True,
    )
    negatives = {
        "missing": assignment[:-1],
        "duplicate": assignment + [assignment[0]],
        "extra": assignment + [dict(entity_id="outside", service_id=services[0])],
    }
    for name, bad in negatives.items():
        try:
            c.bind_partition(root, config, bad, runtime)
        except ValueError:
            passed("reject_assignment_" + name)
        else:
            raise AssertionError("accepted invalid " + name)
    bad = deepcopy(config)
    bad["constraints"] = [dict(type="must_separate", entity_a=axis[0], entity_b=axis[3])]
    try:
        c.bind_partition(root, bad, assignment, runtime)
    except ValueError:
        passed("reject_broken_native_constraint")
    else:
        raise AssertionError("accepted broken constraint")
    # Ordinary copied directory, reopened with original caches forbidden by audit.
    relocated = args.scratch / "relocated-input"
    c.require(not relocated.exists(), "relocation destination already exists")
    shutil.copytree(root, relocated)
    q = c.load_prepared(relocated, runtime)
    c.require(
        q["graph"].context_id == p["graph"].context_id
        and q["view"].identity == p["view"].identity
        and q["cards"] == p["cards"],
        "relocation identities changed",
    )
    passed(
        "ordinary_local_relocation",
        path=str(relocated),
        original_data_roots_denied=args.forbid_read,
        platform=sys.platform,
        linux_colab_execution=False,
        runtime_dependency=str(runtime),
    )
    victim = relocated / "native/vectors.npy"
    original = victim.read_bytes()
    victim.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    try:
        c.load_prepared(relocated, runtime)
    except ValueError:
        passed("reject_tampered_payload")
    else:
        raise AssertionError("tampered payload accepted")
    finally:
        victim.write_bytes(original)
    stale = deepcopy(ctx)
    stale["pair_cosines"][0][2] = 0.123
    try:
        context_from_record(stale)
    except ValueError:
        passed("reject_stale_native_evidence_hash")
    else:
        raise AssertionError("stale context accepted")
    c.verify_manifest(root)
    c.verify_manifest(relocated)
    origins = c.runtime_origins(runtime)
    bound = c.read(root / "runtime-binding.json")["members"]
    c.require(all(bound.get(n) == v for n, v in origins.items()), "unbound runtime closure")
    passed(
        "runtime_origins_and_terminal_member_authentication",
        interpreter=sys.executable,
        python=sys.version,
        numpy=np.__version__,
        modules=origins,
        bridge_origin=str(args.input_dir / "consumer.py"),
        bridge_identity=c.identity(args.input_dir / "consumer.py"),
    )
    result = dict(
        status="PASS",
        checks=rows,
        command=sys.argv,
        wall_seconds=time.perf_counter() - started,
        cpu_seconds=time.process_time() - cpu,
        work=dict(
            parser_extractions=0,
            model_calls=0,
            R2_runs=0,
            method_runs=0,
            scientific_baselines=0,
            temporary_partition_fixtures=1,
        ),
        explicitly_unexecuted=[
            "Linux/Colab runtime",
            "model capacity",
            "baseline authoring/k selection",
            "R2",
            "metrics campaign",
            "Core/C0 replay",
        ],
    )
    c.write(args.result, result)
    print(c.canonical(dict(status="PASS", checks=len(rows), wall_seconds=result["wall_seconds"])))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("input-dir", "runtime-root", "scratch", "result"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--forbid-read", action="append", default=[])
    run(ap.parse_args())
