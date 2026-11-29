"""Portable data-only boundary. This file is copied verbatim beside the input.

Requires the separately authenticated VeriArch runtime and NumPy. Never locates
original Parser caches or A data. Run --help for load and late-bind operations.
"""

import argparse
import hashlib
import importlib
import json
import os
import sys
from pathlib import Path, PurePosixPath


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pairs_unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key: " + key)
        result[key] = value
    return result


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def read(path):
    return json.loads(
        Path(path).read_text(encoding="utf-8"),
        object_pairs_hook=pairs_unique,
        parse_constant=lambda x: (_ for _ in ()).throw(ValueError("nonfinite JSON: " + x)),
    )


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((canonical(value) + "\n").encode("utf-8"))


def identity(path):
    path = Path(path)
    require(
        path.is_file() and not path.is_symlink() and not (getattr(path.lstat(), "st_file_attributes", 0) & 0x400),
        "not a regular file",
    )
    with path.open("rb") as handle:
        h = hashlib.file_digest(handle, "sha256").hexdigest()
    return {"bytes": path.stat().st_size, "sha256": h}


def member(root, name):
    require(type(name) is str and name and "\\" not in name and ":" not in name, "nonportable member path")
    rel = PurePosixPath(name)
    require(not rel.is_absolute() and all(p not in (".", "..", "") for p in name.split("/")), "member traversal")
    root = Path(root).resolve(strict=True)
    path = root.joinpath(*rel.parts)
    require(path.resolve().is_relative_to(root), "member escapes input")
    for p in [path, *path.parents]:
        if p == root.parent:
            break
        if p.exists():
            require(
                not p.is_symlink() and not (getattr(p.lstat(), "st_file_attributes", 0) & 0x400), "linked input member"
            )
    return path


def verify_manifest(root):
    root = Path(root).resolve(strict=True)
    manifest = read(root / "manifest.json")
    require(manifest["schema"] == "veriarch-java-b-manifest-v1", "manifest version")
    names = manifest["members"]
    require(len({n.casefold() for n in names}) == len(names), "case-colliding membership")
    require(
        {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} == set(names) | {"manifest.json"},
        "unexpected/missing input member",
    )
    for name, expected in names.items():
        require(identity(member(root, name)) == expected, "input member changed: " + name)
    descriptor = read(root / "veriarch-input.json")
    require(
        descriptor["baseline_required"] is True and descriptor["chosen_k"] is None, "prepared input carries a baseline"
    )
    for name in descriptor["roles"].values():
        require(name in names, "unbound role: " + name)
    return descriptor


def configure_runtime(runtime_root, bindings):
    runtime_root = Path(runtime_root).resolve(strict=True)
    for name, expected in bindings["members"].items():
        require(identity(member(runtime_root, name)) == expected, "consumer dependency changed: " + name)
    for name, module in tuple(sys.modules.items()):
        if name == "veriarch" or name.startswith("veriarch."):
            origin = getattr(module, "__file__", None)
            require(origin and Path(origin).resolve().is_relative_to(runtime_root), "mixed VeriArch runtime: " + name)
    sys.path.insert(0, str(runtime_root))
    return runtime_root


def runtime_origins(runtime_root):
    root = Path(runtime_root).resolve()
    result = {}
    for name, module in sorted(sys.modules.items()):
        if name == "veriarch" or name.startswith("veriarch."):
            origin = Path(module.__file__).resolve()
            require(origin.is_relative_to(root), "mixed consumer import origin")
            result[origin.relative_to(root).as_posix()] = identity(origin)
    return result


