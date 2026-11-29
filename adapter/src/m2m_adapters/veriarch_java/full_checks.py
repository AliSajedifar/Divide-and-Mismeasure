"""Independent full-profile checks over the one decoded native input.

The expected axis and D/S/G are derived here, without calling the projection's
universe, ownership, site-join or graph functions. No native scientific run.
"""

from collections import Counter

from .consumer import require


def reconstruct(f, observed):
    entities = {r["id"]: r for r in f["entities"]}
    declarations = {r["id"]: r for r in f["java.declarations"]}
    types = {r["entity_id"]: r for r in f["java_types"]}
    require(
        len(entities) == len(f["entities"]) and len(declarations) == len(f["java.declarations"]),
        "independent duplicate identities",
    )
    require(not set(entities) & set(declarations), "independent identity collision")
    nodes = entities | declarations
    axis = sorted(i for i, t in types.items() if entities[i]["inclusion_state"] == "INCLUDED")
    admitted = set(axis)

    def nearest(ident):
        seen = set()
        while ident is not None:
            require(ident not in seen and ident in nodes, "independent ownership chain")
            seen.add(ident)
            if ident in types:
                return ident if ident in admitted else None
            row = nodes[ident]
            ident = row.get("base_entity_id") or row.get("owner_id")
        return None

    sites = {}
    for row in f["invocation_sites"]:
        require(row["id"] not in sites or sites[row["id"]] == row, "independent conflicting site mirror")
        sites[row["id"]] = row
    directed = {}
    support = set()
    weights = Counter()
    for sid, row in sites.items():
        target = row["declared_target"]
        span = row["span"]
        if target["status"] != "RESOLVED_LOCAL" or span["start_utf8_byte"] >= span["end_utf8_byte"]:
            continue
        ident = target["target"]["stable_id"]
        require(
            target["target"]["reference_kind"] == "LOCAL" and entities[ident]["kind"] == "EXECUTABLE",
            "independent local executable target",
        )
        a, b = nearest(row["caller_id"]), nearest(ident)
        if a is None or b is None:
            continue
        if row["kind"] == "METHOD_CALL":
            directed[sid] = (a, b)
            if a != b:
                weights[tuple(sorted((a, b)))] += 1
        elif row["kind"] == "CONSTRUCTOR_CALL" and a != b:
            support.add(tuple(sorted((a, b))))
    allowed = {
        "EXTENDS",
        "IMPLEMENTS",
        "FIELD_TYPE",
        "PARAMETER_TYPE",
        "RETURN_TYPE",
        "NESTED_TYPE",
        "GENERAL_TYPE_REFERENCE",
        "CONSTRUCTS_TYPE",
    }
    for row in f["java.structural_relations"]:
        span = row.get("span")
        if (
            row["kind"] not in allowed
            or row["resolution_status"] != "RESOLVED_LOCAL"
            or not span
            or span["start_utf8_byte"] >= span["end_utf8_byte"]
        ):
            continue
        a, b = nearest(row["source_declaration_id"]), nearest(row["resolved_target"])
        if a and b and a != b:
            support.add(tuple(sorted((a, b))))
    expected = {pair: max(1, weights[pair]) for pair in set(weights) | support}
    require(observed["entity_ids"] == axis, "independent full TYPE axis")
    require(
        directed == {r["site_id"]: (r["source"], r["target"]) for r in observed["directed_sites"]}, "independent full D"
    )
    require(len(directed) == len(observed["directed_sites"]), "independent D multiplicity")
    require(support == set(map(tuple, observed["structural_pairs"])), "independent full S")
    require(expected == {(r["a"], r["b"]): r["weight"] for r in observed["weighted_edges"]}, "independent full G")
    require(len(expected) == len(observed["weighted_edges"]), "independent graph duplicate edge")
    return dict(
        check="INDEPENDENT_RAW_FULL_TYPE_D_S_G",
        status="PASS",
        atoms=len(axis),
        directed_sites=len(directed),
        self_sites=sum(a == b for a, b in directed.values()),
        structural_pairs=len(support),
        edges=len(expected),
        weight=sum(expected.values()),
    )


def fact_retrieval(f, store):
    """Compare every indexed fact with raw data, resolving source indirections."""
    counts = Counter()
    index = store.index
    accounted = set(index["global_context"])
    for groups in index["atoms"].values():
        for refs in groups.values():
            accounted.update(refs)
    require(accounted == set(range(len(index["records"]))), "unreachable full evidence record")

    def compare(raw, record):
        if isinstance(raw, list):
            require(isinstance(record, list) and len(raw) == len(record), "retained list shape")
            for a, b in zip(raw, record, strict=False):
                compare(a, b)
        elif isinstance(raw, dict):
            keys = set(raw) - {"original_content_base64", "canonical_utf8_text", "exact_source_slice"}
            expected = keys | ({"exact_source_slice_reference"} if "exact_source_slice" in raw else set())
            require(set(record) == expected, "retained fact fields")
            for key in keys:
                compare(raw[key], record[key])
            if "exact_source_slice" in raw:
                ref = record["exact_source_slice_reference"]
                piece = store.span(ref["span"])
                require(
                    raw["exact_source_slice"] == piece["text"] and ref["sha256"] == piece["sha256"],
                    "complete source slice retrieval",
                )
        else:
            require(raw == record, "retained fact value")

    for n, locator in enumerate(index["records"]):
        family = locator["family"]
        values = f[family]
        values = values if isinstance(values, list) else [values]
        record = store.record(n)
        native = values[locator["ordinal"]]
        if family.startswith("optional:") or (
            family == "extension_metadata"
            and native["namespace"] not in (
                "org.mono2micro.java.staticsemantics", "org.mono2micro.java.annotationoccurrences"
            )
        ):
            require(native == record["record"], "opaque optional namespace value changed")
        else:
            compare(native, record["record"])
        counts[family] += 1
    require(
        not set(counts) - set(f)
        and {k: counts[k] for k in f} == {k: len(v) if isinstance(v, list) else 1 for k, v in f.items()},
        "full fact family/record coverage",
    )
    # Original source fields are carried once as bytes, rather than discarded.
    import base64

    for source in f["source_files"]:
        original, text = store.source(source["id"])
        require(
            original == base64.b64decode(source["original_content_base64"], validate=True)
            and text == source["canonical_utf8_text"],
            "full original/canonical source retrieval",
        )
    return dict(
        check="LOSSLESS_ALL_RAW_FACT_AND_SOURCE_RETRIEVAL",
        status="PASS",
        records=sum(counts.values()),
        families=dict(counts),
        sources=len(f["source_files"]),
    )
