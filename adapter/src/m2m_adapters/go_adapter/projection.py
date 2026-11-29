"""Writer-side Go projections. Verification must not import this module."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Iterator
from typing import Any

import numpy as np

from ..core.relations import directed_counts
from ..core.text import build_tfidf, tokenize
from .contracts import CALLABLE, NUMERIC, OPERATIONS, require
from .intake import RawIndex


class Projection:
    def __init__(self, raw: RawIndex):
        self.raw = raw
        self.files = {r["id"]: r for r in raw.rows("file")}
        self.declarations = {r["id"]: r for r in raw.rows("declaration")}
        by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self.declarations.values():
            by_file[row["data"]["file"]["id"]].append(row)
        self.file_reasons: dict[str, list[str]] = {}
        self.file_units = []
        self.gates: list[str] = []
        if raw.analysis["semantic_status"] != "COMPLETE":
            self.gates.append("PARTIAL_CONTEXT_NOT_ADMITTED")
        for fid, row in self.files.items():
            d = row["data"]
            reasons = []
            if d["role"] == "UNKNOWN" or d["origin"] == "UNKNOWN":
                reasons.append("UNKNOWN_ROLE_OR_ORIGIN")
                if d["semantic_inclusion"] == "SELECTED" and d["path"].endswith(".go"):
                    self.gates.append("UNKNOWN_SELECTED_SCOPE")
            if d["origin"] == "GENERATED":
                reasons.append("GENERATED")
            for key, expected, prefix in (
                ("role", "PRODUCTION", "ROLE_"),
                ("membership", "ACTIVE", "MEMBERSHIP_"),
                ("semantic_inclusion", "SELECTED", "SEMANTIC_"),
                ("parse_status", "OK", "PARSE_"),
            ):
                if d[key] != expected:
                    reasons.append(prefix + d[key])
            if not d["path"].endswith(".go"):
                reasons.append("NON_GO_SOURCE")
            if not any(r["data"]["kind"] != "BLANK_BINDING" and r["data"].get("name") != "_" for r in by_file[fid]):
                reasons.append("NO_NONBLANK_DECLARATION")
            self.file_reasons[fid] = reasons
            if not reasons:
                raw.source(fid)
                self.file_units.append(fid)
        self.file_units.sort(
            key=lambda fid: (
                raw.get(self.files[fid]["data"]["package"]["id"])["data"]["module_root"].encode(),
                self.files[fid]["data"]["path"].encode(),
                fid.encode(),
            )
        )
        self.admitted = set(self.file_units)
        self.operation_units = [
            key
            for key, r in self.declarations.items()
            if r["data"]["kind"] in OPERATIONS and r["data"]["file"]["id"] in self.admitted
        ]
        self.operation_units.sort(key=lambda key: self.operation_key(key))
        self.operations = set(self.operation_units)
        self.tokens: dict[str, Counter[str]] = {fid: Counter() for fid in self.file_units}
        self.calls: list[dict[str, Any]] = []
        self.types: list[dict[str, Any]] = []
        self.op_calls: list[dict[str, Any]] = []
        self.implements: dict[tuple[str, str], dict[str, Any]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.tags = []
        self.imports = []
        for row in raw.rows("occurrence"):
            d, kind = row["data"], row["data"]["kind"]
            fid = d["file"]["id"]
            if self.lexical(row) and fid in self.admitted:
                self.tokens[fid].update(tokenize(d["source_text"], excluded_tokens=()))
            if kind == "COMMENT" and d.get("target", {}).get("scope") == "LOCAL":
                self.comments[d["target"]["id"]].append(row)
            if kind == "TAG":
                self.tags.append(
                    {
                        "id": row["id"],
                        "pointer": row["pointer"],
                        "file_id": fid,
                        "target": d["target"],
                        "source_text": d["source_text"],
                        "file_scope_reasons": self.file_reasons[fid],
                    }
                )
            if kind == "IMPORT":
                self.imports.append(
                    {
                        "id": row["id"],
                        "pointer": row["pointer"],
                        "file_id": fid,
                        "import_path": d["import_path"],
                        "target_scope": d["target"]["scope"],
                    }
                )
            if kind == "CALL":
                if not self.call_reason(row, False):
                    self.calls.append(self.call_contribution(row, False))
                if not self.call_reason(row, True):
                    self.op_calls.append(self.call_contribution(row, True))
            if kind == "TYPE_USE" and not self.type_reason(row):
                target = self.declarations[d["target"]["id"]]["data"]["file"]["id"]
                self.types.append(self.contribution(row, fid, target, "T"))
        for row in raw.rows("relation"):
            d = row["data"]
            source, target = d["source"]["id"], d["target"]["id"]
            a, b = (self.declarations[key]["data"]["file"]["id"] for key in (source, target))
            if a in self.admitted and b in self.admitted:
                pair = (source, target)
                if pair not in self.implements:
                    group = self.contribution(row, a, b, "I")
                    group["contribution_id"] = (
                        "implements-pair:" + hashlib.sha256((source + "\n" + target).encode()).hexdigest()
                    )
                    group["contributors"] = []
                    group["declaration_pair"] = list(pair)
                    self.implements[pair] = group
                self.implements[pair]["contributors"].append(
                    {
                        "id": row["id"],
                        "pointer": row["pointer"],
                        "form": d["form"],
                        "source_instance_witness": d["source_instance_witness"],
                        "target_instance_witness": d["target_instance_witness"],
                    }
                )
        self.tfidf = build_tfidf(self.file_units, {}, token_counts_by_id=self.tokens)
        self.c = directed_counts(self.file_units, [(r["source_unit_id"], r["target_unit_id"]) for r in self.calls])
        self.r = directed_counts(
            self.file_units,
            [(r["source_unit_id"], r["target_unit_id"]) for r in [*self.calls, *self.types, *self.implements.values()]],
        )

    @staticmethod
    def lexical(row: dict[str, Any]) -> bool:
        d = row["data"]
        return bool(
            d["kind"] == "COMMENT"
            or (d["kind"] == "IDENTIFIER" and d["role"] not in {"PACKAGE", "LABEL"} and d["source_text"] != "_")
        )

    def operation_key(self, key: str) -> tuple[Any, ...]:
        d = self.declarations[key]["data"]
        f = self.files[d["file"]["id"]]["data"]
        module = self.raw.get(f["package"]["id"])["data"]["module_root"]
        return (
            module.encode(),
            f["path"].encode(),
            d["span"]["start"],
            d["span"]["end"],
            d["kind"].encode(),
            key.encode(),
        )

    def owner_operation(self, row: dict[str, Any]) -> str | None:
        current = row["data"]["owner"]["id"]
        visited: set[str] = set()
        while current in self.declarations:
            require(current not in visited, "owner cycle")
            visited.add(current)
            if current in self.operations:
                return str(current)
            current = self.declarations[current]["data"]["owner"]["id"]
        return None

    def persistence_source_inventory(self) -> dict[str, Any]:
        """Literal witnesses only: no SQL parsing, ORM interpretation or execution."""
        needles = (b"CREATE TABLE", b"CREATE INDEX", b"ALTER TABLE", b"AUTOMIGRATE", b"GORM.OPEN", b"XORM.NEWENGINE")
        files = []
        for fid, row in self.files.items():
            if row["data"]["semantic_inclusion"] != "SELECTED":
                continue
            source = self.raw.source(fid)
            upper = source.upper()
            hits = []
            for needle in needles:
                cursor = 0
                while (offset := upper.find(needle, cursor)) >= 0:
                    hits.append({"marker": needle.decode(), "start": offset, "end": offset + len(needle)})
                    cursor = offset + len(needle)
            files.append(
                {
                    "file_id": fid,
                    "source_sha256": row["data"]["sha256"],
                    "bytes_inspected": len(source),
                    "file_scope_reasons": self.file_reasons[fid],
                    "literal_candidates": hits,
                }
            )
        return {
            "rule": "CASE_INSENSITIVE_LITERAL_BYTE_MATCHES;MAY_INCLUDE_COMMENTS;NOT_SCHEMA_COMPLETENESS",
            "files": files,
        }

    def call_reason(self, row: dict[str, Any], operation: bool) -> str:
        d = row["data"]
        if d["file"]["id"] not in self.admitted:
            return "SOURCE_FILE_" + self.file_reasons[d["file"]["id"]][0]
        if d["binding"]["status"] != "BOUND":
            return "BINDING_" + str(d["binding"]["status"])
        ref = d["binding"]["target"]
        if ref["scope"] != "LOCAL":
            return "TARGET_" + str(ref["scope"])
        target = self.declarations[ref["id"]]["data"]
        require(target["kind"] in CALLABLE, "wrong call target kind")
        if target["file"]["id"] not in self.admitted:
            return "TARGET_FILE_" + self.file_reasons[target["file"]["id"]][0]
        if (d["dispatch"]["kind"], d["dispatch"]["status"]) not in {
            ("DIRECT", "STATIC_DECLARATION"),
            ("INTERFACE", "UNKNOWN"),
        }:
            return "DISPATCH_NOT_ADMITTED"
        if operation and self.owner_operation(row) is None:
            return "NO_OPERATION_OWNER"
        return ""

    def type_reason(self, row: dict[str, Any]) -> str:
        d = row["data"]
        if d["file"]["id"] not in self.admitted:
            return "SOURCE_FILE_" + self.file_reasons[d["file"]["id"]][0]
        if d["type_status"] != "KNOWN":
            return "TYPE_UNAVAILABLE"
        if d["target"]["scope"] != "LOCAL":
            return "TARGET_" + str(d["target"]["scope"])
        target = self.declarations[d["target"]["id"]]["data"]["file"]["id"]
        return "" if target in self.admitted else "TARGET_FILE_" + self.file_reasons[target][0]

    @staticmethod
    def contribution(row: dict[str, Any], source: str, target: str, layer: str) -> dict[str, Any]:
        return {
            "contribution_id": row["id"],
            "source_unit_id": source,
            "target_unit_id": target,
            "layer": layer,
            "weight": 1,
            "contributors": [{"id": row["id"], "pointer": row["pointer"]}],
        }

    def call_contribution(self, row: dict[str, Any], operation: bool) -> dict[str, Any]:
        d = row["data"]
        target = d["binding"]["target"]["id"]
        source = self.owner_operation(row) if operation else d["file"]["id"]
        if not operation:
            target = self.declarations[target]["data"]["file"]["id"]
        result = self.contribution(row, str(source), target, "C")
        result.update(
            edge_basis=d["dispatch"]["kind"] + "_DECLARATION",
            call_mode=d["call_mode"],
            file_id=d["file"]["id"],
            start=d["span"]["start"],
            end=d["span"]["end"],
        )
        return result

    def ids(self, method: str) -> list[str]:
        return self.operation_units if method == "magnet" else self.file_units

    def failures(self, method: str) -> list[str]:
        failures = list(dict.fromkeys(self.gates))
        if not self.ids(method):
            failures.append("EMPTY_REQUIRED_UNIT_POPULATION")
        if method in NUMERIC and not self.tfidf.vocabulary:
            failures.append("EMPTY_REQUIRED_VOCABULARY")
        if method == "data-centric":
            failures.extend(
                [
                    "NO_STRUCTURED_DATABASE_CARRIER",
                    "NO_VALIDATED_TABLE_TO_FILE_MAPPING",
                    "NATIVE_ONLY_INTERPRETATION_BOUNDARY",
                ]
            )
        return failures

    def file_documents(self) -> Iterator[dict[str, Any]]:
        for ordinal, fid in enumerate(self.file_units):
            d = self.files[fid]["data"]
            content = self.raw.source(fid)
            yield {
                "unit_id": fid,
                "ordinal": ordinal,
                "entity_kind": "GO_SOURCE_FILE",
                "language": "go",
                "source_file_id": fid,
                "source_path": d["path"],
                "source_sha256": d["sha256"],
                "source_byte_length": len(content),
                "content": content.decode("utf-8"),
                "content_sha256": d["sha256"],
            }

    def operation_documents(self) -> Iterator[dict[str, Any]]:
        for ordinal, identifier in enumerate(self.operation_units):
            row = self.declarations[identifier]
            d = row["data"]
            fid, start, end = d["file"]["id"], d["span"]["start"], d["span"]["end"]
            source = self.raw.source(fid)
            segments = []
            output = b""
            comments = sorted(self.comments[identifier], key=lambda r: (r["data"]["span"]["start"], r["id"].encode()))
            for comment in comments:
                span = comment["data"]["span"]
                if start <= span["start"] and span["end"] <= end:
                    continue
                require(span["end"] <= start or span["start"] >= end, "partly overlapping attached comment")
                piece = source[span["start"] : span["end"]]
                segments.append(
                    {
                        "role": "ATTACHED_COMMENT",
                        "id": comment["id"],
                        "pointer": comment["pointer"],
                        "span": span,
                        "content": piece.decode("utf-8"),
                        "sha256": hashlib.sha256(piece).hexdigest(),
                        "output_start": len(output),
                        "output_end": len(output) + len(piece),
                    }
                )
                output += piece + b"\n"
            piece = source[start:end]
            segments.append(
                {
                    "role": "PRIMARY",
                    "id": identifier,
                    "pointer": row["pointer"],
                    "span": d["span"],
                    "content": piece.decode("utf-8"),
                    "sha256": hashlib.sha256(piece).hexdigest(),
                    "output_start": len(output),
                    "output_end": len(output) + len(piece),
                }
            )
            output += piece
            overlaps = []
            for other in self.operation_units:
                if other == identifier:
                    continue
                od = self.declarations[other]["data"]
                if od["file"]["id"] == fid:
                    a, b = max(start, od["span"]["start"]), min(end, od["span"]["end"])
                    if a < b:
                        overlaps.append({"unit_id": other, "start": a, "end": b, "bytes": b - a})
            yield {
                "unit_id": identifier,
                "ordinal": ordinal,
                "operation_kind": d["kind"],
                "source_file_id": fid,
                "source_sha256": self.files[fid]["data"]["sha256"],
                "segments": segments,
                "separator": "ONE_LF_AFTER_EACH_OUTSIDE_COMMENT",
                "content": output.decode("utf-8"),
                "content_sha256": hashlib.sha256(output).hexdigest(),
                "primary_overlaps": overlaps,
            }

    def adjacency(self) -> Any:
        order = {identifier: i for i, identifier in enumerate(self.operation_units)}
        result = np.zeros((len(order), len(order)), dtype=np.float64)
        for row in self.op_calls:
            a, b = order[row["source_unit_id"]], order[row["target_unit_id"]]
            if a != b:
                result[a, b] = result[b, a] = 1
        return result

    def fact_rows(self, method: str, emitted: bool) -> Iterator[dict[str, Any]]:
        for row in self.raw.rows():
            if row["family"] not in {"occurrence", "relation", "diagnostic"}:
                continue
            d, family = row["data"], row["family"]
            kind = d.get("kind", "DIAGNOSTIC")
            reason, contribution, tokens = "CONTEXT_ONLY", None, None
            dimensions: dict[str, Any] = {}
            if family == "occurrence":
                fid = d["file"]["id"]
                dimensions = {"file_id": fid, "file_scope_reasons": self.file_reasons[fid]}
                if kind == "CALL":
                    dimensions.update(
                        binding=d["binding"]["status"],
                        target_scope=d["binding"]["target"]["scope"],
                        dispatch=d["dispatch"],
                        call_mode=d["call_mode"],
                    )
                    if method not in {"data-centric", "monoembed"}:
                        reason = self.call_reason(row, method == "magnet")
                        if not reason:
                            contribution = self.call_contribution(row, method == "magnet")
                elif kind == "TYPE_USE" and method == "rldec":
                    reason = self.type_reason(row)
                    if not reason:
                        contribution = self.contribution(
                            row, fid, self.declarations[d["target"]["id"]]["data"]["file"]["id"], "T"
                        )
                elif self.lexical(row) and method in NUMERIC:
                    reason = "" if fid in self.admitted else "SOURCE_FILE_" + self.file_reasons[fid][0]
                    if not reason:
                        tokens = dict(Counter(tokenize(d["source_text"], excluded_tokens=())))
                elif kind in {"CONVERSION", "UNCLASSIFIED_APPLICATION"}:
                    reason = kind
            elif family == "relation" and method == "rldec":
                pair = (d["source"]["id"], d["target"]["id"])
                contribution = self.implements.get(pair)
                reason = "" if contribution else "IMPLEMENTS_ENDPOINT_EXCLUDED"
            status = (
                "CONTRIBUTED"
                if not reason
                else "CONTEXT_ONLY"
                if reason == "CONTEXT_ONLY"
                else (
                    "UNAVAILABLE_OR_UNRESOLVED"
                    if reason
                    in {
                        "BINDING_DYNAMIC",
                        "BINDING_UNRESOLVED",
                        "TYPE_UNAVAILABLE",
                        "UNCLASSIFIED_APPLICATION",
                        "NO_OPERATION_OWNER",
                    }
                    else "EXPLICITLY_EXCLUDED"
                )
            )
            yield {
                "id": row["id"],
                "pointer": row["pointer"],
                "family": family,
                "kind": kind,
                "disposition": status,
                "reason": reason or "DECLARED_CONTRIBUTION",
                "dimensions": dimensions,
                "contribution_id": contribution["contribution_id"] if contribution else None,
                "lexical_unit_id": d.get("file", {}).get("id") if tokens is not None else None,
                "token_counts": tokens,
                "population_role": "EMITTED" if emitted else "CANDIDATE_NOT_EMITTED",
            }