def install_data_only_guard():
    """Fail visibly before parser, process/network launch, model or campaign work."""

    def audit(event, args):
        if event in {
            "subprocess.Popen",
            "os.system",
            "os.exec",
            "os.posix_spawn",
            "socket.connect",
            "socket.bind",
            "socket.getaddrinfo",
        }:
            raise RuntimeError("DATA_ONLY_FORBIDDEN:" + event)

    sys.addaudithook(audit)
    blocked = {
        "prepare_project",
        "parse_project",
        "parse_file",
        "disjoint_formulas",
        "evaluate_candidates",
        "scan_focus",
        "hosted_run",
        "_hosted_run",
    }

    def profile(frame, event, arg):
        if event != "call":
            return
        module = frame.f_globals.get("__name__", "")
        name = frame.f_code.co_name
        # Module and class definition bodies are inert imports, not extraction.
        # CO_NEWLOCALS identifies function bodies; actual parser entrypoints
        # remain blocked before any of their work.
        parser = module.startswith(("javalang.", "veriarch.pilot_java")) and bool(frame.f_code.co_flags & 0x02)
        launch = module.startswith("veriarch.") and (
            name in blocked
            or (
                any(w in module for w in ("ollama", "provider"))
                and name in {"generate", "chat", "complete", "dispatch", "request", "__call__"}
            )
        )
        initializer = module == "tm_compare.initializer" and name in {"run", "__init__"}
        if parser or launch or initializer:
            raise RuntimeError("DATA_ONLY_FORBIDDEN:" + module + "." + name)

    if hasattr(sys, "monitoring"):
        # PY_START runs once on function entry, unlike sys.setprofile's call
        # event on every generator resumption. Keep native arithmetic unchanged.
        global _guard_monitor_id
        if "_guard_monitor_id" not in globals():
            available = [i for i in range(5, -1, -1) if sys.monitoring.get_tool(i) is None]
            require(available, "no free function-entry monitoring slot")
            _guard_monitor_id = available[0]
            sys.monitoring.use_tool_id(_guard_monitor_id, "veriarch-data-only-guard")

        def start(code, offset):
            path = code.co_filename.replace("\\", "/")
            name = code.co_name
            parser = ("/javalang/" in path or path.endswith("/veriarch/pilot_java.py")) and bool(code.co_flags & 0x02)
            native = "/veriarch/" in path and (
                name in blocked
                or (
                    any(w in path for w in ("ollama", "provider"))
                    and name in {"generate", "chat", "complete", "dispatch", "request", "__call__"}
                )
            )
            initializer = path.endswith("/tm_compare/initializer.py") and name in {"run", "__init__"}
            if parser or native or initializer:
                raise RuntimeError("DATA_ONLY_FORBIDDEN:" + path + "." + name)

        sys.monitoring.register_callback(_guard_monitor_id, sys.monitoring.events.PY_START, start)
        sys.monitoring.set_events(_guard_monitor_id, sys.monitoring.events.PY_START)
        return
    sys.setprofile(profile)


def _graph(context, projection, binding):
    from veriarch.v3_contract import context_record
    from veriarch.v3_turbomq import canonical_json
    from veriarch.weighted_representation import VERSION, WeightedGraph

    data = dict(
        version=VERSION,
        treatment=binding["treatment"],
        preparation_id=context.preparation_id,
        configuration=context.config.to_dict(),
        old_context_id=context.context_id,
        old_evidence_sha256=context_record(context)["evidence_sha256"],
        origin="PARSER_B_DECLARED_STATIC",
        evidence_binding=binding,
        edges=projection["weighted_edges"],
        structural_pairs=projection["structural_pairs"],
        self_site_ids_excluded_from_graph=[
            s["site_id"] for s in projection["directed_sites"] if s["source"] == s["target"]
        ],
        weight_rule="max(1,distinct_admitted_METHOD_CALL_site_IDs_in_either_direction)",
        total_edge_weight=sum(e["weight"] for e in projection["weighted_edges"]),
        runtime_frequency=False,
        selected_by_outcomes=False,
    )
    return WeightedGraph(
        context.config,
        context.preparation_id,
        tuple((e["a"], e["b"], e["weight"]) for e in data["edges"]),
        canonical_json(data),
    )


