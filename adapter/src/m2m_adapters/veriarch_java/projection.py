"""Declared Java-only universe, occurrence joins, source and graph projection."""

import base64
import hashlib
from collections import Counter, defaultdict

from ..core.custody import normalize_relative_path
from ..core.r10_occurrences import _decode
from .consumer import canonical, require, write
from .intake import unique

STRUCTURAL_KINDS = frozenset(
    {
        "EXTENDS",
        "IMPLEMENTS",
        "FIELD_TYPE",
        "PARAMETER_TYPE",
        "RETURN_TYPE",
        "NESTED_TYPE",
        "GENERAL_TYPE_REFERENCE",
        "CONSTRUCTS_TYPE",
    }
)


class Source:
    def __init__(self, record):
        self.record = record
        self.data = base64.b64decode(record["original_content_base64"], validate=True)
        self.text = record["canonical_utf8_text"]
        self.utf8 = self.text.encode("utf-8")
        self.codec = record["encoding"]
        if self.codec.upper().replace("-", "") == "UTF8" and self.data.startswith(b"\xef\xbb\xbf"):
            self.codec = "utf-8-sig"
        require(_decode(self.data, self.codec) == self.text, "original/canonical decoding mismatch")
        require(
            len(self.data) == record["original_byte_length"]
            and hashlib.sha256(self.data).hexdigest() == record["original_hash"],
            "original source hash/size",
        )
        require(len(self.utf8) == record["canonical_utf8_length"], "canonical UTF-8 length")
        self.path = normalize_relative_path(record["path"])

    def span(self, span, expected=None):
        require(span["file_id"] == self.record["id"], "span file identity")
        a, b = span["start_utf8_byte"], span["end_utf8_byte"]
        require(type(a) is int and type(b) is int and 0 <= a <= b <= len(self.utf8), "invalid UTF-8 span")
        before = self.utf8[:a].decode("utf-8")
        text = self.utf8[a:b].decode("utf-8")
        if "start_original_byte" in span:
            oa, ob = span["start_original_byte"], span["end_original_byte"]
            require(0 <= oa <= ob <= len(self.data), "invalid original-byte span")
            require(_decode(self.data[oa:ob], self.codec) == text, "original/canonical span differs")
        if expected is not None:
            require(expected == text, "exact source slice disagrees")
        return dict(
            start_offset=len(before),
            end_offset=len(before) + len(text),
            start_line=before.count("\n") + 1,
            end_line=(before + text[:-1]).count("\n") + 1,
        ), text


def bounded_card(text, limit):
    data = text.encode("utf-8")
    excerpt = data[:limit].decode("utf-8", errors="ignore")
    return excerpt, len(data) - len(excerpt.encode("utf-8"))


def families(raw):
    result = {k: v for k, v in raw.items() if k != "extensions"}
    for wrapper in raw["extensions"]:
        prefix = "java" if wrapper["namespace"] == "org.mono2micro.java.staticsemantics" else "annotations"
        for name, values in wrapper["payload"].items():
            if isinstance(values, list) and (not values or isinstance(values[0], dict)):
                result.setdefault(prefix + "." + name, []).extend(values)
        result.setdefault("extension_metadata", []).append(
            {k: v for k, v in wrapper.items() if k != "payload"}
            | {
                "payload_metadata": {
                    k: v
                    for k, v in wrapper["payload"].items()
                    if not isinstance(v, list) or (v and not isinstance(v[0], dict))
                }
            }
        )
    return result


