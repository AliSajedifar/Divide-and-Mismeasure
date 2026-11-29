"""Full source-TYPE projection and lossless, indexed model evidence."""

import hashlib
from collections import Counter, defaultdict

from .consumer import canonical, identity, require, write
from .full_selection import FULL_MODE
from .intake import unique
from .projection import Ownership, Source, bounded_card, graph_projection, strip_source

STATIC = "org.mono2micro.java.staticsemantics"
ANNOTATION = "org.mono2micro.java.annotationoccurrences"


def families(raw):
    result = {k: v for k, v in raw.items() if k != "extensions"}
    namespace_by_family = {}
    for wrapper in raw["extensions"]:
        ns = wrapper["namespace"]
        prefix = {STATIC: "java", ANNOTATION: "annotations"}.get(ns, "optional:" + ns)
        require(ns in (STATIC, ANNOTATION) or not wrapper["required_semantics"], "unknown required semantics")
        payload = wrapper["payload"]
        metadata = {k: v for k, v in wrapper.items() if k != "payload"}
        metadata["payload_metadata"] = {}
        for name, value in payload.items():
            if isinstance(value, list) and (not value or isinstance(value[0], dict)):
                family = prefix + "." + name
                result.setdefault(family, []).extend(value)
                require(namespace_by_family.get(family, ns) == ns, "extension namespace family collision")
                namespace_by_family[family] = ns
            else:
                metadata["payload_metadata"][name] = value
        result.setdefault("extension_metadata", []).append(metadata)
    return result


def universe(f, sources):
    entities = unique(f["entities"], "id")
    types = unique(f["java_types"], "entity_id")
    require(set(types) == {i for i, e in entities.items() if e["kind"] == "TYPE"}, "TYPE/detail coverage")
    atoms = {}
    dispositions = {}
    for ident, t in types.items():
        e = entities[ident]
        span = e.get("span")
        included = e["inclusion_state"] == "INCLUDED"
        source_backed = bool(span and e.get("file_id") in sources and span["start_utf8_byte"] < span["end_utf8_byte"])
        if included:
            require(
                source_backed and e.get("origin") != "LANGUAGE_IMPLICIT", "included TYPE lacks real source declaration"
            )
            sources[e["file_id"]].span(span, e.get("exact_source_slice"))
            atoms[ident] = dict(
                native_id=ident,
                entity_id=ident,
                display_name=e.get("qualified_name") or e.get("name") or ident,
                qualified_name=e.get("qualified_name"),
                source_path=sources[e["file_id"]].path,
                declaration_kind=t["declaration_kind"],
                nesting_kind=t["nesting_kind"],
            )
            dispositions[ident] = "ASSIGNABLE_INCLUDED_SOURCE_TYPE"
        else:
            dispositions[ident] = "CONTEXT_UPSTREAM_" + e["inclusion_state"]
    require(atoms, "no included real source TYPEs")
    return dict(sorted(atoms.items())), dispositions


class FullOwnership(Ownership):
    def __init__(self, f, atoms):
        super().__init__(f, atoms)
        for start in self.nodes:
            seen = set()
            node = start
            while node is not None:
                require(node not in seen and node in self.nodes, "ownership ancestry cycle/missing node")
                seen.add(node)
                node = self.parents.get(node)

    def owner(self, ident):
        seen = set()
        while ident is not None:
            require(ident not in seen, "ownership cycle")
            seen.add(ident)
            require(ident in self.nodes, "missing declared local identity: " + str(ident))
            if ident in self.types:
                # An excluded TYPE is an upstream boundary, not evidence for its outer TYPE.
                return self.type_to_atom.get(ident), ident
            ident = self.parents.get(ident)
        return None, None