def _view(context, projection, binding, coverage):
    from veriarch.postrun_evaluation import EvaluationView
    from veriarch.v3_turbomq import canonical_json

    b = dict(
        binding,
        preparation_id=context.preparation_id,
        entity_ids=list(context.config.entity_ids),
        service_ids=list(context.config.service_ids),
        origin="PARSER_B_DECLARED_METHOD_CALL_SITES",
    )
    view = EvaluationView(
        context.preparation_id,
        canonical_json(context.config.to_dict()),
        tuple((s["source_index"], s["target_index"]) for s in projection["directed_sites"]),
        canonical_json(b),
        canonical_json(coverage),
    )
    record = dict(
        preparation_id=context.preparation_id,
        configuration=context.config.to_dict(),
        calls=[list(p) for p in view.calls],
        binding=b,
        coverage=coverage,
        evaluation_view_id=view.identity,
    )
    return view, record


def materialize(root):
    """Writer worker: actual pure constructor, no prepare_project/parser call."""
    import numpy as np
    from veriarch.pilot_contracts import PilotConfig
    from veriarch.pilot_metrics import MetricContext
    from veriarch.pilot_text import TfidfSettings, prepare_text
    from veriarch.v3_contract import context_record

    root = Path(root)
    projection = read(root / "native/projection.json")
    text_input = read(root / "native/text-input.json")
    files = []
    for f in text_input["files"]:
        data = member(root, "source/" + f["path"]).read_bytes()
        require(hashlib.sha256(data).hexdigest() == f["sha256"], "source hash")
        files.append(dict(f, source_text=data.decode(f["encoding"])))
    parsed = dict(files=files, entities=text_input["entities"], observations=[])
    text = prepare_text(parsed, TfidfSettings())
    axis = projection["entity_ids"]
    require(text["entity_order"] == axis, "text row identity")
    np.save(root / "native/vectors.npy", text["vectors"], allow_pickle=False)
    np.save(root / "native/idf.npy", text["idf"], allow_pickle=False)
    metadata = dict(
        settings=text["settings"],
        version=text["version"],
        vocabulary=text["vocabulary"],
        row_ids=axis,
        shape=list(text["vectors"].shape),
        dtype=str(text["vectors"].dtype),
        text_composition="VeriArch prepare_text: full B owner span once plus verified attached documentation outside it once",
        documents=[
            dict(
                entity_id=t["entity_id"],
                sha256=hashlib.sha256(t["text"].encode()).hexdigest(),
                utf8_bytes=len(t["text"].encode()),
            )
            for t in text["text_inputs"]
        ],
        issues=text["issues"],
    )
    write(root / "native/text.json", metadata)
    # Preserve genuine native rows and diagnostics even if the native context
    # cannot admit them. Never fabricate vectors or silently remove an atom.
    require(not text["issues"], "native text issues: " + canonical(text["issues"]))
    descriptor = read(root / "veriarch-input.json")
    cfg = PilotConfig(tuple(axis), tuple(descriptor["technical_placeholder"]["service_ids"]))
    context = MetricContext(
        descriptor["preparation_id"],
        cfg,
        axis,
        text["vectors"],
        [(e["a"], e["b"]) for e in projection["weighted_edges"]],
    )
    write(root / "native/context.json", context_record(context))
    graph = _graph(context, projection, descriptor["scientific_binding"])
    write(root / "native/weighted-graph.json", graph.to_dict())
    _, view = _view(context, projection, descriptor["scientific_binding"], read(root / "coverage.json")["directed"])
    write(root / "native/metric-view.json", view)
    return dict(
        text_shape=metadata["shape"],
        context_id=context.context_id,
        weighted_context_id=graph.context_id,
        evaluation_view_id=view["evaluation_view_id"],
    )


class FactRows:
    """Reiterable lossless carrier; avoid decoding all facts in each native load."""

    def __init__(self, path):
        self.path = Path(path)

    def __iter__(self):
        with self.path.open(encoding="utf-8") as stream:
            for line in stream:
                yield json.loads(line, object_pairs_hook=pairs_unique)