def derive_universe(f, sources, profile, reference):
    entities = unique(f["entities"], "id")
    types = unique(f["java_types"], "entity_id")
    require(set(types) == {i for i, e in entities.items() if e["kind"] == "TYPE"}, "type detail coverage")
    candidates = []
    for ident, t in types.items():
        e = entities[ident]
        if (
            t["nesting_kind"] == "TOP_LEVEL"
            and t["declaration_kind"] in ("CLASS", "INTERFACE")
            and e["inclusion_state"] == "INCLUDED"
        ):
            require(e.get("qualified_name"), "missing exact FQN")
            candidates.append(
                dict(
                    entity_id=e["qualified_name"],
                    native_id=ident,
                    entity_kind=t["declaration_kind"].lower(),
                    source_path=sources[e["file_id"]].path,
                    source_sha256=sources[e["file_id"]].record["original_hash"],
                )
            )
    atoms = unique(candidates, "entity_id")
    alignment = {}
    mode = profile["universe_mode"]
    if mode == "COMMON_IDENTITY_REFERENCE":
        require(reference is not None, "common universe requires an identity reference")
        require(
            (reference["commit"], reference["tree"], reference["source_root"])
            == (profile["commit"], profile["tree"], profile["source_root"]),
            "reference subject mismatch",
        )
        refs = unique(reference["entities"], "entity_id")
        require(set(refs) == set(atoms), "missing/extra common atom: " + canonical(sorted(set(refs) ^ set(atoms))))
        ref_files = unique(reference["files"], "path")
        b_files = unique([dict(path=s.path, id=i) for i, s in sources.items()], "path")
        require(set(ref_files) == set(b_files), "A/B source path set differs")
        for path, row in ref_files.items():
            s = sources[b_files[path]["id"]]
            if hashlib.sha256(s.data).hexdigest() == row["sha256"] and len(s.data) == row["bytes"]:
                status = "EXACT_ORIGINAL_BYTES"
            else:
                # Comparison probe only. Never replace B source, source hashes or spans.
                lf = s.data.replace(b"\r\n", b"\n")
                require(
                    b"\r\n" in s.data and hashlib.sha256(lf).hexdigest() == row["sha256"] and len(lf) == row["bytes"],
                    "unexplained source identity conflict: " + path,
                )
                status = "CRLF_TO_LF_COMPARISON_ONLY_ORIGINAL_BYTES_DIFFER"
            alignment[path] = dict(
                status=status,
                A_sha256=row["sha256"],
                B_sha256=s.record["original_hash"],
                A_bytes=row["bytes"],
                B_bytes=len(s.data),
                B_CRLF_count=s.data.count(b"\r\n"),
            )
        for ident, a in atoms.items():
            r = refs[ident]
            require(
                r["source_path"] == a["source_path"] and r["entity_kind"] == a["entity_kind"], "FQN/kind/path conflict"
            )
            require(r["source_sha256"] == ref_files[r["source_path"]]["sha256"], "A entity/file hash conflict")
        comps = unique(reference["components"], "component_id")
        require(
            set(comps) == set(atoms)
            and all(c["entity_ids"] == [i] and c["entity_mass"] == 1 for i, c in comps.items()),
            "non-singleton reference",
        )
    elif mode == "B_TOP_LEVEL_DECLARED":
        require(reference is None, "B-only mode cannot claim common alignment")
    else:
        raise ValueError("an explicit supported universe_mode is required")
    if "expected_counts" in profile:
        wanted = profile["expected_counts"]
        require(
            len(sources) == wanted["files"] and len(types) == wanted["types"] and len(atoms) == wanted["atoms"],
            "population reference mismatch",
        )
    return atoms, alignment


class Ownership:
    def __init__(self, f, atoms):
        self.entities = unique(f["entities"], "id")
        self.declarations = unique(f["java.declarations"], "id")
        require(not set(self.entities).intersection(self.declarations), "entity/declaration ID collision")
        self.nodes = self.entities | self.declarations
        self.type_to_atom = {a["native_id"]: i for i, a in atoms.items()}
        self.types = unique(f["java_types"], "entity_id")
        self.parents = {}
        for ident, e in self.nodes.items():
            if e.get("base_entity_id"):
                require(e["base_entity_id"] in self.entities, "missing declaration base")
                base = self.entities[e["base_entity_id"]]
                if e.get("owner_id") and base.get("owner_id"):
                    require(e["owner_id"] == base["owner_id"], "declaration owner mirror mismatch")
                self.parents[ident] = e["base_entity_id"]
            elif e.get("owner_id"):
                self.parents[ident] = e["owner_id"]
        for family in ("executables", "fields"):
            for e in f[family]:
                require(e["entity_id"] in self.entities, "missing member entity")
                require(self.parents.get(e["entity_id"]) == e["owner_type_id"], "member owner mismatch")
        for ident in self.nodes:
            self.owner(ident)

    def owner(self, ident):
        seen = set()
        while ident is not None:
            require(ident not in seen, "ownership cycle")
            seen.add(ident)
            require(ident in self.nodes, "missing declared local identity: " + str(ident))
            if ident in self.types and self.types[ident]["nesting_kind"] == "TOP_LEVEL":
                return self.type_to_atom.get(ident), ident
            ident = self.parents.get(ident)
        return None, None


