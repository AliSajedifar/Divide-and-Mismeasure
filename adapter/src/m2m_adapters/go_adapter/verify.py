"""Independent raw-evidence reconstruction and package semantic verifier.

This module intentionally does not import projection or produce. Scope sets,
lexical counts, edge populations, matrices, documents and coverage are derived
from the neutral authenticated index, not writer caches or producer replay.
"""

from __future__ import annotations

import csv
import hashlib
import itertools
import math
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from ..core.serialization import read_adjacency_npz, read_jsonl, read_parquet_matrix
from .contracts import ARTIFACTS, COMMON, EMITTED, NUMERIC, SETTINGS, UNSUPPORTED, check, envelope
from .governance import consumer, loss_records, package_manifest, requirements
from .intake import RawIndex, read


def words(text: str) -> list[str]:
    result: list[str] = []
    for is_word, letters in itertools.groupby(text, key=str.isalnum):
        if not is_word:
            continue
        run = "".join(letters)
        cuts = (
            [0]
            + [
                j
                for j in range(1, len(run))
                if run[j].isupper()
                and (
                    run[j - 1].islower()
                    or run[j - 1].isdigit()
                    or (run[j - 1].isupper() and j + 1 < len(run) and run[j + 1].islower())
                )
            ]
            + [len(run)]
        )
        result.extend(run[a:b].lower() for a, b in itertools.pairwise(cuts))
    return result