def open_model_evidence(input_dir, renderer_root):
    """Bind the actual opt-in tm_compare renderer, not an Adapter substitute."""
    root = Path(input_dir).resolve(strict=True)
    descriptor = verify_manifest(root)
    require(descriptor.get("universe_mode") == "B_FULL_SOURCE_TYPES_V1", "full evidence profile required")
    renderer_root = Path(renderer_root).resolve(strict=True)
    binding = read(member(root, descriptor["roles"]["renderer_binding"]))
    for name, expected in binding["members"].items():
        require(identity(member(renderer_root, name)) == expected, "renderer dependency changed: " + name)
    for name, module in tuple(sys.modules.items()):
        if name == "tm_compare" or name.startswith("tm_compare."):
            origin = getattr(module, "__file__", None)
            require(origin and Path(origin).resolve().is_relative_to(renderer_root), "mixed evidence runtime")
    sys.path.insert(0, str(renderer_root))
    from tm_compare import evidence
    from tm_compare.full_evidence import EvidenceStore

    store = EvidenceStore(root)
    require(store.index["axis"] == read(root / "native/projection.json")["entity_ids"], "renderer axis mismatch")
    return evidence, store


def load_prepared(input_dir, runtime_root=None):
    import numpy as np

    root = Path(input_dir).resolve(strict=True)
    descriptor = verify_manifest(root)
    scientific = descriptor["scientific_binding"]
    require(descriptor["preparation_id"] == "parser-b:" + digest(scientific), "preparation identity mismatch")
    require(
        identity(root / "facts.jsonl")["sha256"] == scientific["facts_sha256"]
        and identity(root / "native/source-index.json")["sha256"] == scientific["source_index_sha256"],
        "stale scientific source/fact binding",
    )
    require(digest(read(root / "profile.json")) == scientific["profile_sha256"], "profile identity mismatch")
    runtime_root = runtime_root or os.environ.get("VERIARCH_RUNTIME_ROOT")
    require(runtime_root, "explicit runtime_root or VERIARCH_RUNTIME_ROOT required")
    bindings = read(root / "runtime-binding.json")
    runtime_root = configure_runtime(runtime_root, bindings)
    from veriarch.postrun_evaluation import EvaluationView
    from veriarch.v3_contract import context_from_record, context_record
    from veriarch.v3_turbomq import canonical_json
    from veriarch.weighted_representation import WeightedGraph

    context = context_from_record(read(root / "native/context.json"))
    g = read(root / "native/weighted-graph.json")
    graph = WeightedGraph(
        context.config,
        context.preparation_id,
        tuple((e["a"], e["b"], e["weight"]) for e in g["edges"]),
        canonical_json(g),
    )
    v = read(root / "native/metric-view.json")
    view = EvaluationView(
        v["preparation_id"],
        canonical_json(v["configuration"]),
        tuple(map(tuple, v["calls"])),
        canonical_json(v["binding"]),
        canonical_json(v["coverage"]),
    )
    projection = read(root / "native/projection.json")
    require(
        digest(projection) == scientific["projection_sha256"] and g["evidence_binding"] == scientific,
        "stale scientific projection/graph binding",
    )
    require(
        all(v["binding"].get(k) == value for k, value in scientific.items()), "stale directed view evidence binding"
    )
    require(list(context.row_ids) == projection["entity_ids"] == v["binding"]["entity_ids"], "axis mismatch")
    require(context.preparation_id == descriptor["preparation_id"] == v["preparation_id"], "preparation mismatch")
    require(
        g["old_context_id"] == context.context_id
        and g["old_evidence_sha256"] == context_record(context)["evidence_sha256"],
        "graph/context binding",
    )
    require(g["configuration"] == v["configuration"] == context.config.to_dict(), "configuration mismatch")
    require(
        g["edges"] == projection["weighted_edges"]
        and v["calls"] == [[s["source_index"], s["target_index"]] for s in projection["directed_sites"]],
        "G/D mismatch",
    )
    require(view.identity == v["evaluation_view_id"], "metric view identity")
    vectors = np.load(root / "native/vectors.npy", allow_pickle=False)
    idf = np.load(root / "native/idf.npy", allow_pickle=False)
    text = read(root / "native/text.json")
    require(
        vectors.dtype == np.dtype("float64")
        and list(vectors.shape) == text["shape"]
        and len(idf) == len(text["vocabulary"]) == vectors.shape[1],
        "numeric shape/dtype",
    )
    cards = read(root / "native/source-cards.json")
    require(set(cards) == set(context.row_ids), "card population")
    facts = FactRows(root / "facts.jsonl")
    if descriptor.get("universe_mode") != "B_FULL_SOURCE_TYPES_V1":
        facts = list(facts)
    sources = {}
    for f in read(root / "native/text-input.json")["files"]:
        data = member(root, "source/" + f["path"]).read_bytes()
        require(hashlib.sha256(data).hexdigest() == f["sha256"], "source binding")
        sources[f["path"]] = data
    for name, actual in runtime_origins(runtime_root).items():
        require(bindings["members"].get(name) == actual, "unbound imported runtime member: " + name)
    native_evidence = []
    if "native_evidence" in descriptor["roles"]:
        with member(root, descriptor["roles"]["native_evidence"]).open(encoding="utf-8") as stream:
            native_evidence = [json.loads(line, object_pairs_hook=pairs_unique) for line in stream]
    return dict(
        descriptor=descriptor,
        native_evidence=native_evidence,
        source_scope=read(member(root, descriptor["roles"]["source_scope"]))
        if "source_scope" in descriptor["roles"]
        else None,
        context=context,
        graph=graph,
        view=view,
        projection=projection,
        components=read(root / "native/components.json"),
        facts=facts,
        sources=sources,
        cards=cards,
        vectors=vectors,
        idf=idf,
        text=text,
        runtime_root=runtime_root,
    )