def join_sites(f, *, allow_unmirrored_references=False):
    sites = unique(f["invocation_sites"], "id", mirrors=True)
    details = unique(f["java.invocation_details"], "base_invocation_site_id", mirrors=True)
    relations = unique([r for r in f["relations"] if r.get("site_id")], "site_id", mirrors=True)
    require(set(sites) == set(details) and set(relations) <= set(sites), "site/detail/relation coverage")
    require(
        all(allow_unmirrored_references and sites[i]["kind"] == "METHOD_REFERENCE" for i in set(sites) - set(relations)),
        "missing required invocation relation mirror",
    )
    result = []
    expected = {
        "METHOD_CALL": {"METHOD_INVOCATION"},
        "CONSTRUCTOR_CALL": {"CONSTRUCTOR_INVOCATION", "EXPLICIT_CONSTRUCTOR_INVOCATION", "ENUM_CONSTANT_CONSTRUCTION"},
        "METHOD_REFERENCE": {"METHOD_REFERENCE", "CONSTRUCTOR_REFERENCE"},
    }
    for ident, s in sorted(sites.items()):
        d, r = details[ident], relations.get(ident)
        require(d["exact_kind"] in expected[s["kind"]], "invocation exact-kind mismatch")
        if r is None:
            # Some finalized producers retain executable references as sites
            # without emitting a relation mirror. They remain context, never D/S.
            result.append((s, d, None))
            continue
        require(
            r["source_id"] == s["caller_id"] and r["declared_target"] == s["declared_target"],
            "invocation mirror resolution/caller mismatch",
        )
        require(
            r["kind"] == ("REFERENCES_EXECUTABLE" if s["kind"] == "METHOD_REFERENCE" else "INVOKES_DECLARED"),
            "relation kind mismatch",
        )
        target = s["declared_target"].get("target")
        if target:
            require(r["target_reference"] == target, "relation target mirror mismatch")
        if r.get("span"):
            require(r["span"] == s["span"], "relation span mirror mismatch")
        result.append((s, d, r))
    return result