def _links(family, row, owners, file_atoms):
    """Exact native joins only; no source/name-based guessed ownership."""
    direct = []
    if family in ("entities", "java.declarations"):
        direct = [row.get("id")]
    elif family in ("java_types", "executables", "fields"):
        direct = [row.get("entity_id")]
    elif family == "invocation_sites":
        direct = [row.get("caller_id")]
    elif family == "java.invocation_details":
        direct = [owners.site_callers.get(row.get("base_invocation_site_id"))]
    elif family == "relations":
        direct = [row.get("source_id")]
    elif family == "java.structural_relations":
        direct = [row.get("source_declaration_id")]
    else:
        direct = [
            row.get(k)
            for k in (
                "owner_id",
                "owner_type_id",
                "base_entity_id",
                "base_invocation_site_id",
                "entity_id",
                "target_id",
                "doc_target_id",
                "source_declaration_id",
                "caller_id",
            )
        ]
    owned = sorted({owners.owner(i)[0] for i in direct if i in owners.nodes and owners.owner(i)[0]})
    refs = set()
    fids = set()

    def visit(value):
        if isinstance(value, list):
            for v in value:
                visit(v)
        elif isinstance(value, dict):
            for key, v in value.items():
                if key in ("file_id", "source_file_id") and isinstance(v, str):
                    fids.add(v)
                if (
                    key in ("stable_id", "resolved_target", "target_id", "target_entity_id")
                    and isinstance(v, str)
                    and v in owners.nodes
                ):
                    target = owners.owner(v)[0]
                    if target:
                        refs.add(target)
                elif isinstance(v, (dict, list)):
                    visit(v)

    visit(row)
    context = sorted({a for fid in fids for a in file_atoms.get(fid, [])}) if not owned else []
    return owned, sorted(refs - set(owned)), context