def bind_partition(input_dir, configuration, complete_assignment, runtime_root=None):
    """Bind caller-owned k/assignments; no selection, optimization or history reuse."""
    prepared = load_prepared(input_dir, runtime_root)
    from veriarch.pilot_contracts import PilotConfig, PilotState
    from veriarch.pilot_metrics import MetricContext
    from veriarch.pilot_proposals import state_dict
    from veriarch.v3_contract import V3Contract, context_record
    from veriarch.v3_journal import implementation_record
    from veriarch.v3_turbomq import OBJECTIVE, fingerprint
    from veriarch.weighted_episode_protocol import load_input

    cfg = PilotConfig.from_dict(configuration)
    require(cfg.entity_ids == prepared["context"].config.entity_ids, "partition changes entity universe")
    require(
        [(c.component_id, list(c.entity_ids)) for c in cfg.components]
        == [(c["component_id"], c["entity_ids"]) for c in prepared["components"]],
        "partition changes atomic components",
    )
    require(
        isinstance(complete_assignment, list),
        "assignment must be an explicit complete list, preserving duplicate detection",
    )
    state = PilotState.from_candidate(prepared["context"].preparation_id, complete_assignment, cfg)
    context = MetricContext(
        state.preparation_id, cfg, prepared["context"].row_ids, prepared["vectors"], prepared["graph"].edges
    )
    d = prepared["descriptor"]
    profile = d["future_profile"]
    contract = V3Contract(
        context,
        version=d["treatment"],
        progress_metric=OBJECTIVE,
        direction="maximize",
        delta=None,
        guard_min_service_size=profile["minimum_service_mass"],
        guard_max_service_size=len(cfg.entity_ids) // profile["maximum_mass_denominator"],
        guard_min_lexical_s=None,
        edit_budget=profile["movements"],
        commit_limit=profile["rounds"],
        scan_limit=max(profile["domain_floor"], profile["domain_per_destination"] * (cfg.k - 1)),
    )
    require(
        contract.hard_valid(state) and contract.guard(state), "supplied partition violates native validity/occupancy"
    )
    graph = _graph(context, prepared["projection"], d["scientific_binding"])
    original = dict(
        context=context_record(context),
        contract=contract.to_dict(),
        parent=state_dict(state),
        source_implementation=implementation_record(contract),
        source_cards=prepared["cards"],
        source_omissions=[],
        edits_used=0,
        seen_state_ids=[state.state_id],
        source_provenance=dict(
            parser="B",
            treatment=d["treatment"],
            initializer="EXPLICIT_CALLER_ASSIGNMENT",
            preparation_id=state.preparation_id,
        ),
    )
    if d.get("universe_mode") == "B_FULL_SOURCE_TYPES_V1":
        original["source_omissions"] = [
            dict(entity_id=i, preview_omitted_utf8_bytes=c["omitted_utf8_bytes"], full_evidence=c["full_evidence"])
            for i, c in prepared["cards"].items()
            if c["omitted_utf8_bytes"]
        ]
        original["source_provenance"]["full_evidence"] = dict(
            index=d["roles"]["model_evidence"],
            input_id=d["preparation_id"],
            index_identity=identity(Path(input_dir) / d["roles"]["model_evidence"]),
            consumer_api="open_model_evidence(input_dir, renderer_root); evidence.assemble(input_dir, atom_ids=..., store=store)",
        )
    inp = dict(original=original, weighted_graph=graph.to_dict())
    receiving, parent = load_input(inp)
    start = dict(
        project=d["subject_id"],
        fresh_campaign=profile["native_fresh_campaign"],
        parent_state_id=parent.state_id,
        parent_Q=str(receiving.progress_order(parent)),
        inherited_movements=0,
        inherited_recorded_attempts=0,
        inherited_confirmed_state_ids=[parent.state_id],
        remaining_movement_allowance=profile["movements"],
        original_arm_binding=dict(
            P0_state_id=parent.state_id,
            contract_hash=receiving.contract_hash,
            input_hash=fingerprint(inp),
            preparation_id=parent.preparation_id,
            weighted_context_id=graph.context_id,
        ),
    )
    _, view = _view(
        context, prepared["projection"], d["scientific_binding"], read(Path(input_dir) / "coverage.json")["directed"]
    )
    return dict(
        schema="veriarch-java-b-cold-data-v1",
        project=d["subject_id"],
        origin="EXPLICIT_CALLER_ASSIGNMENT",
        snapshot=dict(
            project=d["subject_id"],
            input=inp,
            start=start,
            own_records=[],
            assignments={parent.state_id: state_dict(parent)},
        ),
        metric_view=view,
        used_budgets=dict(starts=0, scans=0, rounds=0, commits=0, movements=0),
    )