def graph_projection(f, atoms, owner, sources, *, allow_unmirrored_references=False):
    axis = sorted(atoms)
    index = {x: i for i, x in enumerate(axis)}
    sites = []
    directed = []
    structural = []
    pairs = defaultdict(list)
    for s, d, r in join_sites(f, allow_unmirrored_references=allow_unmirrored_references):
        span, _text = sources[s["file_id"]].span(s["span"], s.get("exact_source_slice"))
        a, at = owner.owner(s["caller_id"])
        resolution = s["declared_target"]
        b = bt = None
        if resolution["status"] == "RESOLVED_LOCAL":
            target = resolution["target"]
            require(
                target["reference_kind"] == "LOCAL"
                and owner.entities.get(target["stable_id"], {}).get("kind") == "EXECUTABLE",
                "local target is not an executable",
            )
            b, bt = owner.owner(target["stable_id"])
            declared = resolution.get("declaring_type_reference")
            if declared and declared["reference_kind"] == "LOCAL":
                require(owner.owner(declared["stable_id"])[1] == bt, "declaring owner differs from target owner")
        source_backed = s["span"]["start_utf8_byte"] < s["span"]["end_utf8_byte"]
        disposition = (
            "context-only-kind"
            if s["kind"] != "METHOD_CALL"
            else "not-source-backed"
            if not source_backed
            else "external"
            if resolution["status"] == "RESOLVED_EXTERNAL"
            else "unresolved/partial"
            if resolution["status"] != "RESOLVED_LOCAL"
            else "outside-universe"
            if a is None or b is None
            else "contributes"
        )
        row = dict(
            site_id=s["id"],
            relation_id=r["id"] if r else None,
            detail_id=d["id"],
            kind=s["kind"],
            exact_kind=d["exact_kind"],
            native_resolution=resolution["status"],
            caller_id=s["caller_id"],
            target_id=resolution.get("target", {}).get("stable_id"),
            source=a,
            target=b,
            source_type_id=at,
            target_type_id=bt,
            D_disposition=disposition,
            S_disposition="context-only-kind",
            G_disposition="not-admitted",
            file_id=s["file_id"],
            span=s["span"],
            consumer_span=span,
        )
        if disposition == "contributes":
            row["G_disposition"] = "self-excluded" if a == b else "call-weight"
            directed.append(dict(row, source_index=index[a], target_index=index[b]))
        elif s["kind"] == "CONSTRUCTOR_CALL" and source_backed and resolution["status"] == "RESOLVED_LOCAL" and a and b:
            row["S_disposition"] = "self-excluded" if a == b else "contributes"
            if a != b:
                pairs[tuple(sorted((a, b)))].append(s["id"])
                row["G_disposition"] = "structural-support"
        sites.append(row)
    for r in f["java.structural_relations"]:
        span = r.get("span")
        valid_span = span is not None and span["start_utf8_byte"] < span["end_utf8_byte"]
        if span:
            sources[span["file_id"]].span(span, r.get("exact_source_slice"))
        a, at = owner.owner(r["source_declaration_id"])
        b = bt = None
        if r["resolution_status"] == "RESOLVED_LOCAL":
            b, bt = owner.owner(r["resolved_target"])
        status = (
            "context-only-kind"
            if r["kind"] not in STRUCTURAL_KINDS
            else "external"
            if r["resolution_status"] == "RESOLVED_EXTERNAL"
            else "unresolved/partial"
            if r["resolution_status"] != "RESOLVED_LOCAL"
            else "not-source-backed"
            if not valid_span
            else "outside-universe"
            if not a or not b
            else "self-excluded"
            if a == b
            else "contributes"
        )
        row = dict(
            fact_id=r["id"],
            kind=r["kind"],
            source=a,
            target=b,
            source_type_id=at,
            target_type_id=bt,
            native_resolution=r["resolution_status"],
            S_disposition=status,
            span=span,
        )
        structural.append(row)
        if status == "contributes":
            pairs[tuple(sorted((a, b)))].append(r["id"])
    call_pairs = defaultdict(list)
    for s in directed:
        if s["source"] != s["target"]:
            call_pairs[tuple(sorted((s["source"], s["target"])))].append(s["site_id"])
    edges = [
        dict(
            a=a,
            b=b,
            weight=max(1, len(call_pairs.get((a, b), []))),
            method_call_site_ids=sorted(call_pairs.get((a, b), [])),
            structural_witness_ids=sorted(set(pairs.get((a, b), []))),
        )
        for a, b in sorted(set(pairs) | set(call_pairs))
    ]
    directed_counts = Counter((s["source"], s["target"]) for s in directed)
    coverage = dict(
        raw_sites=len(sites),
        dispositions=dict(Counter(s["D_disposition"] for s in sites)),
        native_resolution=dict(Counter(s["native_resolution"] for s in sites)),
        kinds=dict(Counter(s["kind"] for s in sites)),
        admitted_sites=len(directed),
        directed_pairs=len(directed_counts),
        self_sites=sum(a == b for a, b in [(s["source"], s["target"]) for s in directed]),
        reciprocal_pairs=sum(a < b and (b, a) in directed_counts for a, b in directed_counts),
    )
    return (
        dict(
            entity_ids=axis,
            directed_sites=directed,
            weighted_edges=edges,
            structural_pairs=[list(p) for p in sorted(pairs)],
        ),
        sites,
        structural,
        dict(
            directed=coverage,
            structural=dict(
                raw_facts=len(structural),
                dispositions=dict(Counter(r["S_disposition"] for r in structural)),
                by_kind=dict(Counter(r["kind"] for r in structural)),
                boolean_pairs=len(pairs),
                constructor_site_dispositions=dict(
                    Counter(s["S_disposition"] for s in sites if s["kind"] == "CONSTRUCTOR_CALL")
                ),
            ),
            graph=dict(
                vertices=len(axis),
                nonself_edges=len(edges),
                total_weight=sum(e["weight"] for e in edges),
                structural_only_edges=sum(not e["method_call_site_ids"] for e in edges),
                isolates=sorted(set(axis) - {x for e in edges for x in (e["a"], e["b"])}),
            ),
        ),
    )