class Expected:
    """One independent expected population, reused within a live subject session."""

    def __init__(self, raw: RawIndex):
        self.raw = raw
        self.file = {r["id"]: r for r in raw.rows("file")}
        self.decl = {r["id"]: r for r in raw.rows("declaration")}
        nonblank = {
            r["data"]["file"]["id"]
            for r in self.decl.values()
            if r["data"]["kind"] != "BLANK_BINDING" and r["data"].get("name") != "_"
        }
        self.reason: dict[str, list[str]] = {}
        self.scope_unknown = False
        for fid, row in self.file.items():
            d = row["data"]
            tests = [
                (d["role"] == "UNKNOWN" or d["origin"] == "UNKNOWN", "UNKNOWN_ROLE_OR_ORIGIN"),
                (d["origin"] == "GENERATED", "GENERATED"),
                (d["role"] != "PRODUCTION", "ROLE_" + d["role"]),
                (d["membership"] != "ACTIVE", "MEMBERSHIP_" + d["membership"]),
                (d["semantic_inclusion"] != "SELECTED", "SEMANTIC_" + d["semantic_inclusion"]),
                (d["parse_status"] != "OK", "PARSE_" + d["parse_status"]),
                (not d["path"].endswith(".go"), "NON_GO_SOURCE"),
                (fid not in nonblank, "NO_NONBLANK_DECLARATION"),
            ]
            self.reason[fid] = [reason for failed, reason in tests if failed]
            if tests[0][0] and d["semantic_inclusion"] == "SELECTED" and d["path"].endswith(".go"):
                self.scope_unknown = True
        self.files = sorted(
            (fid for fid in self.file if not self.reason[fid]),
            key=lambda fid: (
                raw.get(self.file[fid]["data"]["package"]["id"])["data"]["module_root"].encode(),
                self.file[fid]["data"]["path"].encode(),
                fid.encode(),
            ),
        )
        self.file_set = set(self.files)
        kinds = {"FUNCTION", "METHOD", "INTERFACE_METHOD", "CLOSURE", "INIT_FUNCTION", "INITIALIZER"}
        self.ops = [
            key
            for key, r in self.decl.items()
            if r["data"]["kind"] in kinds and r["data"]["file"]["id"] in self.file_set
        ]
        self.ops.sort(key=lambda key: self.op_order(key))
        self.op_set = set(self.ops)
        self.token_counts: dict[str, Counter[str]] = {k: Counter() for k in self.files}
        self.c_sites: dict[str, tuple[str, str]] = {}
        self.o_sites: dict[str, tuple[str, str]] = {}
        self.t_sites: dict[str, tuple[str, str]] = {}
        self.i_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        self.comments: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.tags: list[dict[str, Any]] = []
        self.imports = []
        self.call_bases: dict[str, str] = {}
        self.call_modes: dict[str, str] = {}
        for row in raw.rows("occurrence"):
            d, key, kind = row["data"], row["id"], row["data"]["kind"]
            fid = d["file"]["id"]
            if self.is_text(d) and fid in self.file_set:
                self.token_counts[fid].update(words(d["source_text"]))
            if kind == "COMMENT" and d.get("target", {}).get("scope") == "LOCAL":
                self.comments[d["target"]["id"]].append(row)
            if kind == "CALL":
                self.call_bases[key] = d["dispatch"]["kind"] + "_DECLARATION"
                self.call_modes[key] = d["call_mode"]
                for operation, sites in ((False, self.c_sites), (True, self.o_sites)):
                    reason, source, target = self.call_decision(d, operation)
                    if not reason:
                        sites[key] = (str(source), str(target))
            if kind == "TYPE_USE":
                reason, target = self.type_decision(d)
                if not reason:
                    self.t_sites[key] = (fid, str(target))
            if kind == "TAG":
                self.tags.append(
                    {
                        "id": key,
                        "pointer": row["pointer"],
                        "file_id": fid,
                        "target": d["target"],
                        "source_text": d["source_text"],
                        "file_scope_reasons": self.reason[fid],
                    }
                )
            if kind == "IMPORT":
                self.imports.append(
                    {
                        "id": key,
                        "pointer": row["pointer"],
                        "file_id": fid,
                        "import_path": d["import_path"],
                        "target_scope": d["target"]["scope"],
                    }
                )
        for row in raw.rows("relation"):
            d = row["data"]
            pair = d["source"]["id"], d["target"]["id"]
            if all(self.decl[k]["data"]["file"]["id"] in self.file_set for k in pair):
                self.i_groups[pair].append(row)
        self.vocab = sorted({t for c in self.token_counts.values() for t in c}, key=str.encode)
        self.df = [sum(t in c for c in self.token_counts.values()) for t in self.vocab]
        self.idf = [math.log((1 + len(self.files)) / (1 + n)) + 1 for n in self.df]
        positions = {t: i for i, t in enumerate(self.vocab)}
        self.tfidf = np.zeros((len(self.files), len(self.vocab)), dtype=np.float64)
        for i, key in enumerate(self.files):
            for word, count in self.token_counts[key].items():
                j = positions[word]
                self.tfidf[i, j] = count * self.idf[j]
            norm = math.sqrt(math.fsum(float(v) ** 2 for v in self.tfidf[i]))
            if norm:
                self.tfidf[i] /= norm
        self.c = self.matrix(self.files, list(self.c_sites.values()))
        type_edges = list(self.t_sites.values())
        implementation_edges = [tuple(self.decl[k]["data"]["file"]["id"] for k in pair) for pair in self.i_groups]
        self.r = self.c + self.matrix(self.files, type_edges + implementation_edges)

    def op_order(self, identifier: str) -> tuple[Any, ...]:
        d = self.decl[identifier]["data"]
        f = self.file[d["file"]["id"]]["data"]
        return (
            self.raw.get(f["package"]["id"])["data"]["module_root"].encode(),
            f["path"].encode(),
            d["span"]["start"],
            d["span"]["end"],
            d["kind"].encode(),
            identifier.encode(),
        )

    @staticmethod
    def matrix(order: list[str], edges: list[tuple[str, ...]]) -> Any:
        positions = {k: i for i, k in enumerate(order)}
        output = np.zeros((len(order), len(order)), dtype=np.float64)
        for (source, target), count in Counter(edges).items():
            check(source in positions and target in positions, "oracle unexpected endpoint")
            check(count <= 2**53, "count precision")
            output[positions[source], positions[target]] = count
        return output

    @staticmethod
    def is_text(d: dict[str, Any]) -> bool:
        return d["kind"] == "COMMENT" or (
            d["kind"] == "IDENTIFIER" and d["source_text"] != "_" and d["role"] in {"USE", "DECLARATION"}
        )

    def call_decision(self, d: dict[str, Any], operation: bool) -> tuple[str, str | None, str | None]:
        fid, target = d["file"]["id"], d["binding"]["target"]
        reason = ""
        source: str | None = fid
        dest: str | None = None
        if self.reason[fid]:
            reason = "SOURCE_FILE_" + self.reason[fid][0]
        elif d["binding"]["status"] != "BOUND":
            reason = "BINDING_" + d["binding"]["status"]
        elif target["scope"] != "LOCAL":
            reason = "TARGET_" + target["scope"]
        else:
            dest = self.decl[target["id"]]["data"]["file"]["id"]
            if self.reason[dest]:
                reason = "TARGET_FILE_" + self.reason[dest][0]
            elif d["dispatch"] not in [
                {"kind": "DIRECT", "status": "STATIC_DECLARATION"},
                {"kind": "INTERFACE", "status": "UNKNOWN"},
            ]:
                reason = "DISPATCH_NOT_ADMITTED"
            elif operation:
                source = d["owner"]["id"]
                while source in self.decl and source not in self.op_set:
                    source = self.decl[source]["data"]["owner"]["id"]
                if source not in self.op_set:
                    reason, source = "NO_OPERATION_OWNER", None
                dest = target["id"]
        return reason, source, dest

    def type_decision(self, d: dict[str, Any]) -> tuple[str, str | None]:
        fid = d["file"]["id"]
        if self.reason[fid]:
            return "SOURCE_FILE_" + self.reason[fid][0], None
        if d["type_status"] != "KNOWN":
            return "TYPE_UNAVAILABLE", None
        if d["target"]["scope"] != "LOCAL":
            return "TARGET_" + d["target"]["scope"], None
        target = self.decl[d["target"]["id"]]["data"]["file"]["id"]
        return ("TARGET_FILE_" + self.reason[target][0], None) if self.reason[target] else ("", target)

    def order(self, method: str) -> list[str]:
        return self.ops if method == "magnet" else self.files

    def gates(self, method: str) -> list[str]:
        failures = []
        if self.raw.analysis["semantic_status"] != "COMPLETE":
            failures.append("PARTIAL_CONTEXT_NOT_ADMITTED")
        if self.scope_unknown:
            failures.append("UNKNOWN_SELECTED_SCOPE")
        if not self.order(method):
            failures.append("EMPTY_REQUIRED_UNIT_POPULATION")
        if method in NUMERIC and not self.vocab:
            failures.append("EMPTY_REQUIRED_VOCABULARY")
        if method == "data-centric":
            failures += [
                "NO_STRUCTURED_DATABASE_CARRIER",
                "NO_VALIDATED_TABLE_TO_FILE_MAPPING",
                "NATIVE_ONLY_INTERPRETATION_BOUNDARY",
            ]
        return failures

    @staticmethod
    def group_id(pair: tuple[str, str]) -> str:
        return "implements-pair:" + hashlib.sha256("\n".join(pair).encode()).hexdigest()

    def facts(self, method: str, emitted: bool) -> Iterator[dict[str, Any]]:
        for row in self.raw.rows():
            if row["family"] not in {"occurrence", "relation", "diagnostic"}:
                continue
            d = row["data"]
            reason, group, lexical_unit, tokens = "CONTEXT_ONLY", None, None, None
            dimensions: dict[str, Any] = {}
            if row["family"] == "occurrence":
                fid = d["file"]["id"]
                dimensions = {"file_id": fid, "file_scope_reasons": self.reason[fid]}
                if d["kind"] == "CALL":
                    dimensions.update(
                        binding=d["binding"]["status"],
                        target_scope=d["binding"]["target"]["scope"],
                        dispatch=d["dispatch"],
                        call_mode=d["call_mode"],
                    )
                    if method not in {"data-centric", "monoembed"}:
                        reason, _, _ = self.call_decision(d, method == "magnet")
                        if not reason:
                            group = row["id"]
                elif d["kind"] == "TYPE_USE" and method == "rldec":
                    reason, _ = self.type_decision(d)
                    if not reason:
                        group = row["id"]
                elif method in NUMERIC and self.is_text(d):
                    if fid in self.file_set:
                        reason, lexical_unit, tokens = "", fid, dict(Counter(words(d["source_text"])))
                    else:
                        reason = "SOURCE_FILE_" + self.reason[fid][0]
                elif d["kind"] in {"CONVERSION", "UNCLASSIFIED_APPLICATION"}:
                    reason = d["kind"]
            elif row["family"] == "relation" and method == "rldec":
                pair = d["source"]["id"], d["target"]["id"]
                if pair in self.i_groups:
                    reason, group = "", self.group_id(pair)
                else:
                    reason = "IMPLEMENTS_ENDPOINT_EXCLUDED"
            status = {"": "CONTRIBUTED", "CONTEXT_ONLY": "CONTEXT_ONLY"}.get(reason, "EXPLICITLY_EXCLUDED")
            if reason in {
                "BINDING_DYNAMIC",
                "BINDING_UNRESOLVED",
                "TYPE_UNAVAILABLE",
                "UNCLASSIFIED_APPLICATION",
                "NO_OPERATION_OWNER",
            }:
                status = "UNAVAILABLE_OR_UNRESOLVED"
            yield {
                "id": row["id"],
                "pointer": row["pointer"],
                "family": row["family"],
                "kind": d.get("kind", "DIAGNOSTIC"),
                "disposition": status,
                "reason": reason or "DECLARED_CONTRIBUTION",
                "dimensions": dimensions,
                "contribution_id": group,
                "lexical_unit_id": lexical_unit,
                "token_counts": tokens,
                "population_role": "EMITTED" if emitted else "CANDIDATE_NOT_EMITTED",
            }

    def metrics(self, method: str, emitted: bool, counts: Counter[str]) -> dict[str, Any]:
        selected = (
            {} if method in {"data-centric", "monoembed"} else self.o_sites if method == "magnet" else self.c_sites
        )
        pairs = {tuple(sorted((a, b))) for a, b in selected.values() if a != b}
        incident = set(itertools.chain.from_iterable(selected.values()))
        graph_incident = set(itertools.chain.from_iterable(pairs))
        ids = self.order(method)
        return {
            "input_member_count": len(self.raw.inputs),
            "record_count": sum(self.raw.universe["families"].values()),
            "file_count": len(self.file),
            "file_unit_count": len(self.files),
            "selected_source_file_count": sum(
                r["data"]["semantic_inclusion"] == "SELECTED" for r in self.file.values()
            ),
            "file_primary_exclusions": dict(Counter(v[0] for v in self.reason.values() if v)),
            "file_role_origin_populations": dict(
                Counter(r["data"]["origin"] + "/" + r["data"]["role"] for r in self.file.values())
            ),
            "declaration_count": len(self.decl),
            "file_mapped_declaration_count": sum(r["data"]["file"]["id"] in self.file_set for r in self.decl.values()),
            "operation_unit_count": len(self.ops),
            "candidate_unit_count": len(ids),
            "emitted_unit_count": len(ids) if emitted else 0,
            "raw_call_count": len(self.call_bases),
            "file_call_candidate_sites": len(self.c_sites),
            "method_call_sites": len(selected),
            "call_basis_counts": dict(Counter(self.call_bases[k] for k in selected)),
            "call_mode_counts": dict(Counter(self.call_modes[k] for k in selected)),
            "self_call_sites": sum(a == b for a, b in selected.values()),
            "self_pair_count": len({a for a, b in selected.values() if a == b}),
            "undirected_pair_count": len(pairs),
            "call_isolate_ids": [k for k in ids if k not in incident],
            "graph_isolate_ids": [k for k in ids if k not in graph_incident],
            "type_use_contributions": len(self.t_sites),
            "implements_pair_count": len(self.i_groups),
            "implements_witness_count": sum(map(len, self.i_groups.values())),
            "rldec_interaction_sum": int(self.r.sum()),
            "vocabulary_size": len(self.vocab),
            "tfidf_cell_population": int(self.tfidf.size),
            "lexical_token_count": sum(c.total() for c in self.token_counts.values()),
            "lexical_zero_unit_ids": [k for k in self.files if not self.token_counts[k]],
            "source_byte_population": sum(len(self.raw.source(k)) for k in self.files),
            "fact_population": counts.total(),
            "fact_dispositions": dict(counts),
            "raw_tag_count": len(self.tags),
            "raw_import_count": len(self.imports),
            "database_table_count": None,
            "database_relationship_count": None,
            "runtime_call_count": None,
            "native_entity_count": None,
            "native_feature_count": None,
            "unknown_population_reason": "NOT_ESTABLISHED_BY_STATIC_NATIVE_CONTRACT;NOT_ZERO",
        }

    def units(self, method: str, emitted: bool) -> list[dict[str, Any]]:
        ids = self.order(method)
        order = {key: n for n, key in enumerate(ids)}
        rows = (
            self.file.values()
            if method != "magnet"
            else (
                r
                for r in self.decl.values()
                if r["data"]["kind"]
                in {"FUNCTION", "METHOD", "INTERFACE_METHOD", "CLOSURE", "INIT_FUNCTION", "INITIALIZER"}
            )
        )
        output = []
        for r in rows:
            d = r["data"]
            fid = r["id"] if method != "magnet" else d["file"]["id"]
            f = self.file[fid]["data"]
            n = order.get(r["id"])
            output.append(
                {
                    "unit_id": r["id"],
                    "source_pointer": r["pointer"],
                    "entity_kind": "GO_OPERATION" if method == "magnet" else "GO_SOURCE_FILE",
                    "file_id": fid,
                    "path": f["path"],
                    "package": f.get("package"),
                    "span": d.get("span", {"file": {"scope": "LOCAL", "id": fid}, "start": 0, "end": f["byte_length"]}),
                    "native_kind": d.get("kind", "FILE"),
                    "owner": d.get("owner"),
                    "receiver": d.get("receiver"),
                    "body_state": d.get("body_state"),
                    "display_label": d.get("display_name", f["path"]),
                    "source_sha256": f["sha256"],
                    "admission_reasons": self.reason[fid],
                    "scope_predicates": {
                        k: f[k] for k in ("origin", "role", "membership", "semantic_inclusion", "parse_status")
                    },
                    "ordinal": n,
                    "alias": None if n is None else f"u{n:06d}",
                    "emitted": emitted and n is not None,
                    "population_role": "ADMITTED" if emitted and n is not None else "CANDIDATE_NOT_EMITTED",
                }
            )
        return output

    def entities(self, method: str, emitted: bool) -> Iterator[dict[str, Any]]:
        ids = set(self.order(method))
        for r in self.decl.values():
            d = r["data"]
            fid = d["file"]["id"]
            key = r["id"] if method == "magnet" else fid
            yes = key in ids
            yield {
                "native_id": r["id"],
                "pointer": r["pointer"],
                "kind": d["kind"],
                "file_id": fid,
                "owner": d["owner"],
                "unit_id": key if yes else None,
                "emitted_unit_id": key if yes and emitted else None,
                "mapping_role": "OPERATION_IDENTITY_OR_CONTEXT"
                if method == "magnet"
                else "DECLARATION_TO_PHYSICAL_FILE",
                "reason": "ADMITTED" if yes else self.reason[fid][0] if self.reason[fid] else "NON_OPERATION_CONTEXT",
            }

    def contributions(self, method: str) -> Iterator[dict[str, Any]]:
        axis = {k: i for i, k in enumerate(self.files)}
        carrier = (
            "file_interactions.parquet"
            if method == "rldec"
            else "structural/file_calls.npy"
            if method == "hierdec"
            else "file_calls.parquet"
        )
        for layer, sites in (("C", self.c_sites), ("T", self.t_sites if method == "rldec" else {})):
            for key, (a, b) in sites.items():
                r = self.raw.get(key)
                d = r["data"]
                result = {
                    "contribution_id": key,
                    "source_unit_id": a,
                    "target_unit_id": b,
                    "layer": layer,
                    "weight": 1,
                    "contributors": [{"id": key, "pointer": r["pointer"]}],
                    "row": axis[a],
                    "column": axis[b],
                    "output_artifact": carrier,
                }
                if layer == "C":
                    result.update(
                        edge_basis=self.call_bases[key],
                        call_mode=self.call_modes[key],
                        file_id=d["file"]["id"],
                        start=d["span"]["start"],
                        end=d["span"]["end"],
                    )
                yield result
        if method == "rldec":
            for pair, witnesses in self.i_groups.items():
                a, b = [self.decl[k]["data"]["file"]["id"] for k in pair]
                yield {
                    "contribution_id": self.group_id(pair),
                    "source_unit_id": a,
                    "target_unit_id": b,
                    "layer": "I",
                    "weight": 1,
                    "declaration_pair": list(pair),
                    "contributors": [
                        {
                            "id": r["id"],
                            "pointer": r["pointer"],
                            "form": r["data"]["form"],
                            "source_instance_witness": r["data"]["source_instance_witness"],
                            "target_instance_witness": r["data"]["target_instance_witness"],
                        }
                        for r in witnesses
                    ],
                    "row": axis[a],
                    "column": axis[b],
                    "output_artifact": carrier,
                }

    def documents(self, operation: bool) -> Iterator[dict[str, Any]]:
        for ordinal, key in enumerate(self.ops if operation else self.files):
            d = self.decl[key]["data"] if operation else self.file[key]["data"]
            fid = d["file"]["id"] if operation else key
            source = self.raw.source(fid)
            if not operation:
                yield {
                    "unit_id": key,
                    "ordinal": ordinal,
                    "entity_kind": "GO_SOURCE_FILE",
                    "language": "go",
                    "source_file_id": fid,
                    "source_path": d["path"],
                    "source_sha256": d["sha256"],
                    "source_byte_length": len(source),
                    "content": source.decode("utf-8"),
                    "content_sha256": hashlib.sha256(source).hexdigest(),
                }
                continue
            span = d["span"]
            outside = [
                r
                for r in self.comments[key]
                if not (span["start"] <= r["data"]["span"]["start"] and r["data"]["span"]["end"] <= span["end"])
            ]
            outside.sort(key=lambda r: (r["data"]["span"]["start"], r["id"].encode()))
            pieces = []
            segments = []
            cursor = 0
            for r in [*outside, self.decl[key]]:
                s = r["data"]["span"]
                piece = source[s["start"] : s["end"]]
                is_primary = r["id"] == key
                segments.append(
                    {
                        "role": "PRIMARY" if is_primary else "ATTACHED_COMMENT",
                        "id": r["id"],
                        "pointer": r["pointer"],
                        "span": s,
                        "content": piece.decode("utf-8"),
                        "sha256": hashlib.sha256(piece).hexdigest(),
                        "output_start": cursor,
                        "output_end": cursor + len(piece),
                    }
                )
                pieces.append(piece + (b"" if is_primary else b"\n"))
                cursor += len(pieces[-1])
            content = b"".join(pieces)
            overlaps = []
            for other in self.ops:
                od = self.decl[other]["data"]
                a, b = max(span["start"], od["span"]["start"]), min(span["end"], od["span"]["end"])
                if other != key and od["file"]["id"] == fid and a < b:
                    overlaps.append({"unit_id": other, "start": a, "end": b, "bytes": b - a})
            yield {
                "unit_id": key,
                "ordinal": ordinal,
                "operation_kind": d["kind"],
                "source_file_id": fid,
                "source_sha256": self.file[fid]["data"]["sha256"],
                "segments": segments,
                "separator": "ONE_LF_AFTER_EACH_OUTSIDE_COMMENT",
                "content": content.decode("utf-8"),
                "content_sha256": hashlib.sha256(content).hexdigest(),
                "primary_overlaps": overlaps,
            }

    def persistence_sources(self) -> dict[str, Any]:
        files = []
        for fid, row in self.file.items():
            if row["data"]["semantic_inclusion"] == "SELECTED":
                raw = self.raw.source(fid)
                hits = []
                for marker in (
                    "CREATE TABLE",
                    "CREATE INDEX",
                    "ALTER TABLE",
                    "AUTOMIGRATE",
                    "GORM.OPEN",
                    "XORM.NEWENGINE",
                ):
                    offset = 0
                    pieces = raw.upper().split(marker.encode())
                    for piece in pieces[:-1]:
                        offset += len(piece)
                        hits.append({"marker": marker, "start": offset, "end": offset + len(marker)})
                        offset += len(marker)
                files.append(
                    {
                        "file_id": fid,
                        "source_sha256": row["data"]["sha256"],
                        "bytes_inspected": len(raw),
                        "file_scope_reasons": self.reason[fid],
                        "literal_candidates": hits,
                    }
                )
        return {
            "rule": "CASE_INSENSITIVE_LITERAL_BYTE_MATCHES;MAY_INCLUDE_COMMENTS;NOT_SCHEMA_COMPLETENESS",
            "files": files,
        }