def main():
    sys.dont_write_bytecode = True
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["load", "bind", "materialize", "evidence"])
    ap.add_argument("--input-dir", required=True, type=Path)
    ap.add_argument("--runtime-root", required=True, type=Path)
    ap.add_argument("--configuration", type=Path)
    ap.add_argument("--assignment", type=Path)
    ap.add_argument("--output", type=Path)
    ap.add_argument("--renderer-root", type=Path)
    ap.add_argument("--atom-id", action="append")
    ap.add_argument("--include-context", action="store_true")
    args = ap.parse_args()
    install_data_only_guard()
    configure_runtime(args.runtime_root, read(args.input_dir / "runtime-binding.json"))
    if args.command == "materialize":
        result = materialize(args.input_dir)
        # Import all later seam dependencies now and bind their actual file bytes.
        for module in ("weighted_episode_protocol", "vgr_import", "final_reference", "frozen_six"):
            importlib.import_module("veriarch." + module)
        result["runtime_members"] = runtime_origins(args.runtime_root)
    elif args.command == "load":
        p = load_prepared(args.input_dir, args.runtime_root)
        result = dict(
            status="LOADED_UNASSIGNED",
            entities=len(p["context"].row_ids),
            sources=len(p["sources"]),
            weighted_edges=len(p["graph"].edges),
            directed_sites=len(p["view"].calls),
            baseline_required=True,
            chosen_k=None,
        )
    elif args.command == "evidence":
        require(args.renderer_root and args.output, "evidence needs renderer-root and output")
        require(not args.output.exists(), "refuse to overwrite evidence output")
        evidence, store = open_model_evidence(args.input_dir, args.renderer_root)
        try:
            result = evidence.assemble(
                args.input_dir, atom_ids=args.atom_id, include_context=args.include_context, store=store
            )
        finally:
            store.close()
    else:
        require(
            args.configuration and args.assignment and args.output, "bind needs configuration, assignment and output"
        )
        require(not args.output.exists(), "refuse to overwrite bound snapshot")
        result = bind_partition(args.input_dir, read(args.configuration), read(args.assignment), args.runtime_root)
    if args.output:
        write(args.output, result)
    else:
        print(canonical(result))


if __name__ == "__main__":
    main()