def transform(raw, profile, output):
    require(profile["universe_mode"] == FULL_MODE, "wrong full profile")
    f = families(raw)
    sources = {r["id"]: Source(r) for r in f["source_files"]}
    require(len(sources) == len(f["source_files"]), "duplicate source file")
    require(len({s.path.casefold() for s in sources.values()}) == len(sources), "source path collision")
    atoms, dispositions = universe(f, sources)
    owners = FullOwnership(f, atoms)
    owners.site_callers = {r["id"]: r["caller_id"] for r in f["invocation_sites"]}
    projection, sites, structural, coverage = graph_projection(f, atoms, owners, sources, allow_unmirrored_references=True)
    axis = list(atoms)
    aliases = {f"T{i + 1:06d}": a for i, a in enumerate(axis)}
    by_id = {a: k for k, a in aliases.items()}
    types = []
    cards = {}
    text_entities = []
    mapping = []
    file_atoms = defaultdict(list)
    docs = defaultdict(list)
    for row in f["comment_facts"]:
        if row.get("doc_target_id") and row["association_status"] == "OWNED":
            docs[row["doc_target_id"]].append(row)
    for ident, node in sorted(owners.nodes.items()):
        atom, nearest = owners.owner(ident)
        mapping.append(
            dict(
                record_kind="NATIVE_OWNER",
                native_id=ident,
                native_kind=node["kind"],
                base_entity_id=node.get("base_entity_id"),
                immediate_owner_id=node.get("owner_id"),
                nearest_type_id=nearest,
                atom=atom,
                disposition="OWNED_BY_ATOM" if atom else "CONTEXT_OR_UNOWNED",
            )
        )
        if ident not in owners.types:
            continue
        detail = owners.types[ident]
        src = sources.get(node.get("file_id"))
        if src is None or not node.get("span"):
            require(ident not in atoms, "assignable TYPE missing source")
            types.append(
                dict(
                    native_id=ident,
                    FQN=node.get("qualified_name"),
                    atom=None,
                    alias=None,
                    declaration_kind=detail["declaration_kind"],
                    nesting_kind=detail["nesting_kind"],
                    disposition=dispositions[ident],
                    immediate_owner_id=node.get("owner_id"),
                    source_status="ABSENT_AS_RECORDED",
                )
            )
            continue
        span, piece = src.span(node["span"], node.get("exact_source_slice"))
        row = dict(
            native_id=ident,
            FQN=node.get("qualified_name"),
            display_name=node.get("qualified_name") or node.get("name") or ident,
            atom=atom,
            alias=by_id.get(atom),
            declaration_kind=detail["declaration_kind"],
            nesting_kind=detail["nesting_kind"],
            disposition=dispositions[ident],
            path=src.path,
            source_sha256=src.record["original_hash"],
            span=node["span"],
            consumer_span=span,
            immediate_owner_id=node.get("owner_id"),
            build_unit_id=src.record.get("build_unit_id"),
            source_root_id=src.record.get("source_root_id"),
        )
        types.append(row)
        if ident not in atoms:
            continue
        file_atoms[node["file_id"]].append(ident)
        excerpt, omitted = bounded_card(piece, profile["card_utf8_byte_limit"])
        cards[ident] = dict(
            entity_id=ident,
            kind=detail["declaration_kind"],
            nesting_kind=detail["nesting_kind"],
            role="BOUNDED_PREVIEW_ONLY",
            excerpt=excerpt,
            omitted_utf8_bytes=omitted,
            full_span_utf8_bytes=len(piece.encode()),
            full_span_sha256=hashlib.sha256(piece.encode()).hexdigest(),
            native_span=node["span"],
            consumer_span=span,
            source_path="source/" + src.path,
            source_sha256=src.record["original_hash"],
            full_evidence=dict(index="model-evidence/index.json", atom_id=ident),
            boundary="Exact B TYPE span; no A coordinates",
        )
        item = dict(
            entity_id=ident,
            kind=detail["declaration_kind"].lower(),
            simple_name=node.get("name"),
            source_path=src.path,
            source_sha256=src.record["original_hash"],
            span=span,
        )
        attached = []
        for doc in docs[ident]:
            ds, dt = src.span(doc["span"], doc["exact_source_slice"])
            if ds["end_offset"] <= span["start_offset"]:
                require(not src.text[ds["end_offset"] : span["start_offset"]].strip(), "nonadjacent documentation")
                attached.append((ds, dt))
        require(len(attached) <= 1, "ambiguous documentation")
        if attached:
            item.update(documentation_span=attached[0][0], documentation=attached[0][1])
        text_entities.append(item)
    source_rows = []
    for fid, src in sorted(sources.items()):
        target = output / "source" / src.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(src.data)
        source_rows.append(
            dict(
                native_id=fid,
                path=src.path,
                sha256=src.record["original_hash"],
                bytes=len(src.data),
                encoding=src.record["encoding"],
                decode_encoding=src.codec,
                parse_status=src.record["parse_status"],
                source_root_id=src.record.get("source_root_id"),
                build_unit_id=src.record.get("build_unit_id"),
                newline_counts=dict(CRLF=src.data.count(b"\r\n"), LF=src.data.count(b"\n") - src.data.count(b"\r\n")),
                canonical_utf8_bytes=len(src.utf8),
                canonical_sha256=hashlib.sha256(src.utf8).hexdigest(),
                canonical_utf16_units=len(src.text.encode("utf-16-le")) // 2,
                canonical_codepoints=len(src.text),
            )
        )
    components = [dict(component_id=a, entity_ids=[a], entity_mass=1) for a in axis]
    for name, value in [
        ("components", components),
        ("projection", projection),
        ("source-cards", cards),
        ("source-index", dict(files=source_rows, types=types)),
        (
            "text-input",
            dict(
                files=[dict(path=s.path, sha256=s.record["original_hash"], encoding=s.codec) for s in sources.values()],
                entities=text_entities,
            ),
        ),
    ]:
        write(output / "native" / (name + ".json"), value)
    indexed = []
    per_atom = {a: dict(owned=[], referenced=[], file_context=[]) for a in axis}
    global_context = []
    raw_counts = {}
    fact_dispositions = Counter()
    with (output / "facts.jsonl").open("wb") as out:
        for family, values in f.items():
            rows = values if isinstance(values, list) else [values]
            raw_counts[family] = len(rows)
            for ordinal, row in enumerate(rows):
                # An optional namespace has no adopted source-field semantics.
                # Preserve its values even when a field resembles a known carrier.
                opaque = family.startswith("optional:") or (
                    family == "extension_metadata" and row["namespace"] not in (STATIC, ANNOTATION)
                )
                record = row if opaque else strip_source(row, sources)
                entry = dict(family=family, ordinal=ordinal, record=record)
                data = (canonical(entry) + "\n").encode()
                offset = out.tell()
                out.write(data)
                owned, referenced, context = _links(family, row, owners, file_atoms)
                number = len(indexed)
                indexed.append(
                    dict(
                        family=family,
                        ordinal=ordinal,
                        offset=offset,
                        bytes=len(data),
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                )
                for atom in owned:
                    per_atom[atom]["owned"].append(number)
                for atom in referenced:
                    per_atom[atom]["referenced"].append(number)
                for atom in context:
                    per_atom[atom]["file_context"].append(number)
                if not owned and not referenced and not context:
                    global_context.append(number)
                disposition = (
                    "EXACT_OWNER"
                    if owned
                    else "REFERENCE_ONLY"
                    if referenced
                    else "FILE_CONTEXT"
                    if context
                    else "GLOBAL_CONTEXT"
                )
                fact_dispositions[disposition] += 1
                mapping.append(
                    dict(
                        record_kind="FACT_ACCESS",
                        family=family,
                        ordinal=ordinal,
                        record_index=number,
                        owners=owned,
                        referenced_by=referenced,
                        context_atoms=context,
                        disposition=disposition,
                    )
                )
    write(
        output / "model-evidence/index.json",
        dict(
            schema="veriarch-full-type-evidence-index-v1",
            axis=axis,
            aliases=aliases,
            facts="facts.jsonl",
            facts_identity=identity(output / "facts.jsonl"),
            source_index="native/source-index.json",
            records=indexed,
            atoms=per_atom,
            global_context=global_context,
            completeness="Every selected canonical/extension record has exact byte retrieval and at least one explicit access disposition",
            unknown_optional_namespaces=sorted(
                {e["namespace"] for e in raw["extensions"] if e["namespace"] not in (STATIC, ANNOTATION)}
            ),
        ),
    )
    with (output / "mapping.jsonl").open("w", encoding="utf-8", newline="\n") as out:
        for row in mapping:
            out.write(canonical(row) + "\n")
        for row in sites:
            out.write(canonical(dict(row, record_kind="SITE_CHANNELS")) + "\n")
        for row in structural:
            out.write(canonical(dict(row, record_kind="STRUCTURAL_CHANNELS")) + "\n")
    coverage.update(
        raw_families=raw_counts,
        sources=dict(
            files=len(sources),
            original_bytes=sum(len(s.data) for s in sources.values()),
            all_original_bytes_preserved=True,
            source_roots=f["source_roots"],
            build_units=len(f["build_units"]),
        ),
        entities=dict(
            atoms=len(axis),
            types=len(types),
            native_entities=len(owners.entities),
            declarations=len(owners.declarations),
            kinds=dict(Counter(t["declaration_kind"] for t in types if t["atom"])),
            nesting=dict(Counter(t["nesting_kind"] for t in types if t["atom"])),
            context_types=[t["native_id"] for t in types if not t["atom"]],
            missing_qualified_names=sum(not t["FQN"] for t in types),
        ),
        parser=dict(
            achieved_mode=raw["analysis"]["achieved_mode"],
            diagnostics=dict(Counter(d["severity"] for d in f["diagnostics"])),
        ),
        evidence=dict(
            records=len(indexed),
            access_dispositions=dict(fact_dispositions),
            previews=len(cards),
            preview_omitted_utf8_bytes=sum(c["omitted_utf8_bytes"] for c in cards.values()),
            full_evidence_index="model-evidence/index.json",
            authoritative_source_copies=1,
            document_overlap="Each TYPE span once; outer/nested spans naturally overlap; no child appended to outer document",
            type_parameter_projection="Exact declaration owner; never a new atom or erased Object target",
        ),
    )
    write(output / "coverage.json", coverage)
    return dict(projection=projection, coverage=coverage, raw_families=f, owners=owners, sources=sources)