def same_rows(actual: Iterator[Any], expected: Iterator[Any], label: str) -> int:
    sentinel = object()
    count = 0
    for count, (a, b) in enumerate(itertools.zip_longest(actual, expected, fillvalue=sentinel), 1):
        check(a == b, f"semantic {label} row {count - 1}")
    return count


def verify_package(
    expected: Expected, path: Path, method: str, subject: str, identity: dict[str, Any]
) -> dict[str, Any]:
    """Called after seal validation; outputs full observations, not just PASS."""
    e = expected
    failures = e.gates(method)
    emitted = not failures
    terminal = EMITTED if emitted else UNSUPPORTED
    ids = e.order(method)
    comparisons = []

    def governed(name: str, role: str, data: dict[str, Any]) -> None:
        check(read(path / name) == envelope(role, subject, method, data), f"semantic {name}")
        comparisons.append(name)

    governed("units.json", "units", {"records": e.units(method, emitted)})
    governed(
        "entity-order-manifest.json",
        "entity-order",
        {
            "candidate_unit_ids": ids,
            "emitted_unit_ids": ids if emitted else [],
            "aliases": {k: f"u{i:06d}" for i, k in enumerate(ids)},
            "ordering": "MODULE_PATH_SPAN_KIND_ID_UTF8" if method == "magnet" else "MODULE_PATH_ID_UTF8",
            "mapping_cardinality": "OPERATION_IDENTITY"
            if method == "magnet"
            else "MANY_DECLARATIONS_TO_ONE_PHYSICAL_FILE",
        },
    )
    same_rows(read_jsonl(path / "entity-to-unit.jsonl"), e.entities(method, emitted), "entity mapping")
    counts: Counter[str] = Counter()

    def facts() -> Iterator[dict[str, Any]]:
        for row in e.facts(method, emitted):
            counts[row["disposition"]] += 1
            yield row

    same_rows(read_jsonl(path / "fact-dispositions.jsonl"), facts(), "fact/contributor/token disposition")
    metrics = e.metrics(method, emitted, counts)
    governed("coverage-summary.json", "coverage", metrics)
    governed("requirement-status.json", "requirements", {"entries": requirements(method, metrics, terminal)})
    governed("adapter-loss-ledger.json", "loss", {"entries": loss_records(method, metrics, terminal)})
    governed("consumer-input-contract.json", "consumer", consumer(method, ids, emitted))
    governed(
        "execution-record.json",
        "execution",
        {
            "command": "m2m_adapters.go_adapter",
            "method_execution": "NOT_RUN",
            "models": "NOT_RUN",
            "runtime": identity["runtime"],
            "timings": "SUBJECT_EXECUTION_LOG_OUTSIDE_SCIENTIFIC_PACKAGE",
        },
    )

    def matrix(name: str, target: Any, columns: list[str], integral: bool) -> None:
        if name.endswith(".parquet"):
            values, rows, cols = read_parquet_matrix(path / name)
            check(rows == ids and cols == columns, f"semantic axis {name}")
        elif name.endswith(".npz"):
            values = read_adjacency_npz(path / name)
        else:
            values = np.load(path / name, allow_pickle=False)
        check(
            values.dtype.str == "<f8" and values.shape == target.shape and values.flags.c_contiguous,
            f"semantic shape {name}",
        )
        check(np.isfinite(values).all(), f"nonfinite {name}")
        check(
            np.array_equal(values, target) if integral else np.allclose(values, target, rtol=1e-12, atol=1e-12),
            f"semantic numeric values {name}",
        )
        comparisons.append(name)

    source_mappings = []
    graph_mapping: dict[str, Any] | None = None
    if emitted:
        if method in NUMERIC:
            actual = read(path / "vocabulary-manifest.json")
            vd = actual["data"]
            check(np.allclose(vd["idf"], e.idf, atol=1e-12, rtol=1e-12), "semantic idf")
            vd["idf"] = e.idf
            check(
                actual
                == envelope(
                    "vocabulary",
                    subject,
                    method,
                    {
                        "ordered_tokens": e.vocab,
                        "document_count": len(e.files),
                        "document_frequencies": e.df,
                        "idf": e.idf,
                        "raw_token_counts_by_unit": {k: dict(v) for k, v in e.token_counts.items()},
                        "zero_unit_ids": [k for k in e.files if not e.token_counts[k]],
                        "rldec_retained_columns": [i for i, df in enumerate(e.df) if df <= len(e.files) // 2],
                        "settings": SETTINGS,
                    },
                ),
                "semantic vocabulary",
            )
        if method == "rldec":
            matrix("file_interactions.parquet", e.r, ids, True)
            matrix("file_tfidf.parquet", e.tfidf, e.vocab, False)
            filtered = e.tfidf[:, [i for i, df in enumerate(e.df) if df <= len(e.files) // 2]]
            matrix("file_semantic_similarity.parquet", filtered @ filtered.T, ids, False)
        if method in {"mo2om", "msextractor"}:
            matrix("file_calls.parquet", e.c, ids, True)
        if method == "msextractor":
            matrix("file_tfidf.parquet", e.tfidf, e.vocab, False)
        if method == "hierdec":
            matrix("structural/file_calls.npy", e.c, ids, True)
            matrix("semantic/file_tfidf.npy", e.tfidf, e.vocab, False)
            check(
                read(path / "structural/file_names.json") == read(path / "semantic/file_names.json") == ids,
                "semantic modality axes",
            )
        if method in {"rldec", "mo2om", "msextractor", "hierdec"}:
            name = "relation-contributions.jsonl" if method == "rldec" else "call-contributions.jsonl"
            same_rows(read_jsonl(path / name), e.contributions(method), "contribution/cell")
        if method in {"mo2om", "monoembed", "magnet"}:
            operation = method == "magnet"
            name = "operation-documents.jsonl" if operation else "unit-documents.jsonl"
            same_rows(read_jsonl(path / name), e.documents(operation), "source document/segment")
            source_mappings = (
                [
                    {
                        "unit_id": key,
                        "native_pointer": e.decl[key]["pointer"],
                        "output_artifact": name,
                        "output_row": i,
                        "output_field": "segments",
                        "rule": "EACH_SEGMENT_EXACT_INPUT_SPAN;EXPLICIT_LF_SEPARATORS",
                    }
                    for i, key in enumerate(ids)
                ]
                if operation
                else [
                    {
                        "unit_id": key,
                        "native_pointer": e.file[key]["pointer"],
                        "source_file_id": key,
                        "input_start": 0,
                        "input_end": len(e.raw.source(key)),
                        "output_artifact": name,
                        "output_row": i,
                        "output_field": "content",
                    }
                    for i, key in enumerate(ids)
                ]
            )
        if method == "magnet":
            nonself: dict[tuple[str, str], list[str]] = defaultdict(list)
            self_sites: dict[str, list[str]] = defaultdict(list)
            for site, (origin, target) in e.o_sites.items():
                if origin != target:
                    nonself[(min(origin, target), max(origin, target))].append(site)
                else:
                    self_sites[origin].append(site)
            graph_mapping = {
                "removed_self_sites": dict(self_sites),
                "edges": [
                    {
                        "units": [a, b],
                        "row": ids.index(a),
                        "column": ids.index(b),
                        "symmetric_cells": True,
                        "site_ids": nonself[(a, b)],
                    }
                    for a, b in sorted(nonself)
                ],
                "directed_site_evidence": "occurrences.csv",
            }
            b = e.matrix(ids, list(e.o_sites.values()))
            b = ((b + b.T) > 0).astype(np.float64)
            np.fill_diagonal(b, 0)
            matrix("adjacency.npz", b, ids, True)
            nodes = []
            for i, key in enumerate(ids):
                d = e.decl[key]["data"]
                nodes.append(
                    {
                        "ordinal": str(i),
                        "unit_id": key,
                        "alias": f"u{i:06d}",
                        "operation_kind": d["kind"],
                        "file_id": d["file"]["id"],
                        "path": e.file[d["file"]["id"]]["data"]["path"],
                        "start": str(d["span"]["start"]),
                        "end": str(d["span"]["end"]),
                        "owner_id": d["owner"]["id"],
                        "body_state": d.get("body_state", "NOT_APPLICABLE"),
                    }
                )
            with (path / "nodes.csv").open(encoding="utf-8", newline="") as stream:
                same_rows(iter(csv.DictReader(stream)), iter(nodes), "MAGNET nodes")
            sites = []
            for key, (a, target) in e.o_sites.items():
                d = e.raw.get(key)["data"]
                sites.append(
                    {
                        "site_id": key,
                        "source_unit_id": a,
                        "target_unit_id": target,
                        "edge_basis": e.call_bases[key],
                        "call_mode": e.call_modes[key],
                        "file_id": d["file"]["id"],
                        "start": str(d["span"]["start"]),
                        "end": str(d["span"]["end"]),
                    }
                )
            with (path / "occurrences.csv").open(encoding="utf-8", newline="") as stream:
                same_rows(iter(csv.DictReader(stream)), iter(sites), "MAGNET occurrences")
        if method in {"mo2om", "hierdec", "magnet", "monoembed"}:
            governed(f"{method}-input.json", "method-input", consumer(method, ids, True))
    if method == "data-centric":
        governed(
            "dcp-evidence-inventory.json",
            "dcp-inventory",
            {
                "capability": "NATIVE_ONLY_RAW_PERSISTENCE_EVIDENCE",
                "schema_carrier_present": False,
                "database_interpretation": "NOT_IMPLEMENTED",
                "supplement_mode": "DISABLED_NOT_IMPLEMENTED",
                "source_evidence_present": bool(e.files),
                "source_inventory": e.persistence_sources(),
                "raw_tag_count": len(e.tags),
                "tags": e.tags,
                "imports": e.imports,
                "lexical_persistence_candidate_tag_ids": [
                    r["id"] for r in e.tags if any(t in r["source_text"] for t in ("gorm:", "xorm:", "db:", "bun:"))
                ],
                "candidate_definition": "RAW_LITERAL_TAG_MARKERS_ONLY;NOT_TABLES_OR_COMPLETE_ORM_COVERAGE",
                "known_tables": None,
                "known_columns": None,
                "known_primary_keys": None,
                "known_foreign_keys": None,
                "table_to_file_mapping": None,
                "unknown_reason": "NO_VALIDATED_STRUCTURED_DATABASE_INTERPRETATION",
                "failed_gates": failures,
                "parser_defect": False,
                "code_candidate_unit_ids": e.files,
                "native_record_families": e.raw.universe["families"],
            },
        )
    if failures:
        governed(
            "structured-failure.json",
            "failure",
            {
                "terminal": terminal,
                "failed_gates": failures,
                "observed_evidence": "coverage-summary.json",
                "unknown_populations_are_not_zero": True,
            },
        )
    governed(
        "parser-native-mapping-ledger.json",
        "mapping",
        {
            "input_native_sha256": e.raw.inputs["native.json"]["sha256"],
            "declaration_mapping": {
                "artifact": "entity-to-unit.jsonl",
                "input_pointer_field": "pointer",
                "identity_field": "native_id",
            },
            "fact_mapping": {
                "artifact": "fact-dispositions.jsonl",
                "input_pointer_field": "pointer",
                "identity_field": "id",
                "omissions": "EVERY_NONCONTRIBUTOR_HAS_PRIMARY_REASON_AND_NATIVE_DIMENSIONS",
            },
            "lexical_mapping": {
                "artifact": "fact-dispositions.jsonl",
                "unit_field": "lexical_unit_id",
                "count_field": "token_counts",
                "column_order": "vocabulary-manifest.json:data.ordered_tokens",
                "rule": "RAW_COUNTS_THEN_DECLARED_TFIDF",
            }
            if method in NUMERIC and emitted
            else None,
            "contribution_mapping": "relation-contributions.jsonl"
            if method == "rldec" and emitted
            else "call-contributions.jsonl"
            if method in {"mo2om", "msextractor", "hierdec"} and emitted
            else "occurrences.csv"
            if method == "magnet" and emitted
            else None,
            "source_documents": source_mappings,
            "graph_mapping": graph_mapping,
            "unit_population": "entity-order-manifest.json",
        },
    )
    governed(
        "transformation-manifest.json",
        "transformation",
        {
            "settings": SETTINGS,
            "input_bindings": e.raw.inputs,
            "analysis": e.raw.analysis,
            "input_context": e.raw.input,
            "implementation_sha256": identity["sha256"],
            "native_validator": identity["validator"],
            "method_input_files": list(ARTIFACTS[method]) if emitted else [],
        },
    )
    paths = list(COMMON) + (
        list(ARTIFACTS[method])
        if emitted
        else ["structured-failure.json"] + (["dcp-evidence-inventory.json"] if method == "data-centric" else [])
    )
    governed("run-manifest.json", "run", package_manifest(subject, method, terminal, e.raw.inputs, identity, paths))
    check(
        sorted(p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()) == sorted(paths),
        "terminal membership",
    )
    return {
        "status": "INDEPENDENT_SEMANTIC_VERIFICATION_PASSED",
        "terminal": terminal,
        "observations": metrics,
        "comparisons": comparisons,
        "full_entity_and_fact_ledger_comparison": True,
        "source_documents_checked": emitted and method in {"mo2om", "monoembed", "magnet"},
        "expected_source": "INDEPENDENT_NATIVE_RECONSTRUCTION_NO_PRODUCER_COLLECTORS",
        "failed_gates": failures,
    }