def strip_source(value, sources):
    """Replace duplicated source slices with lossless portable source references."""
    if isinstance(value, list):
        return [strip_source(v, sources) for v in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for k, v in value.items():
        if k in {"original_content_base64", "canonical_utf8_text"}:
            continue
        if k == "exact_source_slice":
            span = value.get("span", value.get("declaration_span"))
            if span:
                sources[span["file_id"]].span(span, v)
                result["exact_source_slice_reference"] = dict(span=span, sha256=hashlib.sha256(v.encode()).hexdigest())
                continue
        result[k] = strip_source(v, sources)
    return result


def transform(raw, profile, reference, output):
    f = families(raw)
    files = unique(f["source_files"], "id")
    sources = {i: Source(r) for i, r in files.items()}
    require(len({s.path.casefold() for s in sources.values()}) == len(sources), "duplicate source paths")
    require(
        all(s.path.startswith(profile["source_root"] + "/") for s in sources.values()), "source outside declared root"
    )
    atoms, alignment = derive_universe(f, sources, profile, reference)
    owners = Ownership(f, atoms)
    projection, sites, structural, coverage = graph_projection(f, atoms, owners, sources)
    components = [dict(component_id=i, entity_ids=[i], entity_mass=1) for i in sorted(atoms)]
    cards = {}
    text_entities = []
    type_rows = []
    mapping = []
    types = unique(f["java_types"], "entity_id")
    docs = defaultdict(list)
    for c in f["comment_facts"]:
        if c.get("doc_target_id") and c["association_status"] == "OWNED":
            docs[c["doc_target_id"]].append(c)
    for ident, e in sorted(owners.entities.items()):
        atom, top = owners.owner(ident)
        mapping.append(
            dict(
                kind="ENTITY_OWNER",
                native_id=ident,
                native_kind=e["kind"],
                owning_type=top,
                atom=atom,
                disposition="assignable-member" if atom else "context-only",
            )
        )
        if e["kind"] != "TYPE":
            continue
        src = sources[e["file_id"]]
        span, text = src.span(e["span"], e.get("exact_source_slice"))
        row = dict(
            native_id=ident,
            FQN=e.get("qualified_name"),
            declaration_kind=types[ident]["declaration_kind"],
            nesting_kind=types[ident]["nesting_kind"],
            path=src.path,
            source_sha256=src.record["original_hash"],
            atom=atom,
            disposition="assignable" if ident in owners.type_to_atom else "context-only",
            span=e["span"],
            consumer_span=span,
        )
        type_rows.append(row)
        if ident not in owners.type_to_atom:
            continue
        excerpt, omitted = bounded_card(text, profile["card_utf8_byte_limit"])
        cards[atom] = dict(
            entity_id=atom,
            excerpt=excerpt,
            omitted_utf8_bytes=omitted,
            full_span_utf8_bytes=len(text.encode()),
            source_path="source/" + src.path,
            source_sha256=src.record["original_hash"],
            native_span=e["span"],
            consumer_span=span,
            full_span_sha256=hashlib.sha256(text.encode()).hexdigest(),
            boundary="B full TYPE span; UTF-8 byte endpoints converted to code points",
        )
        item = dict(
            entity_id=atom,
            kind=types[ident]["declaration_kind"].lower(),
            simple_name=e["name"],
            source_path=src.path,
            source_sha256=src.record["original_hash"],
            span=span,
        )
        attached = []
        for doc in docs[ident]:
            ds, dt = src.span(doc["span"], doc["exact_source_slice"])
            if ds["end_offset"] <= span["start_offset"]:
                require(
                    not src.text[ds["end_offset"] : span["start_offset"]].strip(), "nonadjacent owner documentation"
                )
                attached.append((ds, dt))
        require(len(attached) <= 1, "ambiguous attached owner documentation")
        if attached:
            item.update(documentation_span=attached[0][0], documentation=attached[0][1])
        text_entities.append(item)
    for ident, e in sorted(owners.declarations.items()):
        atom, top = owners.owner(ident)
        mapping.append(
            dict(
                kind="DECLARATION_OWNER",
                native_id=ident,
                native_kind=e["kind"],
                base_entity_id=e.get("base_entity_id"),
                owning_type=top,
                atom=atom,
                disposition="assignable-member" if atom else "context-only",
            )
        )
    for s in sources.values():
        target = output / "source" / s.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(s.data)
    source_rows = [
        dict(
            native_id=i,
            path=s.path,
            sha256=s.record["original_hash"],
            bytes=len(s.data),
            encoding=s.record["encoding"],
            decode_encoding=s.codec,
            parse_status=s.record["parse_status"],
            newline_counts=dict(CRLF=s.data.count(b"\r\n"), LF=s.data.count(b"\n") - s.data.count(b"\r\n")),
            types=[t["native_id"] for t in type_rows if t["path"] == s.path],
            comparison=alignment.get(s.path, {"status": "B_ONLY_NO_A_ALIGNMENT_CLAIM"}),
        )
        for i, s in sorted(sources.items())
    ]
    write(output / "native/components.json", components)
    write(output / "native/projection.json", projection)
    write(output / "native/source-cards.json", cards)
    write(
        output / "native/text-input.json",
        dict(
            files=[dict(path=s.path, sha256=s.record["original_hash"], encoding=s.codec) for s in sources.values()],
            entities=sorted(text_entities, key=lambda e: e["entity_id"]),
        ),
    )
    write(output / "native/source-index.json", dict(files=source_rows, types=type_rows))
    facts = []
    for family, rows in f.items():
        for ordinal, value in enumerate(rows if isinstance(rows, list) else [rows]):
            facts.append(dict(family=family, ordinal=ordinal, record=strip_source(value, sources)))
    with (output / "facts.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for row in facts:
            out.write(canonical(row) + "\n")
    with (output / "mapping.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for row in mapping:
            out.write(canonical(row) + "\n")
        for row in sites:
            out.write(canonical(dict(record_kind="SITE_CHANNELS", **row)) + "\n")
        for row in structural:
            out.write(canonical(dict(record_kind="STRUCTURAL_CHANNELS", **row)) + "\n")
    coverage.update(
        sources=dict(
            files=len(sources),
            all_original_bytes_preserved=True,
            alignment=dict(Counter(x["status"] for x in alignment.values())),
        ),
        entities=dict(
            types=len(types),
            atoms=len(atoms),
            context_types=[t["FQN"] for t in type_rows if t["disposition"] == "context-only"],
            native_entities=len(owners.entities),
            declarations=len(owners.declarations),
        ),
        raw_families={k: len(v) for k, v in f.items() if isinstance(v, list)},
        evidence=dict(
            full_source_copies=1,
            raw_status_preserved=True,
            structural_absent_kinds=sorted(STRUCTURAL_KINDS - set(coverage["structural"]["by_kind"])),
            imports="available in full source; no import resolver",
            runtime_dispatch="not available",
            generated_source="producer generated-source provenance retained per file in extension_metadata; no processors executed",
        ),
        parser=dict(
            achieved_mode=raw["analysis"]["achieved_mode"],
            diagnostics=dict(Counter(d["severity"] for d in f["diagnostics"])),
        ),
    )
    write(output / "coverage.json", coverage)
    return dict(
        projection=projection,
        coverage=coverage,
        source_rows=source_rows,
        type_rows=type_rows,
        components=components,
        cards=cards,
        sites=sites,
        structural=structural,
    )
