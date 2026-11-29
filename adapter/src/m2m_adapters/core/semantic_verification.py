"""Independent, method-aware verification for current scientific run packages.

The ordinary replay verifier proves that an Adapter is deterministic.  This
module has a deliberately different trust boundary: it reads the authenticated
Parser export and the published artifacts, reconstructs their logical meaning,
and never imports an Adapter implementation or its relation/text helpers.
"""

from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import json
import re
import shutil
import tempfile
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, cast

import numpy as np
import numpy.typing as npt

from .stopwords import stopword_bytes
from .contracts import ParserPackageError
from .custody import ExportContext
from .indexes import SubjectIndex
from .profile import (
    DCP_EVIDENCE_CONTRACT,
    SCIENTIFIC_PROFILE_ID,
    SOURCE_TRANSFORMATION_CONTRACT,
)
from .serialization import read_parquet_matrix

_EMITTED = "EMITTED_EXPLICIT_ADAPTED_INPUT"
_INVALID = "INVALID_PARSER_PACKAGE"
_UNSUPPORTED = "UNSUPPORTED_MANDATORY_EVIDENCE"
_NON_BIJECTIVE = "NON_BIJECTIVE_ENTITY_MAPPING"
_MAX_ORDINAL = 2**63 - 1
_METHOD_CALL = "METHOD_CALL"
_INVOCATION_KINDS = frozenset(
    {
        "METHOD_CALL",
        "CONSTRUCTOR_CALL",
        "METHOD_INVOCATION",
        "CONSTRUCTOR_INVOCATION",
        "EXPLICIT_CONSTRUCTOR_INVOCATION",
        "ENUM_CONSTANT_CONSTRUCTION",
    }
)
_STRUCTURAL_KINDS = frozenset(
    {
        "EXTENDS",
        "IMPLEMENTS",
        "FIELD_TYPE",
        "PARAMETER_TYPE",
        "RETURN_TYPE",
        "NESTED_TYPE",
        "GENERAL_TYPE_REFERENCE",
    }
)
_JAVA_KEYWORDS = frozenset(
    re.findall(
        r"\S+",
        "_ abstract assert boolean break byte case catch char class const continue default do double else enum "
        "exports extends false final finally float for goto if implements import instanceof int interface long module "
        "native new non null open opens package permits private protected provides public record requires return sealed "
        "short static strictfp super switch synchronized this throw throws to transient transitive true try uses var void "
        "volatile while with yield",
    )
)
_JPA_DESCRIPTORS = {
    kind: frozenset({f"javax.persistence.{kind}", f"jakarta.persistence.{kind}"})
    for kind in ("Entity", "Table", "Column", "Id", "JoinColumn")
}
_RESOLVED_ANNOTATION_STATES = frozenset({"RESOLVED_EXTERNAL", "RESOLVED_LOCAL"})
_PACKAGE_RE = re.compile(
    r"^[\t ]*package[\t ]+(?P<name>[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*)"
    r"[\t ]*;[\t ]*(?://[^\r\n]*)?(?:\r\n|\n|\r)?$"
)
_JAVA_RESERVED_IDENTIFIERS = frozenset(
    re.findall(
        r"\S+",
        "_ abstract assert boolean break byte case catch char class const continue default do double else enum extends "
        "false final finally float for goto if implements import instanceof int interface long native new null package "
        "private protected public return short static strictfp super switch synchronized this throw throws transient true "
        "try void volatile while",
    )
)
_NPZ_MEMBER = "adjacency.npy"


class SemanticVerificationError(ValueError):
    """Raised when a published claim contradicts the authenticated Parser input."""


class _InvalidParserEvidence(SemanticVerificationError):
    def __init__(self, message: str, *, fact_id: str | None = None, diagnostic: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.fact_id = fact_id
        self.diagnostic = diagnostic or {"message": message}


def _fail(message: str) -> NoReturn:
    raise SemanticVerificationError(message)


def _require(condition: object, message: str) -> None:
    if not condition:
        _fail(message)


def _utf8(value: str) -> bytes:
    return value.encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stable_id(prefix: str, *parts: object) -> str:
    body = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return f"{prefix}:{hashlib.sha256(body).hexdigest()}"


def _payload_id(prefix: str, payload: Mapping[str, Any]) -> str:
    # Reimplemented here so payload identities are not accepted merely because
    # the publication helper that created them accepts them.
    encoded = (
        json.dumps(payload, allow_nan=False, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        + b"\n"
    )
    return f"{prefix}:{hashlib.sha256(encoded).hexdigest()}"


def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> NoReturn:
    _fail(f"non-finite JSON number is prohibited: {value}")


def _artifact(root: Path, relative: str, *, required: bool = True) -> Path:
    posix = PurePosixPath(relative)
    if posix.is_absolute() or not posix.parts or any(part in {"", ".", ".."} for part in posix.parts):
        _fail(f"unsafe artifact path: {relative!r}")
    path = root.joinpath(*posix.parts)
    try:
        path.resolve(strict=required).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        if required:
            raise SemanticVerificationError(f"missing or escaping artifact: {relative}") from exc
    if required and (not path.is_file() or path.is_symlink()):
        _fail(f"artifact must be a regular non-linked file: {relative}")
    return path


def _load_json(root: Path, relative: str) -> Any:
    raw = _artifact(root, relative).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        _fail(f"JSON artifact contains a UTF-8 BOM: {relative}")
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_strict_pairs,
            parse_constant=_invalid_constant,
        )
    except SemanticVerificationError:
        raise
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise SemanticVerificationError(f"invalid UTF-8 JSON artifact: {relative}") from exc


def _load_object(root: Path, relative: str) -> dict[str, Any]:
    value = _load_json(root, relative)
    if not isinstance(value, dict):
        _fail(f"artifact root must be an object: {relative}")
    return cast(dict[str, Any], value)


def _load_array(root: Path, relative: str) -> list[Any]:
    value = _load_json(root, relative)
    if not isinstance(value, list):
        _fail(f"artifact root must be an array: {relative}")
    return value


def _load_jsonl(root: Path, relative: str) -> list[dict[str, Any]]:
    path = _artifact(root, relative)
    raw = path.read_bytes()
    if not raw.endswith(b"\n") or raw.endswith(b"\n\n"):
        _fail(f"JSONL does not have exactly one final LF: {relative}")
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(
                line.decode("utf-8"),
                object_pairs_hook=_strict_pairs,
                parse_constant=_invalid_constant,
            )
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise SemanticVerificationError(f"invalid JSONL record {relative}:{line_number}") from exc
        if not isinstance(row, dict):
            _fail(f"JSONL record must be an object: {relative}:{line_number}")
        rows.append(row)
    return rows


def _load_csv(root: Path, relative: str, header: Sequence[str]) -> list[dict[str, str]]:
    path = _artifact(root, relative)
    with path.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(header):
            _fail(f"{relative} header does not match its semantic contract")
        rows = [dict(row) for row in reader]
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        _fail(f"{relative} contains a malformed CSV row")
    return rows


def _as_mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        _fail(f"{label} must be an object")
    return cast(Mapping[str, Any], value)


def _string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        _fail(f"{label} must be a non-empty string")
    return value


def _optional_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _span_start(value: object) -> int:
    if isinstance(value, Mapping):
        candidate = value.get("start_utf8_byte")
        if isinstance(candidate, int) and not isinstance(candidate, bool):
            return candidate
    return _MAX_ORDINAL


def _unique_by(rows: Iterable[Mapping[str, Any]], field: str, label: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for raw in rows:
        key = _string(raw.get(field), f"{label}.{field}")
        if key in result:
            _fail(f"duplicate {label} identity: {key}")
        result[key] = dict(raw)
    return result


@dataclass(frozen=True)
class _Entity:
    canonical_id: str
    kind: str
    semantic_key: str
    simple_name: str
    qualified_name: str | None
    signature: str | None
    native_alias: str
    file_id: str
    path: str
    span: dict[str, Any]
    exact_source_slice: str
    owner_id: str | None
    origin: str
    implicit: bool
    declaration_kind: str | None
    nesting_kind: str | None
    executable_kind: str | None
    source_order_ordinal: int | None
    source_pointer: str

    @property
    def start_utf8_byte(self) -> int:
        return _span_start(self.span)

    @property
    def entity_kind(self) -> str:
        return self.kind


@dataclass(frozen=True)
class _Call:
    relation_id: str
    site_id: str
    detail_id: str
    source_id: str
    target_id: str
    source_type_id: str
    target_type_id: str
    carrier_kind: str
    kind: str
    parser_fact_ids: tuple[str, ...]
    span: dict[str, Any]


@dataclass(frozen=True)
class _Structural:
    fact_id: str
    source_type_id: str
    target_type_id: str
    kind: str
    status: str
    span: dict[str, Any]


class _Oracle:
    """Lazily indexed raw Parser facts with no Adapter transformation imports."""

    def __init__(self, index: SubjectIndex) -> None:
        self.index = index
        self._families: dict[str, Sequence[dict[str, Any]]] = {}
        self._extensions: dict[str, list[dict[str, Any]]] = {}
        self._extension_payloads: Sequence[dict[str, Any]] | None = None
        self._selected_storage = "selected_parser_identity" in index.contract.manifest
        self._spools: list[Any] = []
        self._records: dict[str, list[_Entity]] = {}
        self._entity_by_id: dict[str, dict[str, Any]] | None = None
        self._declaration_by_id: dict[str, dict[str, Any]] | None = None
        self._detail_by_kind: dict[str, dict[str, dict[str, Any]]] = {}
        self._file_by_id: dict[str, dict[str, Any]] | None = None
        self.invalid_evidence: _InvalidParserEvidence | None = None
        self.requirement_observations: dict[str, Any] = {}

    def family(self, name: str) -> Sequence[dict[str, Any]]:
        if name not in self._families:
            if self._selected_storage and name == "source_files":
                self._families[name] = self._spooled(name, "canonical")
                return self._families[name]
            rows: list[dict[str, Any]] = []
            for raw in self.index.iter_family(name):
                if not isinstance(raw, Mapping):
                    _fail(f"Parser family {name} contains a non-object")
                rows.append(dict(raw))
            self._families[name] = rows
        return self._families[name]

    def extension(self, name: str) -> list[dict[str, Any]]:
        if name not in self._extensions:
            rows: list[dict[str, Any]] = []
            for raw in self.index.iter_extension_family(name):
                if not isinstance(raw, Mapping):
                    _fail(f"Parser extension family {name} contains a non-object")
                rows.append(dict(raw))
            self._extensions[name] = rows
        return self._extensions[name]

    def _spooled(self, family: str, document: str) -> Sequence[dict[str, Any]]:
        from .neutral_families import _NeutralFamilyCatalog

        spool = _NeutralFamilyCatalog(
            self.index.contract,
            frozenset({family}),
            "INDEPENDENT_SELECTED_VERIFIER",
            {"document": document},
            document=document,
            indexed=True,
        )
        self._spools.append(spool)
        return spool.sequence(family)

    def close(self) -> None:
        for spool in self._spools:
            spool.close()
        self._spools.clear()

    def extension_payloads(self) -> Sequence[dict[str, Any]]:
        if self._extension_payloads is None:
            self._extension_payloads = (
                self._spooled("extensions", "extension")
                if self._selected_storage
                else [dict(row) for row in self.index.iter_extension_payloads()]
            )
        return self._extension_payloads

    def entity_rows(self) -> dict[str, dict[str, Any]]:
        if self._entity_by_id is None:
            self._entity_by_id = _unique_by(self.family("entities"), "id", "canonical entity")
        return self._entity_by_id

    def file_rows(self) -> dict[str, dict[str, Any]]:
        if self._file_by_id is None:
            rows = self.family("source_files")
            self._file_by_id = _unique_by(
                (
                    {k: v for k, v in row.items() if k not in {"original_content_base64", "canonical_utf8_text"}}
                    for row in rows
                )
                if self._selected_storage
                else rows,
                "id",
                "source file",
            )
        return self._file_by_id

    def declaration_rows(self) -> dict[str, dict[str, Any]]:
        if self._declaration_by_id is None:
            rows: dict[str, dict[str, Any]] = {}
            if "selected_parser_identity" in self.index.contract.manifest:
                for wrapper in self.extension_payloads():
                    if wrapper.get("namespace") != "org.mono2micro.java.staticsemantics":
                        continue
                    for raw in wrapper["payload"]["declarations"]:
                        identifier = _string(raw.get("id"), "extension declaration identity")
                        if identifier in rows or identifier in self.entity_rows():
                            _fail("duplicate extension declaration identity")
                        rows[identifier] = {
                            "kind": raw["kind"],
                            "owner_id": raw.get("owner_id"),
                            "file_id": wrapper["payload"]["source_file_id"],
                        }
            self._declaration_by_id = rows
        return self._declaration_by_id

    def details(self, kind: str) -> dict[str, dict[str, Any]]:
        family = {"TYPE": "java_types", "EXECUTABLE": "executables", "FIELD": "fields"}[kind]
        if kind not in self._detail_by_kind:
            self._detail_by_kind[kind] = _unique_by(self.family(family), "entity_id", family)
        return self._detail_by_kind[kind]

    def _admitted(self, raw: Mapping[str, Any]) -> bool:
        file_id = raw.get("file_id")
        file_row = self.file_rows().get(str(file_id))
        return bool(
            raw.get("inclusion_state") == "INCLUDED"
            and file_row is not None
            and file_row.get("inclusion_state") == "INCLUDED"
            and file_row.get("source_set_role") == "PRODUCTION"
        )

    def entities(self, kind: str) -> list[_Entity]:
        if kind in self._records:
            return list(self._records[kind])
        details = self.details(kind)
        source_ordinals = {str(row.get("id")): ordinal for ordinal, row in enumerate(self.family("entities"))}
        records: list[_Entity] = []
        for canonical_id, detail in details.items():
            raw = self.entity_rows().get(canonical_id)
            if raw is None or raw.get("kind") != kind:
                _fail(f"{kind} detail refers to an absent or wrong-kind entity: {canonical_id}")
            if not self._admitted(raw):
                continue
            file_id = _string(raw.get("file_id"), f"entity {canonical_id} file_id")
            file_row = self.file_rows()[file_id]
            raw_span = raw.get("span")
            fallback_span = detail.get("declaration_span")
            span = (
                dict(raw_span)
                if isinstance(raw_span, Mapping)
                else dict(fallback_span)
                if isinstance(fallback_span, Mapping)
                else {}
            )
            raw_slice = raw.get("exact_source_slice")
            detail_slice = detail.get("exact_source_slice")
            exact_slice = (
                raw_slice if isinstance(raw_slice, str) else detail_slice if isinstance(detail_slice, str) else ""
            )
            qualified_name = _optional_string(raw.get("qualified_name"))
            signature = _optional_string(raw.get("signature")) or _optional_string(detail.get("declaration_signature"))
            simple_name = _string(raw.get("name"), f"entity {canonical_id} name")
            owner = _optional_string(detail.get("owner_type_id")) or _optional_string(raw.get("owner_id"))
            source_order = detail.get("source_order_ordinal")
            if isinstance(source_order, bool) or not isinstance(source_order, int):
                source_order = None
            records.append(
                _Entity(
                    canonical_id=canonical_id,
                    kind=kind,
                    semantic_key=_string(raw.get("semantic_key"), f"entity {canonical_id} semantic_key"),
                    simple_name=simple_name,
                    qualified_name=qualified_name,
                    signature=signature,
                    native_alias=qualified_name or signature or simple_name,
                    file_id=file_id,
                    path=_string(file_row.get("path"), f"file {file_id} path"),
                    span=span,
                    exact_source_slice=exact_slice,
                    owner_id=owner,
                    origin=str(raw.get("origin", "")),
                    implicit=bool(detail.get("implicit", False)),
                    declaration_kind=_optional_string(detail.get("declaration_kind")),
                    nesting_kind=_optional_string(detail.get("nesting_kind")),
                    executable_kind=_optional_string(detail.get("executable_kind")),
                    source_order_ordinal=source_order,
                    source_pointer=f"/entities/{source_ordinals[canonical_id]}",
                )
            )
        records.sort(
            key=lambda row: (_utf8(row.path), row.start_utf8_byte, _utf8(row.semantic_key), _utf8(row.canonical_id))
        )
        self._records[kind] = records
        return list(records)

    def owner_type_id(self, entity_id: str) -> str | None:
        current = entity_id
        seen: set[str] = set()
        while current not in seen:
            seen.add(current)
            raw = self.entity_rows().get(current)
            if raw is None:
                raw = self.declaration_rows().get(current)
                if raw is None:
                    return None
                owner_id = raw.get("owner_id")
                if owner_id is None and raw["kind"] in {"PACKAGE", "TYPE_DETAIL"}:
                    return None
                parent = self.entity_rows().get(str(owner_id)) or self.declaration_rows().get(str(owner_id))
                legal = {
                    "TYPE_DETAIL": ("TYPE", "EXECUTABLE"),
                    "EXECUTABLE_DETAIL": ("TYPE",),
                    "FIELD_DETAIL": ("TYPE",),
                    "RECORD_COMPONENT": ("TYPE",),
                    "PARAMETER": ("EXECUTABLE",),
                    "INITIALIZER": ("EXECUTABLE",),
                    "LOCAL": ("EXECUTABLE",),
                }
                if (
                    parent is None
                    or parent.get("file_id") != raw["file_id"]
                    or (
                        parent.get("kind") == "PACKAGE"
                        if raw["kind"] == "TYPE_USE"
                        else parent.get("kind") not in legal.get(raw["kind"], ())
                    )
                ):
                    raise _InvalidParserEvidence("extension declaration owner kind/source binding is invalid")
            if raw.get("kind") == "TYPE":
                return current
            detail: Mapping[str, Any] | None = None
            for kind in ("EXECUTABLE", "FIELD"):
                candidate = self.details(kind).get(current)
                if candidate is not None:
                    detail = candidate
                    break
            owner = detail.get("owner_type_id") if detail is not None else raw.get("owner_id")
            if not isinstance(owner, str) or not owner:
                owner = raw.get("owner_id")
            if not isinstance(owner, str) or not owner:
                return None
            current = owner
        _fail(f"cyclic canonical ownership at {entity_id}")

    def resolve_pointer(self, pointer: str) -> Any:
        if not pointer.startswith("/"):
            _fail(f"Parser source pointer is not an RFC-6901 pointer: {pointer!r}")
        tokens = [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]
        if not tokens or not tokens[0]:
            _fail(f"Parser source pointer has no family: {pointer!r}")
        current: Any = self.extension_payloads() if tokens[0] == "extensions" else self.family(tokens[0])
        for token in tokens[1:]:
            if isinstance(current, Sequence) and not isinstance(current, (str, bytes)):
                if not token.isdigit() or int(token) >= len(current):
                    _fail(f"Parser source pointer is out of range: {pointer!r}")
                current = current[int(token)]
            elif isinstance(current, Mapping):
                if token not in current:
                    _fail(f"Parser source pointer key is absent: {pointer!r}")
                current = current[token]
            else:
                _fail(f"Parser source pointer traverses a scalar: {pointer!r}")
        return current


def _fact_key(row: Mapping[str, Any]) -> tuple[bytes, int, int, bytes, bytes]:
    span = row.get("span")
    span_map = span if isinstance(span, Mapping) else {}
    file_id = row.get("file_id", span_map.get("file_id", ""))
    start = span_map.get("start_utf8_byte", -1)
    end = span_map.get("end_utf8_byte", -1)
    identity = next(
        (
            row.get(name)
            for name in ("id", "entity_id", "canonical_id", "semantic_key")
            if isinstance(row.get(name), str)
        ),
        "",
    )
    text = next(
        (row.get(name) for name in ("exact_source_slice", "raw_text", "name") if isinstance(row.get(name), str)), ""
    )
    return (
        _utf8(str(file_id)),
        int(start) if isinstance(start, int) and not isinstance(start, bool) else -1,
        int(end) if isinstance(end, int) and not isinstance(end, bool) else -1,
        _utf8(str(identity)),
        _utf8(str(text)),
    )


def _invalid_endpoint(
    oracle: _Oracle, fact_id: str, endpoint_id: object, expected_kind: str | None
) -> _InvalidParserEvidence:
    observed = oracle.entity_rows().get(str(endpoint_id)) or (
        oracle.declaration_rows().get(str(endpoint_id)) if expected_kind is None else None
    )
    message = (
        f"consumed RESOLVED_LOCAL fact {fact_id!r} lacks a canonical {expected_kind or 'source'} endpoint"
        if not isinstance(endpoint_id, str) or not endpoint_id
        else f"consumed RESOLVED_LOCAL fact {fact_id!r} references absent canonical endpoint {endpoint_id}"
        if observed is None
        else f"consumed RESOLVED_LOCAL fact {fact_id!r} endpoint {endpoint_id} has kind {observed.get('kind')!r}, expected {expected_kind!r}"
    )
    pointer: str | None = None
    fact: Mapping[str, Any] = {}
    for family in ("relations", "invocation_sites"):
        for ordinal, row in enumerate(oracle.family(family)):
            if row.get("id") == fact_id:
                pointer, fact = f"/{family}/{ordinal}", row
    for extension_ordinal, extension in enumerate(oracle.extension_payloads()):
        for ordinal, row in enumerate(extension.get("payload", {}).get("structural_relations", [])):
            if row.get("id") == fact_id:
                pointer, fact = f"/extensions/{extension_ordinal}/payload/structural_relations/{ordinal}", row
    source_id = fact.get("source_declaration_id", fact.get("source_id", fact.get("caller_id")))
    resolution = fact.get("declared_target") or {}
    target = resolution.get("target") or {}
    target_id = fact.get("resolved_target", target.get("stable_id"))
    source_raw = oracle.entity_rows().get(str(source_id), {})
    span = fact.get("span")
    file_id = fact.get("file_id", (span or {}).get("file_id", source_raw.get("file_id")))
    source_file = oracle.file_rows().get(str(file_id), {}).get("path")
    is_extension = bool(pointer and pointer.startswith("/extensions/"))
    contract = oracle.index.contract
    source_document = contract.extension_path if is_extension else contract.canonical_path
    reason = (
        "CANONICAL_ENDPOINT_MISSING_ID"
        if not isinstance(endpoint_id, str) or not endpoint_id
        else "CANONICAL_ENDPOINT_ABSENT"
        if observed is None
        else "CANONICAL_ENDPOINT_WRONG_KIND"
    )
    error = _InvalidParserEvidence(
        message,
        fact_id=fact_id,
        diagnostic={
            "code": reason,
            "reason_code": reason,
            "source_id": source_id,
            "target_id": target_id,
            "source_file": source_file,
            "source_document": source_document.relative_to(contract.root).as_posix(),
            "parser_family": "java_extension.structural_relations" if is_extension else (pointer or "").split("/")[1],
            "fact_id": fact_id,
            "fact_kind": fact.get("kind"),
            "source_pointer": pointer,
            "resolution_status": "RESOLVED_LOCAL",
            "endpoint_id": endpoint_id,
            "expected_kind": expected_kind,
            "observed_kind": observed.get("kind") if observed is not None else None,
            "source_span": fact.get("span"),
            "message": message,
        },
    )
    oracle.invalid_evidence = error
    return error


def _calls(oracle: _Oracle) -> tuple[list[_Call], list[dict[str, Any]]]:
    sites = _unique_by(oracle.family("invocation_sites"), "id", "invocation site")
    details: dict[str, dict[str, Any]] = {}
    for raw_detail in oracle.extension("invocation_details"):
        site_id = _string(raw_detail.get("base_invocation_site_id"), "invocation detail base site")
        if site_id in details:
            _fail(f"duplicate invocation detail for site {site_id}")
        details[site_id] = raw_detail
    if set(sites) != set(details):
        _fail("Parser invocation site/detail coverage is not exact")
    for site_id, vocabulary_site in sites.items():
        resolution = vocabulary_site.get("declared_target")
        if not isinstance(resolution, Mapping):
            raise _InvalidParserEvidence(f"invocation site lacks declared_target resolution: {site_id}")
        if resolution.get("status") not in {
            "RESOLVED_LOCAL",
            "RESOLVED_PROJECT_EXCLUDED",
            "RESOLVED_EXTERNAL",
            "RECOVERED_PARTIAL",
            "AMBIGUOUS",
            "UNRESOLVED",
            "NOT_ATTEMPTED",
            "NOT_APPLICABLE",
            "EXCLUDED",
            "FAILED",
        }:
            raise _InvalidParserEvidence(f"unknown invocation resolution status: {resolution.get('status')!r}")
        if vocabulary_site.get("kind") not in {"METHOD_CALL", "CONSTRUCTOR_CALL", "METHOD_REFERENCE"}:
            raise _InvalidParserEvidence(
                f"unknown pinned Parser invocation kind for {site_id}: {vocabulary_site.get('kind')!r}"
            )
        exact_kind = details[site_id].get("exact_kind")
        if exact_kind not in {
            "METHOD_INVOCATION",
            "CONSTRUCTOR_INVOCATION",
            "EXPLICIT_CONSTRUCTOR_INVOCATION",
            "METHOD_REFERENCE",
            "CONSTRUCTOR_REFERENCE",
            "ENUM_CONSTANT_CONSTRUCTION",
        }:
            raise _InvalidParserEvidence(f"unknown pinned Parser invocation exact_kind for {site_id}: {exact_kind!r}")
        carrier_pairs = {
            ("METHOD_CALL", "METHOD_INVOCATION"),
            ("CONSTRUCTOR_CALL", "CONSTRUCTOR_INVOCATION"),
            ("CONSTRUCTOR_CALL", "EXPLICIT_CONSTRUCTOR_INVOCATION"),
            ("CONSTRUCTOR_CALL", "ENUM_CONSTANT_CONSTRUCTION"),
            ("METHOD_REFERENCE", "METHOD_REFERENCE"),
            ("METHOD_REFERENCE", "CONSTRUCTOR_REFERENCE"),
        }
        if (vocabulary_site.get("kind"), exact_kind) not in carrier_pairs:
            raise _InvalidParserEvidence(
                f"contradictory pinned Parser invocation carrier/exact-kind pair for {site_id}: "
                f"{vocabulary_site.get('kind')!r}/{exact_kind!r}"
            )
    relations = _unique_by(oracle.family("relations"), "id", "relation")
    admitted_exec = {row.canonical_id for row in oracle.entities("EXECUTABLE")}
    admitted_types = {row.canonical_id for row in oracle.entities("TYPE")}
    occurrences: list[_Call] = []
    for relation_id, relation in relations.items():
        if relation.get("kind") != "INVOKES_DECLARED":
            continue
        site_id = _string(relation.get("site_id"), f"relation {relation_id} site_id")
        site = sites.get(site_id)
        detail = details.get(site_id)
        if site is None or detail is None:
            raise _InvalidParserEvidence("local invocation relation/site/detail join failed", fact_id=relation_id)
        source_id = relation.get("source_id")
        if not isinstance(source_id, str) or not source_id:
            raise _invalid_endpoint(oracle, relation_id, source_id, "EXECUTABLE")
        if site.get("caller_id") != source_id:
            raise _InvalidParserEvidence(
                "local invocation relation caller disagrees with its site", fact_id=relation_id
            )
        resolution = _as_mapping(relation.get("declared_target"), f"relation {relation_id} target")
        status = _string(resolution.get("status"), f"relation {relation_id} resolution status")
        if status != "RESOLVED_LOCAL":
            continue
        target = _as_mapping(resolution.get("target"), f"relation {relation_id} local target")
        reference = _as_mapping(relation.get("target_reference"), f"relation {relation_id} target reference")
        target_id = target.get("stable_id")
        if reference.get("stable_id") != target_id:
            raise _InvalidParserEvidence("local relation target references disagree", fact_id=relation_id)
        if not isinstance(target_id, str) or not target_id:
            raise _invalid_endpoint(oracle, relation_id, target_id, "EXECUTABLE")
        source_raw = oracle.entity_rows().get(source_id)
        target_raw = oracle.entity_rows().get(target_id)
        if source_raw is None or source_raw.get("kind") != "EXECUTABLE":
            raise _invalid_endpoint(oracle, relation_id, source_id, "EXECUTABLE")
        if target_raw is None or target_raw.get("kind") != "EXECUTABLE":
            raise _invalid_endpoint(oracle, relation_id, target_id, "EXECUTABLE")
        if source_id not in admitted_exec or target_id not in admitted_exec:
            continue
        source_type = oracle.owner_type_id(source_id)
        target_type = oracle.owner_type_id(target_id)
        if source_type not in admitted_types or target_type not in admitted_types:
            raise _InvalidParserEvidence("local invocation endpoint lacks an admitted TYPE owner", fact_id=relation_id)
        detail_id = _string(detail.get("id"), f"invocation detail for {site_id} id")
        exact_kind = _optional_string(detail.get("exact_kind")) or _string(site.get("kind"), f"site {site_id} kind")
        span = dict(site["span"]) if isinstance(site.get("span"), Mapping) else {}
        # This order is part of the mapping contract.  In particular it is not
        # a set: relation, site, and detail are three distinct provenance
        # layers even when a hostile package tries to reuse an identity.
        fact_ids = (relation_id, site_id, detail_id)
        occurrences.append(
            _Call(
                relation_id=relation_id,
                site_id=site_id,
                detail_id=detail_id,
                source_id=source_id,
                target_id=target_id,
                source_type_id=source_type,
                target_type_id=target_type,
                carrier_kind=_string(site.get("kind"), f"site {site_id} kind"),
                kind=exact_kind,
                parser_fact_ids=fact_ids,
                span=span,
            )
        )
    occurrences.sort(
        key=lambda row: (
            _utf8(row.source_id),
            _utf8(row.target_id),
            _utf8(row.kind),
            tuple(_utf8(value) for value in row.parser_fact_ids),
            _utf8(str(row.span.get("file_id", ""))),
            int(row.span.get("start_utf8_byte", -1)),
        )
    )
    carrier_rows: list[dict[str, Any]] = []
    for site_id, site in sorted(sites.items(), key=lambda item: _utf8(item[0])):
        resolution = _as_mapping(site.get("declared_target"), f"site {site_id} declared_target")
        carrier_rows.append(
            {
                "id": site_id,
                "carrier_kind": site.get("kind"),
                "kind": details[site_id].get("exact_kind", site.get("kind")),
                "resolution_status": resolution.get("status"),
            }
        )
    return occurrences, carrier_rows


def _structural(oracle: _Oracle) -> tuple[list[_Structural], list[dict[str, Any]]]:
    admitted_types = {row.canonical_id for row in oracle.entities("TYPE")}
    accepted: list[_Structural] = []
    carriers: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sorted(oracle.extension("structural_relations"), key=lambda row: _utf8(str(row.get("id", "")))):
        fact_id = _string(raw.get("id"), "structural relation id")
        if fact_id in seen:
            _fail(f"duplicate structural relation identity: {fact_id}")
        seen.add(fact_id)
        kind = _string(raw.get("kind"), f"structural relation {fact_id} kind")
        if kind not in _STRUCTURAL_KINDS:
            continue
        status = _string(raw.get("resolution_status"), f"structural relation {fact_id} status")
        carriers.append({"id": fact_id, "resolution_status": status, "kind": kind})
        if status != "RESOLVED_LOCAL":
            continue
        source_id = raw.get("source_declaration_id")
        target_id = raw.get("resolved_target")
        if not isinstance(source_id, str) or not source_id:
            raise _invalid_endpoint(oracle, fact_id, source_id, None)
        if not isinstance(target_id, str) or not target_id:
            raise _invalid_endpoint(oracle, fact_id, target_id, "TYPE")
        source_raw = oracle.entity_rows().get(source_id) or oracle.declaration_rows().get(source_id)
        target_raw = oracle.entity_rows().get(target_id)
        if source_raw is None:
            raise _invalid_endpoint(oracle, fact_id, source_id, None)
        if target_raw is None or target_raw.get("kind") != "TYPE":
            raise _invalid_endpoint(oracle, fact_id, target_id, "TYPE")
        source_type = oracle.owner_type_id(source_id)
        target_type = oracle.owner_type_id(target_id)
        if source_type not in admitted_types:
            raise _InvalidParserEvidence("local structural source lacks an admitted TYPE owner", fact_id=fact_id)
        if target_type not in admitted_types:
            continue
        accepted.append(
            _Structural(
                fact_id=fact_id,
                source_type_id=source_type,
                target_type_id=target_type,
                kind=kind,
                status=status,
                span=dict(raw["span"]) if isinstance(raw.get("span"), Mapping) else {},
            )
        )
    accepted.sort(key=lambda row: _utf8(row.fact_id))
    carriers.sort(key=lambda row: _utf8(str(row["id"])))
    return accepted, carriers


def _directed_counts(ids: Sequence[str], calls: Iterable[_Call]) -> npt.NDArray[np.float64]:
    positions = {canonical_id: ordinal for ordinal, canonical_id in enumerate(ids)}
    matrix = np.zeros((len(ids), len(ids)), dtype=np.dtype("<f8"), order="C")
    for call in calls:
        source = positions.get(call.source_type_id)
        target = positions.get(call.target_type_id)
        if source is not None and target is not None:
            matrix[source, target] += 1.0
    return matrix


def _identifier_components(text: str) -> Iterable[str]:
    runs: list[str] = []
    current: list[str] = []
    for character in text:
        if character.isalnum():
            current.append(character)
        elif current:
            runs.append("".join(current))
            current.clear()
    if current:
        runs.append("".join(current))
    for run in runs:
        start = 0
        for index in range(1, len(run)):
            previous = run[index - 1]
            value = run[index]
            following = run[index + 1] if index + 1 < len(run) else ""
            if ((previous.islower() or previous.isdigit()) and value.isupper()) or (
                previous.isupper() and value.isupper() and following and following.islower()
            ):
                yield run[start:index]
                start = index
        yield run[start:]


def _stopwords() -> tuple[frozenset[str], str]:
    data = stopword_bytes()
    words = [line.strip() for line in data.decode("utf-8").splitlines() if line.strip() and not line.startswith("#")]
    if len(words) != len(set(words)) or any(word != word.lower() for word in words):
        _fail("external stopword resource is not canonical")
    return frozenset(words), _sha256(data)


def _tokenize(text: str, excluded: frozenset[str]) -> tuple[str, ...]:
    return tuple(value for part in _identifier_components(text) if (value := part.lower()) and value not in excluded)


def _lexical_tfidf(
    oracle: _Oracle,
    entities: Sequence[_Entity],
) -> tuple[npt.NDArray[np.float64], tuple[str, ...], tuple[int, ...], int, str]:
    facts = oracle.family("lexical_facts")
    owner_ids = {entity.canonical_id for entity in entities}
    grouped: dict[str, list[dict[str, Any]]] = {entity.canonical_id: [] for entity in entities}
    for fact in facts:
        target = _optional_string(fact.get("target_id"))
        owner = oracle.owner_type_id(target) if target is not None else None
        if owner in owner_ids:
            grouped[owner].append(fact)
    stopwords, stopword_hash = _stopwords()
    excluded = _JAVA_KEYWORDS | stopwords
    token_counts: list[Counter[str]] = []
    for entity in entities:
        rows = sorted(grouped[entity.canonical_id], key=_fact_key)
        fragments = []
        for row in rows:
            text = _optional_string(row.get("raw_text")) or _optional_string(row.get("exact_source_slice"))
            if text:
                fragments.append(text)
        token_counts.append(Counter(_tokenize("\n".join(fragments), excluded)))
    vocabulary = tuple(sorted({token for counts in token_counts for token in counts}, key=_utf8))
    positions = {token: ordinal for ordinal, token in enumerate(vocabulary)}
    matrix = np.zeros((len(entities), len(vocabulary)), dtype=np.dtype("<f8"), order="C")
    frequencies = np.zeros(len(vocabulary), dtype=np.int64)
    for row_ordinal, counts in enumerate(token_counts):
        for token, count in counts.items():
            column = positions[token]
            matrix[row_ordinal, column] = float(count)
            frequencies[column] += 1
    if vocabulary:
        idf = np.log((1.0 + len(entities)) / (1.0 + frequencies.astype(np.float64))) + 1.0
        matrix *= idf[np.newaxis, :]
        norms = np.linalg.norm(matrix, axis=1)
        nonzero = norms != 0.0
        matrix[nonzero] /= norms[nonzero, np.newaxis]
    return (
        np.ascontiguousarray(matrix, dtype=np.dtype("<f8")),
        vocabulary,
        tuple(int(value) for value in frequencies),
        len(facts),
        stopword_hash,
    )


def _assert_matrix(observed: npt.NDArray[np.float64], expected: npt.NDArray[np.float64], label: str) -> None:
    if observed.shape != expected.shape or not np.array_equal(observed, expected):
        difference = int(np.count_nonzero(observed != expected)) if observed.shape == expected.shape else -1
        _fail(f"{label} contradicts Parser reconstruction; shape={observed.shape}/{expected.shape}, cells={difference}")


def _parquet(
    root: Path,
    relative: str,
    expected: npt.NDArray[np.float64],
    rows: Sequence[str],
    columns: Sequence[str],
) -> None:
    try:
        observed, observed_rows, observed_columns = read_parquet_matrix(_artifact(root, relative))
    except (OSError, ValueError) as exc:
        raise SemanticVerificationError(f"invalid matrix artifact {relative}: {exc}") from exc
    if observed_rows != list(rows) or observed_columns != list(columns):
        _fail(f"{relative} axes contradict the Parser-derived authoritative order")
    _assert_matrix(observed, expected, relative)


def _npy(root: Path, relative: str, expected: npt.NDArray[np.float64]) -> None:
    try:
        observed = np.load(_artifact(root, relative), allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise SemanticVerificationError(f"invalid NPY artifact {relative}: {exc}") from exc
    if observed.dtype != np.dtype("<f8") or not observed.flags.c_contiguous or observed.ndim != 2:
        _fail(f"{relative} is not a little-endian C-order float64 matrix")
    if not np.isfinite(observed).all():
        _fail(f"{relative} contains a non-finite value")
    _assert_matrix(cast(npt.NDArray[np.float64], observed), expected, relative)


class _MappingPopulation(list[dict[str, Any]]):
    def __init__(self) -> None:
        super().__init__()
        self.claimed: set[str] = set()


def _claim_mapping(mappings: Sequence[Mapping[str, Any]], row: Mapping[str, Any]) -> None:
    if isinstance(mappings, _MappingPopulation):
        mappings.claimed.add(str(row["mapping_id"]))


def _exact_mapping(row: Mapping[str, Any], expected: Mapping[str, Any]) -> None:
    if {key: value for key, value in row.items() if key != "mapping_id"} != dict(expected):
        _fail("mapping fields contradict independently reconstructed complete provenance")


def _mapping_rows(root: Path, oracle: _Oracle) -> list[dict[str, Any]]:
    document = _load_object(root, "parser-native-mapping-ledger.json")
    raw_entries = document.get("entries")
    if not isinstance(raw_entries, list):
        _fail("mapping ledger entries must be an array")
    rows = _MappingPopulation()
    seen: set[str] = set()
    known_ids = set(oracle.entity_rows()) | set(oracle.file_rows())
    observed_order: list[str] = []
    for raw in raw_entries:
        row = dict(_as_mapping(raw, "mapping entry"))
        mapping_id = _string(row.get("mapping_id"), "mapping_id")
        if mapping_id in seen:
            _fail(f"duplicate mapping ID: {mapping_id}")
        seen.add(mapping_id)
        canonical_ids = row.get("canonical_ids")
        parser_ids = row.get("parser_fact_ids")
        if not isinstance(canonical_ids, list) or not all(isinstance(value, str) and value for value in canonical_ids):
            _fail(f"mapping {mapping_id} has invalid canonical IDs")
        if any(value not in known_ids for value in canonical_ids):
            _fail(f"mapping {mapping_id} contains a foreign canonical ID")
        if not isinstance(parser_ids, list) or not all(isinstance(value, str) and value for value in parser_ids):
            _fail(f"mapping {mapping_id} has invalid Parser fact IDs")
        expected_id = _payload_id("mapping", {key: value for key, value in row.items() if key != "mapping_id"})
        if mapping_id != expected_id:
            _fail(f"mapping {mapping_id} has a stale identity")
        observed_order.append(mapping_id)
        source_pointer = row.get("source_pointer")
        if source_pointer is not None:
            oracle.resolve_pointer(_string(source_pointer, f"mapping {mapping_id} source_pointer"))
        contributors = row.get("contributors", [])
        if not isinstance(contributors, list):
            _fail(f"mapping {mapping_id} contributors must be an array")
        for ordinal, raw_contributor in enumerate(contributors):
            contributor = _as_mapping(raw_contributor, f"mapping {mapping_id} contributor {ordinal}")
            contributor_pointer = contributor.get("source_pointer")
            if contributor_pointer is not None:
                oracle.resolve_pointer(
                    _string(contributor_pointer, f"mapping {mapping_id} contributor {ordinal} source_pointer")
                )
        rows.append(row)
    if observed_order != sorted(observed_order, key=_utf8):
        _fail("mapping ledger is not ordered by mapping identity")
    return rows


def _loss_rows(root: Path) -> list[dict[str, Any]]:
    document = _load_object(root, "adapter-loss-ledger.json")
    entries = document.get("entries")
    if not isinstance(entries, list):
        _fail("loss ledger entries must be an array")
    rows = [dict(_as_mapping(row, "loss entry")) for row in entries]
    identities: list[str] = []
    for row in rows:
        identity = _string(row.get("loss_id"), "loss_id")
        if identity != _payload_id("loss", {key: value for key, value in row.items() if key != "loss_id"}):
            _fail(f"loss {identity} has a stale identity")
        identities.append(identity)
    if len(identities) != len(set(identities)):
        _fail("loss ledger contains a duplicate loss identity")
    if identities != sorted(identities, key=_utf8):
        _fail("loss ledger is not ordered by loss identity")
    return rows


def _assert_loss(
    rows: Sequence[Mapping[str, Any]],
    loss_type: str,
    affected: int | None,
    denominator: int | None,
    *,
    requirement_id: str | None = None,
) -> None:
    matches = [
        row
        for row in rows
        if row.get("loss_type") == loss_type
        and (requirement_id is None or row.get("native_requirement_id") == requirement_id)
    ]
    if len(matches) != 1:
        _fail(f"expected exactly one independently measurable loss row for {requirement_id or loss_type}")
    row = matches[0]
    if row.get("affected_count") != affected or row.get("denominator") != denominator:
        _fail(f"loss counts contradict Parser reconstruction for {requirement_id or loss_type}")


def _coverage(root: Path) -> dict[str, Any]:
    return _load_object(root, "coverage-summary.json")


def _assert_coverage(
    root: Path,
    *,
    candidate: int,
    admitted: int,
    excluded: int,
    isolated: int | None = None,
    native_rows: int | None | object = ...,
) -> None:
    coverage = _coverage(root)
    expected: dict[str, Any] = {
        "parser_candidate_entities": candidate,
        "adapter_admitted_entities": admitted,
        "adapter_excluded_entities": excluded,
    }
    if isolated is not None:
        expected["isolated_entities"] = isolated
    if native_rows is not ...:
        expected["native_row_expectations"] = native_rows
    for field, value in expected.items():
        if coverage.get(field) != value:
            _fail(f"coverage field {field} contradicts Parser reconstruction: {coverage.get(field)!r} != {value!r}")


def _assert_entity_order(
    root: Path,
    entities: Sequence[_Entity],
    *,
    kind: str,
    isolated_ids: Iterable[str] = (),
    collision_ids: Iterable[str] = (),
) -> None:
    document = _load_object(root, "entity-order-manifest.json")
    if document.get("entity_kind") != kind:
        _fail("entity-order manifest has the wrong entity kind")
    rows = document.get("entries")
    if not isinstance(rows, list) or len(rows) != len(entities):
        _fail("entity-order manifest length contradicts the admitted universe")
    isolated = set(isolated_ids)
    collisions = set(collision_ids)
    for ordinal, (raw, entity) in enumerate(zip(rows, entities, strict=True)):
        row = _as_mapping(raw, "entity-order entry")
        exact = {
            "ordinal": ordinal,
            "canonical_id": entity.canonical_id,
            "native_alias": entity.native_alias,
            "path": entity.path,
            "start_utf8_byte": entity.start_utf8_byte,
            "semantic_key": entity.semantic_key,
            "isolated": entity.canonical_id in isolated,
            "collision_affected": entity.canonical_id in collisions,
        }
        for field, value in exact.items():
            if row.get(field) != value:
                _fail(f"entity-order {field} contradicts Parser reconstruction at ordinal {ordinal}")


def _require_emitted(manifest: Mapping[str, Any], method: str) -> None:
    if manifest.get("terminal") != _EMITTED:
        _fail(f"{method} Parser evidence supports emission but package terminal is {manifest.get('terminal')!r}")


def _verify_invalid(
    root: Path,
    manifest: Mapping[str, Any],
    error: _InvalidParserEvidence,
    native_artifacts: Sequence[str],
) -> None:
    if manifest.get("terminal") != _INVALID:
        raise error
    for artifact in native_artifacts:
        if _artifact(root, artifact, required=False).exists():
            _fail(f"invalid Parser package contains prohibited native artifact: {artifact}")
    failure = _load_object(root, "structured-failure.json")
    if failure.get("terminal") != _INVALID:
        _fail("structured failure does not preserve the independently reproduced invalid Parser terminal")
    if failure.get("parser_diagnostics") != [error.diagnostic] or failure.get("message") != str(error):
        _fail("structured failure contradicts the independently reconstructed exact Parser diagnostic")


def _matrix_entity_mappings(
    mappings: Sequence[Mapping[str, Any]],
    entities: Sequence[_Entity],
    artifacts: Sequence[str],
) -> None:
    for artifact in artifacts:
        for ordinal, entity in enumerate(entities):
            matches = [
                row
                for row in mappings
                if row.get("native_artifact") == artifact
                and row.get("canonical_ids") == [entity.canonical_id]
                and row.get("canonical_kinds") == ["TYPE"]
                and row.get("native_pointer") in {f"/matrix/{ordinal}", f"/entity-axis/{ordinal}"}
            ]
            if len(matches) != 1:
                _fail(f"{artifact} lacks one exact entity-axis mapping for {entity.canonical_id}")
            hierarchical = artifact.startswith(("structural/", "semantic/"))
            _exact_mapping(
                matches[0],
                {
                    "canonical_ids": [entity.canonical_id],
                    "parser_fact_ids": [entity.canonical_id],
                    "native_artifact": artifact,
                    "native_location": f"{'row-or-atom' if hierarchical else 'row'}:{ordinal};alias:{entity.native_alias}",
                    "mapping_status": "FULL",
                    "evidence_refs": [],
                    "source_spans": [entity.span],
                    "canonical_kinds": ["TYPE"],
                    "native_pointer": f"/{'entity-axis' if hierarchical else 'matrix'}/{ordinal}",
                    "roles": ["ENTITY_AXIS"],
                },
            )
            _claim_mapping(mappings, matches[0])


def _relation_mappings(
    mappings: Sequence[Mapping[str, Any]],
    entities: Sequence[_Entity],
    calls: Sequence[_Call],
    artifact: str,
) -> None:
    positions = {entity.canonical_id: ordinal for ordinal, entity in enumerate(entities)}
    for ordinal, call in enumerate(sorted(calls, key=lambda row: _utf8(row.relation_id))):
        source = call.source_type_id
        target = call.target_type_id
        matches = [
            row
            for row in mappings
            if row.get("native_artifact") == artifact
            and row.get("canonical_ids") == [source, target]
            and row.get("parser_fact_ids") == list(call.parser_fact_ids)
            and row.get("native_pointer") == f"/matrix/{positions[source]}/{positions[target]}"
            and "CONSUMED_RELATION" in row.get("roles", [])
        ]
        if len(matches) != 1:
            _fail(f"{artifact} lacks one exact occurrence mapping for relation {call.relation_id}")
        _exact_mapping(
            matches[0],
            {
                "canonical_ids": [source, target],
                "parser_fact_ids": list(call.parser_fact_ids),
                "native_artifact": artifact,
                "native_location": f"cell:{positions[source]},{positions[target]};contributor:{call.kind};occurrence:{ordinal}",
                "mapping_status": "FULL",
                "evidence_refs": [],
                "source_spans": [call.span],
                "canonical_kinds": ["TYPE", "TYPE"],
                "native_pointer": f"/matrix/{positions[source]}/{positions[target]}",
                "roles": ["CONSUMED_RELATION", call.kind],
            },
        )
        _claim_mapping(mappings, matches[0])


def _assert_native_artifacts(manifest: Mapping[str, Any], expected: Sequence[str]) -> None:
    observed = manifest.get("scientific_artifacts")
    if observed != sorted(expected, key=_utf8):
        _fail(f"native artifact inventory/order contradicts the method contract: {observed!r}")


def _assert_aliases_bijective(
    root: Path,
    manifest: Mapping[str, Any],
    entities: Sequence[_Entity],
    native_artifacts: Sequence[str],
) -> list[str] | None:
    aliases = [entity.native_alias for entity in entities]
    if all(aliases) and len(aliases) == len(set(aliases)):
        return aliases
    if manifest.get("terminal") != _NON_BIJECTIVE:
        _fail("Parser-derived native aliases are non-bijective but the terminal is not NON_BIJECTIVE_ENTITY_MAPPING")
    for artifact in native_artifacts:
        if _artifact(root, artifact, required=False).exists():
            _fail(f"non-bijective terminal contains prohibited native artifact: {artifact}")
    failure = _load_object(root, "structured-failure.json")
    if failure.get("terminal") != _NON_BIJECTIVE or failure.get("emitted_native_artifact") is not False:
        _fail("non-bijective structured failure does not close without a native artifact")
    return None


def _vocabulary_manifest(
    root: Path,
    *,
    vocabulary: Sequence[str],
    frequencies: Sequence[int],
    entity_count: int,
    source_fact_count: int,
    stopword_hash: str,
) -> None:
    observed = _load_object(root, "vocabulary-manifest.json")
    expected = {
        "schema_version": "m2m-vocabulary-manifest-v1",
        "tokenizer_version": "m2m-unicode-identifier-java-keywords-nltk-stopwords-v1",
        "tf_scheme": "RAW_TERM_FREQUENCY",
        "idf_scheme": "LN((1+N)/(1+DF))+1",
        "normalization": "ROW_L2_BEFORE_ANY_METHOD_SPECIFIC_COLUMN_FILTER",
        "entity_count": entity_count,
        "vocabulary": list(vocabulary),
        "document_frequency": list(frequencies),
        "source_fact_count": source_fact_count,
        "stopwords_sha256": stopword_hash,
    }
    if observed != expected:
        _fail("vocabulary manifest contradicts the independently reconstructed lexical corpus")


def _isolate_ids(matrix: npt.NDArray[np.float64], entities: Sequence[_Entity]) -> list[str]:
    activity = np.abs(matrix).sum(axis=0) + np.abs(matrix).sum(axis=1)
    return [entity.canonical_id for entity, value in zip(entities, activity, strict=True) if value == 0.0]


def _carrier_loss(
    losses: Sequence[Mapping[str, Any]],
    carrier_rows: Sequence[Mapping[str, Any]],
    requirement: str,
) -> None:
    affected = sum(row.get("resolution_status") != "RESOLVED_LOCAL" for row in carrier_rows)
    _assert_loss(
        losses,
        "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED",
        affected,
        len(carrier_rows),
        requirement_id=requirement,
    )


def _structural_mappings(
    mappings: Sequence[Mapping[str, Any]],
    entities: Sequence[_Entity],
    facts: Sequence[_Structural],
    artifact: str,
    carriers: Sequence[Mapping[str, Any]],
) -> None:
    positions = {entity.canonical_id: ordinal for ordinal, entity in enumerate(entities)}
    ordinals = {row["id"]: ordinal for ordinal, row in enumerate(carriers)}
    for fact in facts:
        matches = [
            row
            for row in mappings
            if row.get("native_artifact") == artifact
            and row.get("canonical_ids") == [fact.source_type_id, fact.target_type_id]
            and row.get("parser_fact_ids") == [fact.fact_id]
            and row.get("native_pointer")
            == f"/matrix/{positions[fact.source_type_id]}/{positions[fact.target_type_id]}"
            and "CONSUMED_RELATION" in row.get("roles", [])
        ]
        if len(matches) != 1:
            _fail(f"{artifact} lacks one exact structural mapping for {fact.fact_id}")
        source, target = fact.source_type_id, fact.target_type_id
        _exact_mapping(
            matches[0],
            {
                "canonical_ids": [source, target],
                "parser_fact_ids": [fact.fact_id],
                "native_artifact": artifact,
                "native_location": f"cell:{positions[source]},{positions[target]};contributor:{fact.kind};occurrence:{ordinals[fact.fact_id]}",
                "mapping_status": "FULL",
                "evidence_refs": [],
                "source_spans": [fact.span] if fact.span else [],
                "canonical_kinds": ["TYPE", "TYPE"],
                "native_pointer": f"/matrix/{positions[source]}/{positions[target]}",
                "roles": ["CONSUMED_RELATION", fact.kind],
            },
        )
        _claim_mapping(mappings, matches[0])


def _matrix_entities(oracle: _Oracle) -> list[_Entity]:
    from dataclasses import replace

    # Independent alias reconstruction; the writer's label decision is not imported.
    return [
        replace(e, native_alias="m2m-anonymous:" + bytes(e.canonical_id, "utf-8").hex()) if not e.qualified_name else e
        for e in oracle.entities("TYPE")
    ]


def _verify_lexical_manifest(
    root: Path, oracle: _Oracle, entities: Sequence[_Entity], vocabulary: Sequence[str], frequencies: Sequence[int]
) -> None:
    facts = oracle.family("lexical_facts")
    by_owner: dict[str, list[dict[str, Any]]] = {e.canonical_id: [] for e in entities}
    excluded = []
    ordinals = {f["id"]: n for n, f in enumerate(facts)}
    if len(ordinals) != len(facts):
        _fail("duplicate lexical source identity")

    def item(f: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "fact_id": f["id"],
            "target_id": f.get("target_id"),
            "source_pointer": f"/lexical_facts/{ordinals[f['id']]}",
            "source_file_id": f.get("file_id", (f.get("span") or {}).get("file_id")),
            "span": f.get("span"),
            "fragment": _optional_string(f.get("raw_text")) or _optional_string(f.get("exact_source_slice")) or "",
        }

    for f in facts:
        target = _optional_string(f.get("target_id"))
        owner = oracle.owner_type_id(target) if target else None
        if owner in by_owner:
            by_owner[owner].append(f)
        else:
            excluded.append({**item(f), "reason": "NO_ADMITTED_TYPE_OWNER"})
    documents = []
    for n, e in enumerate(entities):
        contributors = [item(f) for f in sorted(by_owner[e.canonical_id], key=_fact_key)]
        document = "\n".join(c["fragment"] for c in contributors if c["fragment"])
        documents.append(
            {
                "canonical_id": e.canonical_id,
                "native_row": n,
                "native_alias": e.native_alias,
                "contributors": contributors,
                "document": document,
                "document_sha256": _sha256(document.encode("utf-8")),
                "measurement_state": "MEASURED",
            }
        )
    _, stopword_hash = _stopwords()
    expected = {
        "schema_version": "m2m-matrix-lexical-provenance-v1",
        "source_document": oracle.index.contract.canonical_path.relative_to(oracle.index.contract.root).as_posix(),
        "source_sha256": oracle.index.contract.semantic["canonical_sha256"],
        "composition": "ORDERED_NONEMPTY_RAW_TEXT_OR_EXACT_SOURCE_SLICE_LF_JOIN",
        "encoding": "UTF-8",
        "stemming": "NONE",
        "comments": "NOT_CONSUMED",
        "fact_order": "FILE_ID_UTF8_START_END_FACT_ID_UTF8_SOURCE_UTF8",
        "vocabulary_settings": {
            "schema_version": "m2m-vocabulary-manifest-v1",
            "tokenizer_version": "m2m-unicode-identifier-java-keywords-nltk-stopwords-v1",
            "tf_scheme": "RAW_TERM_FREQUENCY",
            "idf_scheme": "LN((1+N)/(1+DF))+1",
            "normalization": "ROW_L2_BEFORE_ANY_METHOD_SPECIFIC_COLUMN_FILTER",
            "entity_count": len(entities),
            "vocabulary": list(vocabulary),
            "document_frequency": list(frequencies),
            "source_fact_count": len(facts),
            "stopwords_sha256": stopword_hash,
        },
        "documents": documents,
        "excluded": excluded,
    }
    if _load_object(root, "lexical-provenance.json") != expected:
        _fail("lexical provenance contradicts independently reconstructed contributors/documents/settings")


def _matrix_loss_populations(oracle: _Oracle, method: str) -> dict[str, tuple[int | None, int | None, list[str]]]:
    """Reconstruct loss populations from source, including for targeted ledger-only checks."""
    entities = oracle.entities("TYPE")
    ids = [e.canonical_id for e in entities]
    calls, carriers = _calls(oracle)
    calls = [c for c in calls if c.carrier_kind == _METHOD_CALL]
    carriers = [c for c in carriers if c.get("carrier_kind") == _METHOD_CALL]
    matrix = _directed_counts(ids, calls)
    if method == "rldec":
        structural, _ = _structural(oracle)
        positions = {v: n for n, v in enumerate(ids)}
        for f in structural:
            matrix[positions[f.source_type_id], positions[f.target_type_id]] += 1
    isolates = _isolate_ids(matrix, entities)
    tfidf, _, _, _, _ = _lexical_tfidf(oracle, entities)
    admitted = set(ids)
    lexical_ids = [
        str(f["id"])
        for f in oracle.family("lexical_facts")
        if f.get("target_id") and oracle.owner_type_id(str(f["target_id"])) in admitted
    ]
    weak = [str(c["id"]) for c in carriers if c["resolution_status"] != "RESOLVED_LOCAL"]
    values: dict[str, tuple[int | None, int | None, list[str]]] = {
        s: (0, len(ids), ids) for s in ("adapter.type_identity", "adapter.type_order", "adapter.matrix_axes")
    }
    values.update(
        {
            "adapter.type_isolates": (0, len(isolates), list(isolates)),
            "adapter.tfidf": (0, int(tfidf.size), lexical_ids),
            "parser.method_call_occurrences": (len(weak), len(carriers), weak),
            "native.document_corpus_gap": (None, None, []),
        }
    )
    for s in ("adapter.relation_direction", "adapter.relation_multiplicity"):
        values[s] = (0, len(calls), [c.relation_id for c in calls])
    return values


def _verify_matrix_method(
    root: Path,
    manifest: Mapping[str, Any],
    oracle: _Oracle,
    mappings: Sequence[Mapping[str, Any]],
    method: str,
) -> None:
    native_by_method = {
        "rldec": (
            "class_tfidf.parquet",
            "class_interactions.parquet",
            "class_word_count.parquet",
            "vocabulary-manifest.json",
        ),
        "msextractor": ("class_calls.parquet", "class_tfidf.parquet", "vocabulary-manifest.json"),
        "hierdec": (
            "structural/class_calls.npy",
            "structural/class_names.json",
            "semantic/class_tfidf.npy",
            "semantic/class_names.json",
            "hierdec-input.json",
        ),
    }
    native = native_by_method[method]
    entities = _matrix_entities(oracle)
    aliases = _assert_aliases_bijective(root, manifest, entities, native)
    if aliases is None:
        return
    try:
        calls, all_invocation_carriers = _calls(oracle)
        matrix_calls = [row for row in calls if row.carrier_kind == _METHOD_CALL]
        invocation_carriers = [row for row in all_invocation_carriers if row.get("carrier_kind") == _METHOD_CALL]
        structural: list[_Structural] = []
        structural_carriers: list[dict[str, Any]] = []
        if method == "rldec":
            structural, structural_carriers = _structural(oracle)
    except _InvalidParserEvidence as error:
        _verify_invalid(root, manifest, error, native)
        return

    _require_emitted(manifest, method)
    _assert_native_artifacts(manifest, (*native, "lexical-provenance.json"))
    ids = [entity.canonical_id for entity in entities]
    calls_matrix = _directed_counts(ids, matrix_calls)
    tfidf, vocabulary, frequencies, lexical_count, stopword_hash = _lexical_tfidf(oracle, entities)
    _verify_lexical_manifest(root, oracle, entities, vocabulary, frequencies)
    losses = _loss_rows(root)

    if method == "rldec":
        interactions = calls_matrix.copy(order="C")
        positions = {canonical_id: ordinal for ordinal, canonical_id in enumerate(ids)}
        for fact in structural:
            interactions[positions[fact.source_type_id], positions[fact.target_type_id]] += 1.0
        retained = np.asarray(frequencies, dtype=np.int64) <= len(entities) // 2
        filtered = tfidf[:, retained]
        similarity = np.ascontiguousarray(filtered @ filtered.T, dtype=np.dtype("<f8"))
        _parquet(root, native[0], tfidf, aliases, vocabulary)
        _parquet(root, native[1], interactions, aliases, aliases)
        _parquet(root, native[2], similarity, aliases, aliases)
        _matrix_entity_mappings(mappings, entities, native[:3])
        _relation_mappings(mappings, entities, matrix_calls, native[1])
        _structural_mappings(mappings, entities, structural, native[1], structural_carriers)
        _carrier_loss(losses, invocation_carriers, "RL-C16-INVOCATION-CARRIER")
        _carrier_loss(losses, structural_carriers, "RL-C16-STRUCTURAL-CARRIER")
        _assert_loss(
            losses,
            "HIGH_DOCUMENT_FREQUENCY_FEATURE_FILTER",
            int(np.count_nonzero(~retained)),
            len(vocabulary),
            requirement_id="RL-C23",
        )
        isolate_ids = _isolate_ids(interactions, entities)
    elif method == "msextractor":
        _parquet(root, native[0], calls_matrix, aliases, aliases)
        _parquet(root, native[1], tfidf, aliases, vocabulary)
        _matrix_entity_mappings(mappings, entities, native[:2])
        _relation_mappings(mappings, entities, matrix_calls, native[0])
        _carrier_loss(losses, invocation_carriers, "MSE-C13")
        isolate_ids = _isolate_ids(calls_matrix, entities)
    else:
        _npy(root, native[0], calls_matrix)
        _npy(root, native[2], tfidf)
        for names_path in (native[1], native[3]):
            if _load_array(root, names_path) != aliases:
                _fail(f"{names_path} contradicts the authoritative Parser entity order")
        expected_input = {
            "approach": "hierDec",
            "granularity": "class",
            "structural": {
                "features_path": native[0],
                "atoms_path": native[1],
                "similarity": "call",
            },
            "semantic": {
                "features_path": native[2],
                "atoms_path": native[3],
                "aggregation": "mean",
            },
            "clustering": {"atoms": aliases},
        }
        if _load_object(root, native[4]) != expected_input:
            _fail("hierdec-input.json contradicts the two independently reconstructed modalities")
        _matrix_entity_mappings(mappings, entities, native[:4])
        _relation_mappings(mappings, entities, matrix_calls, native[0])
        _carrier_loss(losses, invocation_carriers, "HD-06")
        isolate_ids = _isolate_ids(calls_matrix, entities)

    _vocabulary_manifest(
        root,
        vocabulary=vocabulary,
        frequencies=frequencies,
        entity_count=len(entities),
        source_fact_count=lexical_count,
        stopword_hash=stopword_hash,
    ) if method != "hierdec" else None
    _assert_entity_order(root, entities, kind="TYPE", isolated_ids=isolate_ids)
    _assert_coverage(
        root,
        candidate=len(entities),
        admitted=len(entities),
        excluded=0,
        isolated=len(isolate_ids),
        native_rows=len(entities),
    )


def _lexical_state_after_line(line: str, initial: str) -> str:
    state = initial
    in_string = False
    in_character = False
    ordinal = 0
    while ordinal < len(line):
        if state == "BLOCK_COMMENT":
            if line.startswith("*/", ordinal):
                state = "NORMAL"
                ordinal += 2
            else:
                ordinal += 1
            continue
        if state == "TEXT_BLOCK":
            if line.startswith('"""', ordinal):
                state = "NORMAL"
                ordinal += 3
            else:
                ordinal += 1
            continue
        character = line[ordinal]
        if in_string:
            if character == "\\":
                ordinal += 2
            else:
                in_string = character != '"'
                ordinal += 1
            continue
        if in_character:
            if character == "\\":
                ordinal += 2
            else:
                in_character = character != "'"
                ordinal += 1
            continue
        if line.startswith("//", ordinal):
            break
        if line.startswith("/*", ordinal):
            state = "BLOCK_COMMENT"
            ordinal += 2
            continue
        if line.startswith('"""', ordinal):
            state = "TEXT_BLOCK"
            ordinal += 3
            continue
        if character == '"':
            in_string = True
        elif character == "'":
            in_character = True
        ordinal += 1
    return state


def _mo2om_contribution(text: str, file_id: str, path: str) -> tuple[bytes, list[dict[str, Any]]]:
    state = "NORMAL"
    cursor = 0
    kept: list[str] = []
    removed: list[dict[str, Any]] = []
    for line_number, line in enumerate(re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+$", text), start=1):
        match = _PACKAGE_RE.fullmatch(line) if state == "NORMAL" else None
        name = match.group("name") if match is not None else ""
        remove = match is not None and all(part not in _JAVA_RESERVED_IDENTIFIERS for part in name.split("."))
        line_bytes = line.encode("utf-8")
        if remove:
            removed.append(
                {
                    "parser_file_id": file_id,
                    "safe_relative_path": path,
                    "original_line_number": line_number,
                    "input_range": {
                        "start_utf8_byte": cursor,
                        "end_utf8_byte": cursor + len(line_bytes),
                    },
                    "original_line_utf8_byte_count": len(line_bytes),
                    "original_line_utf8_sha256": _sha256(line_bytes),
                    "transformation_rule_version": "MO2OM_PACKAGE_DECLARATION_REMOVAL_V2",
                    "reason": "MATCHED_QUALIFIED_PACKAGE_DECLARATION_OUTSIDE_COMMENT_OR_LITERAL",
                }
            )
        else:
            kept.append(line)
        state = _lexical_state_after_line(line, state)
        cursor += len(line_bytes)
    return "".join(kept).encode("utf-8"), removed


def _mo2om_admitted(oracle: _Oracle, parser_types: Sequence[_Entity]) -> list[_Entity]:
    declaration_modifiers: dict[str, tuple[str, ...]] = {}
    for raw in oracle.extension("declarations"):
        if raw.get("kind") != "TYPE_DETAIL":
            continue
        canonical_id = _optional_string(raw.get("base_entity_id"))
        modifiers = raw.get("modifiers")
        if canonical_id is not None and isinstance(modifiers, list):
            declaration_modifiers[canonical_id] = tuple(str(value) for value in modifiers)
    admitted: list[_Entity] = []
    for entity in parser_types:
        detail = oracle.details("TYPE")[entity.canonical_id]
        declaration_kind = detail.get("declaration_kind")
        nesting_kind = detail.get("nesting_kind")
        raw_modifiers = detail.get("modifiers")
        modifiers = {
            str(value).casefold()
            for value in [
                *(raw_modifiers if isinstance(raw_modifiers, list) else []),
                *declaration_modifiers.get(entity.canonical_id, ()),
            ]
        }
        keep = bool(
            declaration_kind in {"CLASS", "INTERFACE"}
            and (
                nesting_kind == "TOP_LEVEL"
                or (declaration_kind == "INTERFACE" and nesting_kind == "MEMBER")
                or (declaration_kind == "CLASS" and nesting_kind == "LOCAL")
                or (declaration_kind == "CLASS" and nesting_kind == "MEMBER" and "static" in modifiers)
            )
        )
        if keep:
            admitted.append(entity)
    admitted.sort(
        key=lambda row: (_utf8(row.path), row.start_utf8_byte, _utf8(row.semantic_key), _utf8(row.canonical_id))
    )
    return admitted


def _raw_source_contents(oracle: _Oracle) -> Iterator[tuple[dict[str, Any], bytes]]:
    """Independently validate and sort raw source records with one body in memory."""

    from .custody import normalize_relative_path

    with tempfile.TemporaryDirectory(prefix="m2m-oracle-sources-") as temporary:
        records: list[tuple[bytes, bytes, dict[str, Any], Path]] = []
        paths: set[str] = set()
        for ordinal, raw in enumerate(oracle.index.iter_family("source_files")):
            if raw.get("inclusion_state") != "INCLUDED" or raw.get("source_set_role") != "PRODUCTION":
                continue
            relative = normalize_relative_path(_string(raw.get("path"), "source path"))
            if relative.casefold() in paths:
                _fail(f"duplicate/case-colliding raw source path: {relative}")
            paths.add(relative.casefold())
            identifier = _string(raw.get("id"), "source file ID")
            text = raw.get("canonical_utf8_text")
            encoded = raw.get("original_content_base64")
            if not isinstance(text, str) or not isinstance(encoded, str):
                _fail(f"source content is missing: {relative}")
            try:
                original = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error) as error:
                raise SemanticVerificationError(f"invalid original source bytes: {relative}") from error
            if len(original) != raw.get("original_byte_length") or _sha256(original) != raw.get("original_hash"):
                _fail(f"original source custody contradicts Parser record: {relative}")
            content = text.encode("utf8")
            if len(content) != raw.get("canonical_utf8_length"):
                _fail(f"canonical source length contradicts Parser record: {relative}")
            metadata = {
                key: value
                for key, value in raw.items()
                if key not in {"canonical_utf8_text", "original_content_base64"}
            }
            metadata["path"] = relative
            path = Path(temporary) / f"{ordinal:08d}.source"
            path.write_bytes(content)
            records.append((_utf8(relative), _utf8(identifier), metadata, path))
        records.sort(key=lambda record: record[:2])
        for _, _, metadata, path in records:
            yield metadata, path.read_bytes()


def _verify_mo2om(
    root: Path,
    manifest: Mapping[str, Any],
    oracle: _Oracle,
    mappings: Sequence[Mapping[str, Any]],
) -> None:
    native = ("OneFileSource.java", "source-transformation-evidence.json", "native-alias-collision-ledger.json")
    _require_emitted(manifest, "mo2om")
    _assert_native_artifacts(manifest, native)
    subject_id = _string(_as_mapping(manifest.get("subject"), "run subject").get("subject_id"), "subject_id")

    source_order: list[str] = []
    expected_files: list[dict[str, Any]] = []
    contributions: list[bytes] = []
    gaps: list[dict[str, int]] = []
    output_cursor = 0
    affected_source_files = 0
    removed_line_count = 0
    source_mapping_expectations: list[tuple[str, int, str, str, int, int, int]] = []
    for ordinal, (metadata, canonical_bytes) in enumerate(_raw_source_contents(oracle)):
        parser_file_id = _string(metadata.get("id"), "Mo2oM source file id")
        safe_path = _string(metadata.get("path"), f"source file {parser_file_id} path")
        try:
            canonical_text = canonical_bytes.decode("utf-8")
        except UnicodeError as exc:
            raise SemanticVerificationError(f"canonical source is not UTF-8: {safe_path}") from exc
        contribution, removed = _mo2om_contribution(canonical_text, parser_file_id, safe_path)
        contribution_hash = _sha256(contribution)
        for row in removed:
            row["resulting_contribution_sha256"] = contribution_hash
        affected_source_files += int(bool(removed))
        removed_line_count += len(removed)
        separator_range: dict[str, int] | None = None
        if ordinal:
            gap_start = output_cursor
            output_cursor += 1
            gap = {
                "before_file_ordinal": ordinal,
                "output_start_utf8_byte": gap_start,
                "output_end_utf8_byte": output_cursor,
            }
            gaps.append(gap)
            separator_range = {
                "start_utf8_byte": gap_start,
                "end_utf8_byte": output_cursor,
            }
        output_start = output_cursor
        output_cursor += len(contribution)
        source_order.append(safe_path)
        contributions.append(contribution)
        expected_files.append(
            {
                "ordinal": ordinal,
                "parser_file_id": parser_file_id,
                "safe_relative_path": safe_path,
                "source_pointer": next(
                    f"/source_files/{i}"
                    for i, item in enumerate(oracle.family("source_files"))
                    if item["id"] == parser_file_id
                ),
                "input_utf8_byte_count": len(canonical_bytes),
                "input_utf8_sha256": _sha256(canonical_bytes),
                "output_utf8_byte_count": len(contribution),
                "output_range": {
                    "start_utf8_byte": output_start,
                    "end_utf8_byte": output_cursor,
                },
                "separator_output_range": separator_range,
                "resulting_contribution_sha256": contribution_hash,
                "removed_lines": removed,
            }
        )
        source_mapping_expectations.append(
            (
                parser_file_id,
                ordinal,
                safe_path,
                _sha256(canonical_bytes),
                len(canonical_bytes),
                output_start,
                output_cursor,
            )
        )
    combined = b"\n".join(contributions)
    observed_combined = _artifact(root, native[0]).read_bytes()
    if observed_combined != combined:
        _fail("OneFileSource.java bytes contradict the independent source transformation")
    combined_hash = _sha256(combined)
    for row in expected_files:
        row["final_combined_source_sha256"] = combined_hash
    expected_evidence = {
        "schema_version": SOURCE_TRANSFORMATION_CONTRACT,
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "subject_id": subject_id,
        "source_order": source_order,
        "transformation_rule_version": "MO2OM_PACKAGE_DECLARATION_REMOVAL_V2",
        "rule": (
            "remove only a complete qualified Java package declaration line whose first token after optional "
            "horizontal whitespace is exactly 'package', whose semicolon is followed only by whitespace or a "
            "line comment, and which is outside comments and literals"
        ),
        "canonical_utf8_source": True,
        "separator": "LF",
        "separator_policy": "EXACTLY_ONE_INSERTED_LF_BETWEEN_CONTRIBUTIONS",
        "inserted_separator_count": max(0, len(source_order) - 1),
        "inserted_separator_gaps": gaps,
        "output_utf8_byte_count": len(combined),
        "final_combined_source_sha256": combined_hash,
        "files": expected_files,
    }
    if _load_object(root, native[1]) != expected_evidence:
        _fail("source-transformation-evidence.json contradicts the byte reconstruction")

    parser_types = oracle.entities("TYPE")
    entities = _mo2om_admitted(oracle, parser_types)
    by_alias: dict[str, list[_Entity]] = defaultdict(list)
    for entity in entities:
        by_alias[entity.simple_name].append(entity)
    collisions = {alias: rows for alias, rows in by_alias.items() if len(rows) > 1}
    expected_collision_rows = [
        {
            "native_alias": alias,
            "canonical_ids": [row.canonical_id for row in rows],
            "source_paths": [row.path for row in rows],
            "expected_exposure": "NATIVE_SIMPLE_NAME_OVERWRITE_OR_AMBIGUITY",
        }
        for alias, rows in sorted(collisions.items(), key=lambda item: _utf8(item[0]))
    ]
    collision_ids = {row.canonical_id for rows in collisions.values() for row in rows}
    affected = len(collision_ids)
    expected_collision_ledger = {
        "schema_version": "m2m-native-alias-collision-ledger-v1",
        "subject_id": subject_id,
        "source_order": source_order,
        "collisions": expected_collision_rows,
        "affected_entity_count": affected,
        "potentially_dropped_entity_count": sum(len(rows) - 1 for rows in collisions.values()),
    }
    if _load_object(root, native[2]) != expected_collision_ledger:
        _fail("native alias collision ledger contradicts the admitted Parser type universe")

    for file_id, ordinal, path, input_hash, input_size, output_start, output_end in source_mapping_expectations:
        matches = [
            row
            for row in mappings
            if row.get("native_artifact") == native[0]
            and row.get("canonical_ids") == [file_id]
            and row.get("parser_fact_ids") == [file_id]
            and row.get("output_ordinal") == ordinal
            and row.get("output_identity") == file_id
            and row.get("source_files") == [path]
            and row.get("content_sha256") == input_hash
            and row.get("content_utf8_byte_count") == input_size
            and row.get("contributors")
            == [
                {
                    "canonical_id": file_id,
                    "entity_kind": "FILE",
                    "path": path,
                    "semantic_key": oracle.file_rows()[file_id].get("semantic_key"),
                    "source_pointer": next(
                        f"/source_files/{i}"
                        for i, item in enumerate(oracle.family("source_files"))
                        if item["id"] == file_id
                    ),
                    "contributor_ordinal": 0,
                    "source_file_ordinal": ordinal,
                    "role": "GOVERNED_SOURCE_BYTE_CONTRIBUTION",
                    "output_start_utf8_byte": output_start,
                    "output_end_utf8_byte": output_end,
                    "range_semantics": "HALF_OPEN_UTF8_BYTES",
                }
            ]
        ]
        if len(matches) != 1:
            _fail(f"Mo2oM lacks one exact byte contribution mapping for Parser file {file_id}")
        _claim_mapping(mappings, matches[0])
    admitted_ids = {row.canonical_id for row in entities}
    for entity in parser_types:
        admitted = entity.canonical_id in admitted_ids
        matches = [
            row
            for row in mappings
            if row.get("native_artifact") == native[0]
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("parser_fact_ids") == [entity.canonical_id]
            and (
                (admitted and "NATIVE_SIMPLE_NAME_ENTITY" in row.get("roles", []))
                or (not admitted and row.get("mapping_status") == "OMITTED")
            )
        ]
        if len(matches) != 1:
            _fail(f"Mo2oM lacks one exact admission disposition for type {entity.canonical_id}")
        _claim_mapping(mappings, matches[0])

    nested = [
        row for row in parser_types if oracle.details("TYPE")[row.canonical_id].get("nesting_kind") != "TOP_LEVEL"
    ]
    from .semantic_mappings import verify_mo2om_contributors

    verify_mo2om_contributors(oracle, mappings, entities)
    omitted = [row for row in parser_types if row.canonical_id not in admitted_ids]
    losses = _loss_rows(root)
    _assert_loss(
        losses,
        "NATIVE_DECLARATION_KIND_EXCLUDED",
        len(omitted),
        len(parser_types),
        requirement_id="MO2OM-OMITTED-DECLARATION-KINDS",
    )
    _assert_loss(
        losses,
        "PACKAGE_DECLARATION_REMOVAL",
        affected_source_files,
        len(source_order),
        requirement_id="MO2OM-GOVERNED-COMBINED-SOURCE",
    )
    _assert_loss(
        losses,
        "SCOPE_AND_DOCUMENT_MERGE",
        len(source_order) if len(source_order) > 1 else 0,
        len(source_order),
        requirement_id="MO2OM-SCOPE-DOCUMENT-MERGE",
    )
    _assert_loss(
        losses,
        "NESTED_DECLARATION_ABSORPTION",
        len(nested),
        len(parser_types),
        requirement_id="MO2OM-NESTED-DECLARATION-ABSORPTION",
    )
    _assert_loss(
        losses,
        "DUPLICATE_COLLISION",
        affected,
        len(entities),
        requirement_id="MO2OM-NATIVE-ALIAS-BIJECTION",
    )
    if removed_line_count != sum(len(cast(list[Any], row["removed_lines"])) for row in expected_files):
        _fail("internal Mo2oM removal accounting is inconsistent")
    _assert_entity_order(root, entities, kind="TYPE", collision_ids=collision_ids)
    _assert_coverage(
        root,
        candidate=len(parser_types),
        admitted=len(entities),
        excluded=len(omitted),
        isolated=0,
        native_rows=len(by_alias),
    )


def _catalog(oracle: _Oracle, family: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for ordinal, raw in enumerate(oracle.family(family)):
        identity = next(
            (
                raw.get(field)
                for field in ("id", "entity_id", "canonical_id")
                if isinstance(raw.get(field), str) and raw.get(field)
            ),
            None,
        )
        if not isinstance(identity, str):
            continue
        if identity in result:
            _fail(f"duplicate {family} identity while reconstructing pointers: {identity}")
        result[identity] = {
            "source_pointer": f"/{family}/{ordinal}",
            "semantic_key": raw.get("semantic_key"),
            "span": dict(raw["span"]) if isinstance(raw.get("span"), Mapping) else {},
        }
    return result


def _extension_catalog(oracle: _Oracle, family: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for wrapper_ordinal, wrapper in enumerate(oracle.extension_payloads()):
        payload = wrapper.get("payload") if isinstance(wrapper, Mapping) else None
        rows = payload.get(family) if isinstance(payload, Mapping) else None
        if not isinstance(rows, list):
            continue
        for ordinal, raw in enumerate(rows):
            if not isinstance(raw, Mapping):
                continue
            identity = next(
                (
                    raw.get(field)
                    for field in ("id", "entity_id", "canonical_id")
                    if isinstance(raw.get(field), str) and raw.get(field)
                ),
                None,
            )
            if not isinstance(identity, str):
                continue
            if identity in result:
                _fail(f"duplicate {family} extension identity: {identity}")
            result[identity] = {
                "source_pointer": f"/extensions/{wrapper_ordinal}/payload/{family}/{ordinal}",
                "semantic_key": raw.get("semantic_key"),
                "span": dict(raw["span"]) if isinstance(raw.get("span"), Mapping) else {},
            }
    return result


def _fact_text(fact: Mapping[str, Any]) -> str:
    for field in ("exact_source_slice", "raw_text"):
        value = fact.get(field)
        if isinstance(value, str) and value:
            return value
    return ""


def _fact_identity(fact: Mapping[str, Any]) -> str:
    for field in ("id", "entity_id", "canonical_id"):
        value = fact.get(field)
        if isinstance(value, str) and value:
            return value
    _fail("MAGNET document component lacks Parser identity")


def _magnet_owned_facts(
    oracle: _Oracle,
    node_ids: Sequence[str],
    facts: Sequence[dict[str, Any]],
    *,
    comments: bool,
) -> dict[str, list[dict[str, Any]]]:
    admitted = set(node_ids)
    grouped: dict[str, list[dict[str, Any]]] = {canonical_id: [] for canonical_id in node_ids}
    for fact in facts:
        candidates: list[str] = []
        if comments:
            status = fact.get("association_status")
            if status in {"FILE_OWNED", "UNRESOLVED"}:
                continue
            for field in ("doc_target_id", "containment_owner_id"):
                value = fact.get(field)
                if isinstance(value, str) and value:
                    candidates.append(value)
            adjacent = fact.get("adjacency_target_ids")
            if status == "OWNED" and isinstance(adjacent, Sequence) and not isinstance(adjacent, (str, bytes)):
                candidates.extend(value for value in adjacent if isinstance(value, str) and value)
        else:
            value = fact.get("target_id")
            if isinstance(value, str) and value:
                candidates.append(value)
        for owner in sorted(set(candidates) & admitted, key=_utf8):
            grouped[owner].append(fact)
    for rows in grouped.values():
        rows.sort(key=_fact_key)
    return grouped


def _magnet_documents(
    oracle: _Oracle,
    entities: Sequence[_Entity],
) -> tuple[list[dict[str, Any]], Sequence[dict[str, Any]], Sequence[dict[str, Any]]]:
    node_ids = [entity.canonical_id for entity in entities]
    lexical_facts = oracle.family("lexical_facts")
    comment_facts = oracle.family("comment_facts")
    lexical = _magnet_owned_facts(oracle, node_ids, lexical_facts, comments=False)
    comments = _magnet_owned_facts(oracle, node_ids, comment_facts, comments=True)
    type_by_id = {entity.canonical_id: entity for entity in oracle.entities("TYPE")}
    documents: list[dict[str, Any]] = []
    for entity in entities:
        components: list[dict[str, Any]] = []
        parser_ids = [entity.canonical_id]
        if entity.exact_source_slice:
            components.append(
                {
                    "kind": "EXECUTABLE_SLICE",
                    "fact_id": entity.canonical_id,
                    "text": entity.exact_source_slice,
                    "span": entity.span,
                }
            )
        for kind, rows in (("LEXICAL", lexical[entity.canonical_id]), ("COMMENT", comments[entity.canonical_id])):
            for fact in rows:
                text = _fact_text(fact)
                if not text:
                    continue
                identity = _fact_identity(fact)
                components.append(
                    {
                        "kind": kind,
                        "fact_id": identity,
                        "text": text,
                        "span": dict(fact["span"]) if isinstance(fact.get("span"), Mapping) else {},
                    }
                )
                parser_ids.append(identity)
        document_text = "\n".join(str(component["text"]) for component in components)
        owner = type_by_id.get(entity.owner_id or oracle.owner_type_id(entity.canonical_id) or "")
        documents.append(
            {
                "canonical_id": entity.canonical_id,
                "qualified_type": (owner.qualified_name or owner.native_alias) if owner is not None else "",
                "signature": entity.signature or entity.semantic_key,
                "owner_id": entity.owner_id or (owner.canonical_id if owner is not None else ""),
                "path": entity.path,
                "span": entity.span,
                "implicit": entity.implicit,
                "origin": entity.origin,
                "source_slice": entity.exact_source_slice,
                "document": document_text,
                "document_hash": _sha256(document_text.encode("utf-8")),
                "parser_fact_ids": sorted(set(parser_ids), key=_utf8),
                "components": components,
            }
        )
    return documents, lexical_facts, comment_facts


def _read_adjacency(root: Path, relative: str) -> npt.NDArray[np.float64]:
    path = _artifact(root, relative)
    with zipfile.ZipFile(path) as archive:
        if archive.namelist() != [_NPZ_MEMBER]:
            _fail("adjacency NPZ must contain exactly adjacency.npy")
        info = archive.getinfo(_NPZ_MEMBER)
        if info.date_time != (1980, 1, 1, 0, 0, 0) or info.compress_type != zipfile.ZIP_STORED:
            _fail("adjacency NPZ metadata contradicts deterministic storage")
        with archive.open(info) as source, tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b") as spool:
            shutil.copyfileobj(source, spool, length=1024 * 1024)
            spool.seek(0)
            matrix = np.load(spool, allow_pickle=False)
    if (
        matrix.dtype != np.dtype("<f8")
        or matrix.ndim != 2
        or matrix.shape[0] != matrix.shape[1]
        or not matrix.flags.c_contiguous
    ):
        _fail("adjacency matrix dtype/shape/order contradicts the contract")
    return cast(npt.NDArray[np.float64], matrix)


def _one_mapping(
    mappings: Sequence[Mapping[str, Any]],
    predicate: Any,
    label: str,
) -> Mapping[str, Any]:
    matches = [row for row in mappings if predicate(row)]
    if len(matches) != 1:
        _fail(f"expected one exact mapping for {label}, observed {len(matches)}")
    _claim_mapping(mappings, matches[0])
    return matches[0]


def _verify_magnet_mappings(
    mappings: Sequence[Mapping[str, Any]],
    entities: Sequence[_Entity],
    excluded_entities: Sequence[_Entity],
    documents: Sequence[Mapping[str, Any]],
    occurrences: Sequence[_Call],
    excluded_calls: Sequence[_Call],
    relation_catalog: Mapping[str, Mapping[str, Any]],
) -> None:
    axes = {entity.canonical_id: ordinal for ordinal, entity in enumerate(entities)}
    for ordinal, (entity, document) in enumerate(zip(entities, documents, strict=True)):
        _one_mapping(
            mappings,
            lambda row, entity=entity, ordinal=ordinal: row.get("native_artifact") == "nodes.csv"
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("native_pointer") == f"/nodes/{ordinal}"
            and row.get("source_pointer") == entity.source_pointer
            and row.get("transformation_ids") == ["MAGNET-NODES-001"]
            and row.get("roles") == ["EXECUTABLE_NODE"]
            and any(
                item.get("native_row_ordinal") == ordinal and item.get("native_axis_ordinal") == ordinal
                for item in row.get("contributors", [])
                if isinstance(item, Mapping)
            ),
            f"MAGNET node {entity.canonical_id}",
        )
        _one_mapping(
            mappings,
            lambda row, entity=entity, ordinal=ordinal, document=document: row.get("native_artifact")
            == "method-documents.jsonl"
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("parser_fact_ids") == document.get("parser_fact_ids")
            and row.get("native_pointer") == f"/records/{ordinal}"
            and row.get("source_pointer") == entity.source_pointer
            and row.get("content_sha256") == document.get("document_hash")
            and row.get("content_utf8_byte_count") == len(str(document.get("document", "")).encode("utf-8"))
            and row.get("transformation_ids") == ["MAGNET-DOCUMENTS-001"]
            and len(row.get("contributors", [])) == len(cast(Sequence[Any], document.get("components", []))),
            f"MAGNET document {entity.canonical_id}",
        )
        _one_mapping(
            mappings,
            lambda row, entity=entity, ordinal=ordinal: row.get("native_artifact") == "adjacency.npz"
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("native_location") == f"axis:{ordinal};row-and-column"
            and row.get("roles") == ["ADJACENCY_ROW_AXIS", "ADJACENCY_COLUMN_AXIS"]
            and row.get("output_ordinal") == ordinal
            and row.get("output_identity") == entity.canonical_id
            and row.get("semantic_keys") == [entity.semantic_key]
            and row.get("source_pointer") == entity.source_pointer,
            f"MAGNET adjacency axis {entity.canonical_id}",
        )
        _one_mapping(
            mappings,
            lambda row, entity=entity, ordinal=ordinal: row.get("native_artifact") == "adapted-runner-contract.json"
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("mapping_status") == "UNSUPPORTED"
            and row.get("roles") == ["KDM_NATIVE_TARGET_ABSENT"]
            and row.get("native_location") == f"kdm-native-target:null;axis:{ordinal}"
            and any(
                item.get("native_target") is None and bool(item.get("null_reason"))
                for item in row.get("contributors", [])
                if isinstance(item, Mapping)
            ),
            f"MAGNET KDM-null disposition {entity.canonical_id}",
        )
        if not document.get("document"):
            _one_mapping(
                mappings,
                lambda row, entity=entity, ordinal=ordinal: row.get("native_artifact") == "method-documents.jsonl"
                and row.get("canonical_ids") == [entity.canonical_id]
                and row.get("native_location") == f"empty-record:{ordinal}"
                and row.get("roles") == ["EMPTY_EXECUTABLE_DOCUMENT"]
                and row.get("output_ordinal") == ordinal,
                f"MAGNET empty document {entity.canonical_id}",
            )

    for ordinal, occurrence in enumerate(occurrences):
        parser_ids = sorted(set(occurrence.parser_fact_ids), key=_utf8)
        expected_pointer = str(relation_catalog[occurrence.relation_id]["source_pointer"])
        row = _one_mapping(
            mappings,
            lambda row,
            occurrence=occurrence,
            ordinal=ordinal,
            parser_ids=parser_ids,
            expected_pointer=expected_pointer: row.get("native_artifact") == "occurrences.csv"
            and row.get("canonical_ids") == [occurrence.source_id, occurrence.target_id]
            and row.get("parser_fact_ids") == parser_ids
            and row.get("native_pointer") == f"/occurrences/{ordinal}"
            and row.get("native_location")
            == f"row:{ordinal};source-axis:{axes[occurrence.source_id]};target-axis:{axes[occurrence.target_id]}"
            and row.get("transformation_ids") == ["MAGNET-OCCURRENCES-001", "MAGNET-ADJACENCY-001"]
            and row.get("source_pointer") == expected_pointer,
            f"MAGNET accepted occurrence {ordinal}",
        )
        contributors = cast(list[Any], row.get("contributors", []))
        if len(contributors) != 2 + len(parser_ids):
            _fail(f"MAGNET occurrence {ordinal} has incomplete endpoint/provenance contributors")
        if not all(isinstance(item, Mapping) and item.get("occurrence_ordinal") == ordinal for item in contributors):
            _fail(f"MAGNET occurrence {ordinal} contributor ordinals are not exact")

    by_pair: dict[tuple[str, str], list[_Call]] = defaultdict(list)
    for occurrence in occurrences:
        if occurrence.source_id != occurrence.target_id:
            pair = tuple(sorted((occurrence.source_id, occurrence.target_id), key=_utf8))
            by_pair[cast(tuple[str, str], pair)].append(occurrence)
    for pair, rows in by_pair.items():
        first, second = axes[pair[0]], axes[pair[1]]
        fact_ids = sorted({value for row in rows for value in row.parser_fact_ids}, key=_utf8)
        _one_mapping(
            mappings,
            lambda row, pair=pair, fact_ids=fact_ids, first=first, second=second: row.get("native_artifact")
            == "adjacency.npz"
            and row.get("canonical_ids") == list(pair)
            and row.get("parser_fact_ids") == fact_ids
            and row.get("native_location") == f"cells:{first},{second};{second},{first}"
            and row.get("roles") == ["SYMMETRIC_NONZERO_ADJACENCY_PAIR"],
            f"MAGNET adjacency pair {pair}",
        )
    self_by_id: dict[str, list[_Call]] = defaultdict(list)
    for occurrence in occurrences:
        if occurrence.source_id == occurrence.target_id:
            self_by_id[occurrence.source_id].append(occurrence)
    for canonical_id, rows in self_by_id.items():
        axis = axes[canonical_id]
        fact_ids = sorted({value for row in rows for value in row.parser_fact_ids}, key=_utf8)
        _one_mapping(
            mappings,
            lambda row, canonical_id=canonical_id, fact_ids=fact_ids, axis=axis: row.get("native_artifact")
            == "adjacency.npz"
            and row.get("canonical_ids") == [canonical_id]
            and row.get("parser_fact_ids") == fact_ids
            and row.get("native_location") == f"removed-diagonal-cell:{axis},{axis}"
            and row.get("roles") == ["SELF_PAIR_REMOVED_FROM_ADJACENCY"],
            f"MAGNET self-pair removal {canonical_id}",
        )
    for entity in excluded_entities:
        _one_mapping(
            mappings,
            lambda row, entity=entity: row.get("native_artifact") == "nodes.csv"
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("mapping_status") == "OMITTED"
            and row.get("roles") == ["IMPLICIT_METHOD_INITIALIZER_EXCLUSION"],
            f"MAGNET excluded initializer {entity.canonical_id}",
        )
    for ordinal, call in enumerate(sorted(excluded_calls, key=lambda row: _utf8(row.relation_id))):
        canonical_ids = list(dict.fromkeys((call.source_id, call.target_id)))
        parser_ids = sorted(set(call.parser_fact_ids), key=_utf8)
        _one_mapping(
            mappings,
            lambda row, ordinal=ordinal, canonical_ids=canonical_ids, parser_ids=parser_ids: row.get("native_artifact")
            == "occurrences.csv"
            and row.get("native_location") == f"omitted-endpoint-outside-node-universe:{ordinal}"
            and row.get("canonical_ids") == canonical_ids
            and row.get("parser_fact_ids") == parser_ids
            and row.get("mapping_status") == "OMITTED"
            and row.get("roles") == ["TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE"],
            f"MAGNET excluded occurrence {call.relation_id}",
        )


def _verify_magnet(
    root: Path,
    manifest: Mapping[str, Any],
    oracle: _Oracle,
    mappings: Sequence[Mapping[str, Any]],
) -> None:
    native = ("nodes.csv", "occurrences.csv", "method-documents.jsonl", "adjacency.npz", "adapted-runner-contract.json")
    _require_emitted(manifest, "magnet")
    _assert_native_artifacts(manifest, native)
    if manifest.get("treatment_id") != "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1":
        _fail("MAGNET package does not preserve the explicit Parser-FRDG ablation identity")
    parser_executables = oracle.entities("EXECUTABLE")
    entities = [
        row
        for row in parser_executables
        if row.executable_kind == "CONSTRUCTOR" or (row.executable_kind in {None, "METHOD"} and not row.implicit)
    ]
    entities.sort(key=lambda row: _utf8(row.canonical_id))
    admitted_ids = {row.canonical_id for row in entities}
    excluded_entities = [row for row in parser_executables if row.canonical_id not in admitted_ids]
    documents, _, _ = _magnet_documents(oracle, entities)
    expected_nodes = [
        {
            "canonical_id": entity.canonical_id,
            "qualified_type": str(document["qualified_type"]),
            "signature": str(document["signature"]),
            "owner_id": str(document["owner_id"]),
            "path": entity.path,
            "start_utf8_byte": str(entity.span.get("start_utf8_byte", entity.start_utf8_byte)),
            "end_utf8_byte": str(entity.span.get("end_utf8_byte", entity.start_utf8_byte)),
            "implicit": str(entity.implicit).lower(),
            "origin": entity.origin,
            "document_hash": str(document["document_hash"]),
        }
        for entity, document in zip(entities, documents, strict=True)
    ]
    observed_nodes = _load_csv(
        root,
        native[0],
        (
            "canonical_id",
            "qualified_type",
            "signature",
            "owner_id",
            "path",
            "start_utf8_byte",
            "end_utf8_byte",
            "implicit",
            "origin",
            "document_hash",
        ),
    )
    if observed_nodes != expected_nodes:
        _fail("nodes.csv contradicts the exact Parser executable universe/order/documents")
    if _load_jsonl(root, native[2]) != documents:
        _fail("method-documents.jsonl contradicts independent Parser document assembly")

    try:
        raw_calls, carrier_rows = _calls(oracle)
    except _InvalidParserEvidence as error:
        _verify_invalid(root, manifest, error, native)
        return
    excluded_calls = [
        row
        for row in raw_calls
        if row.kind in _INVOCATION_KINDS and (row.source_id not in admitted_ids or row.target_id not in admitted_ids)
    ]
    occurrences = [
        row
        for row in raw_calls
        if row.kind in _INVOCATION_KINDS and row.source_id in admitted_ids and row.target_id in admitted_ids
    ]
    occurrences.sort(
        key=lambda row: (
            _utf8(row.source_id),
            _utf8(row.target_id),
            _utf8(row.kind),
            tuple(_utf8(value) for value in sorted(set(row.parser_fact_ids), key=_utf8)),
            _utf8(str(row.span.get("file_id", ""))),
            int(row.span.get("start_utf8_byte", -1)),
        )
    )
    axes = {entity.canonical_id: ordinal for ordinal, entity in enumerate(entities)}
    expected_occurrences: list[dict[str, str]] = []
    for ordinal, occurrence in enumerate(occurrences):
        parser_ids = sorted(set(occurrence.parser_fact_ids), key=_utf8)
        occurrence_id = _stable_id(
            "occurrence",
            occurrence.source_id,
            occurrence.target_id,
            occurrence.kind,
            *parser_ids,
            json.dumps(occurrence.span, sort_keys=True, separators=(",", ":")),
        )
        expected_occurrences.append(
            {
                "occurrence_ordinal": str(ordinal),
                "occurrence_id": occurrence_id,
                "source": occurrence.source_id,
                "target": occurrence.target_id,
                "source_axis_ordinal": str(axes[occurrence.source_id]),
                "target_axis_ordinal": str(axes[occurrence.target_id]),
                "direction": "DIRECTED_SOURCE_TO_TARGET",
                "invocation_kind": occurrence.kind,
                "parser_fact_ids": json.dumps(parser_ids, ensure_ascii=False, separators=(",", ":")),
                "source_span": json.dumps(occurrence.span, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            }
        )
    observed_occurrences = _load_csv(
        root,
        native[1],
        (
            "occurrence_ordinal",
            "occurrence_id",
            "source",
            "target",
            "source_axis_ordinal",
            "target_axis_ordinal",
            "direction",
            "invocation_kind",
            "parser_fact_ids",
            "source_span",
        ),
    )
    if observed_occurrences != expected_occurrences:
        _fail("occurrences.csv contradicts directed Parser occurrence identity/order/multiplicity")

    adjacency = np.zeros((len(entities), len(entities)), dtype=np.dtype("<f8"), order="C")
    for occurrence in occurrences:
        source = axes[occurrence.source_id]
        target = axes[occurrence.target_id]
        if source != target:
            adjacency[source, target] = 1.0
            adjacency[target, source] = 1.0
    observed_adjacency = _read_adjacency(root, native[3])
    _assert_matrix(observed_adjacency, adjacency, native[3])
    if not np.array_equal(observed_adjacency, observed_adjacency.T):
        _fail("MAGNET adjacency is not symmetric")
    if not np.logical_or(observed_adjacency == 0.0, observed_adjacency == 1.0).all():
        _fail("MAGNET adjacency is not binary")
    if np.any(np.diag(observed_adjacency) != 0.0):
        _fail("MAGNET adjacency diagonal is not exactly zero")

    pair_counts = Counter((row.source_id, row.target_id) for row in occurrences)
    directed_nonself = {pair for pair in pair_counts if pair[0] != pair[1]}
    undirected_nonself = {tuple(sorted((source, target), key=_utf8)) for source, target in directed_nonself}
    self_occurrences = [row for row in occurrences if row.source_id == row.target_id]
    unique_self = {row.source_id for row in self_occurrences}
    reciprocal = {
        tuple(sorted((source, target), key=_utf8))
        for source, target in directed_nonself
        if (target, source) in directed_nonself
    }
    alias_members: dict[str, list[tuple[int, _Entity]]] = defaultdict(list)
    absent_aliases = []
    owners = {row.canonical_id: row for row in oracle.entities("TYPE")}
    for ordinal, entity in enumerate(entities):
        owner = owners.get(entity.owner_id or oracle.owner_type_id(entity.canonical_id) or "")
        alias = (
            f"{owner.qualified_name}.{entity.simple_name}"
            if owner is not None and owner.qualified_name and entity.simple_name
            else None
        )
        if alias is None:
            absent_aliases.append(entity.canonical_id)
        else:
            alias_members[alias].append((ordinal, entity))
    alias_collisions = [
        {
            "dotted_alias": alias,
            "canonical_ids": [entity.canonical_id for _, entity in members],
            "native_axis_ordinals": [ordinal for ordinal, _ in members],
        }
        for alias, members in sorted(alias_members.items(), key=lambda item: _utf8(item[0]))
        if len(members) > 1
    ]
    empty_count = sum(not row["document"] for row in documents)
    expected_runner = {
        "schema_version": "magnet-parser-frdg-runner-contract-v3",
        "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
        "treatment_id": "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1",
        "node_identity": "canonical executable ID",
        "artifacts": {
            "nodes": native[0],
            "occurrences": native[1],
            "documents": native[2],
            "adjacency": native[3],
        },
        "adjacency_contract": {
            "shape": [len(entities), len(entities)],
            "dtype": "little-endian float64",
            "values": [0, 1],
            "symmetric": True,
            "self_occurrence_diagonal_retained": False,
            "diagonal_policy": "ZERO_DIAGONAL_SELF_OCCURRENCES_RETAINED_ONLY_IN_OCCURRENCE_LEDGER",
            "npz_members": [_NPZ_MEMBER],
            "accepted_occurrence_count": len(occurrences),
            "unique_directed_pair_count": len(pair_counts),
            "unique_undirected_nonself_pair_count": len(undirected_nonself),
            "repeated_occurrence_count": sum(count - 1 for count in pair_counts.values()),
            "self_occurrence_count": len(self_occurrences),
            "unique_self_pair_count": len(unique_self),
            "removed_diagonal_pair_count": len(unique_self),
            "reciprocal_undirected_pair_count": len(reciprocal),
            "direction_collapse_count": len(reciprocal),
            "multiplicity_collapse_count": sum(
                count - 1 for (source, target), count in pair_counts.items() if source != target
            ),
            "axis_alias_collision_groups": alias_collisions,
            "dotted_alias_policy": "OWNER_QUALIFIED_NAME_DOT_EXECUTABLE_SIMPLE_NAME_NO_SIGNATURE_DISPLAY_ONLY",
            "dotted_alias_absent_canonical_ids": absent_aliases,
        },
        "document_contract": {
            "ordering": "nodes.csv canonical executable order",
            "sources": ["explicit executable source slice", "linked lexical facts", "linked comment facts"],
            "hash": "sha256 of UTF-8 LF-joined component text",
            "document_count": len(documents),
            "empty_document_count": empty_count,
        },
        "runner_responsibilities": [
            "tokenizer/model execution",
            "Word2Vec or other feature construction",
            "N-by-100 feature matrix and graph_data.npz assembly",
            "DMoN training, K candidates, selection, decomposition output, and metrics",
        ],
        "prohibited_adapter_outputs": ["KDM/XMI", "fabricated feature matrix", "graph_data.npz", "trained model"],
    }
    if _load_object(root, native[4]) != expected_runner:
        _fail("adapted-runner-contract.json contradicts the exact MAGNET occurrence/document metrics")

    relation_catalog = _catalog(oracle, "relations")
    _verify_magnet_mappings(
        mappings,
        entities,
        excluded_entities,
        documents,
        occurrences,
        excluded_calls,
        relation_catalog,
    )
    for collision in alias_collisions:
        identifiers = cast(list[str], collision["canonical_ids"])
        row = _one_mapping(
            mappings,
            lambda row, collision=collision, identifiers=identifiers: row.get("roles")
            == ["DOTTED_ALIAS_COLLISION_GROUP"]
            and row.get("canonical_ids") == identifiers
            and row.get("parser_fact_ids") == identifiers
            and row.get("native_location") == f"dotted-alias-collision:{collision['dotted_alias']}"
            and row.get("mapping_status") == "COLLISION",
            "MAGNET dotted alias collision",
        )
        contributors = row.get("contributors", [])
        if len(contributors) != len(identifiers) or any(
            item.get("canonical_id") != identifier
            or item.get("native_axis_ordinal") != axes[identifier]
            or item.get("dotted_alias") != collision["dotted_alias"]
            for item, identifier in zip(contributors, identifiers, strict=True)
        ):
            _fail("MAGNET collision contributors contradict exact canonical members/axes")
    excluded_kinds = sorted(
        [row for row in raw_calls if row.kind not in _INVOCATION_KINDS], key=lambda row: _utf8(row.relation_id)
    )
    for ordinal, call in enumerate(excluded_kinds):
        _one_mapping(
            mappings,
            lambda row, ordinal=ordinal, call=call: row.get("roles") == ["NONSELECTED_INVOCATION_KIND"]
            and row.get("native_artifact") == "occurrences.csv"
            and row.get("native_location") == f"omitted-nonselected-invocation-kind:{ordinal}"
            and row.get("canonical_ids") == list(dict.fromkeys((call.source_id, call.target_id)))
            and row.get("parser_fact_ids") == sorted(set(call.parser_fact_ids), key=_utf8)
            and row.get("source_pointer") == relation_catalog[call.relation_id]["source_pointer"]
            and row.get("mapping_status") == "OMITTED",
            f"MAGNET nonselected invocation {call.relation_id}",
        )
    losses = _loss_rows(root)
    _assert_loss(
        losses,
        "NONSELECTED_INVOCATION_KIND",
        len(excluded_kinds),
        len(raw_calls),
        requirement_id="MAGNET-CARRIER-KIND-EXCLUSION",
    )
    from .semantic_mappings import verify_magnet_contributors

    verify_magnet_contributors(oracle, mappings, entities, documents, occurrences)
    _carrier_loss(losses, carrier_rows, "MAGNET-ENDPOINT-REJECTION-WEAK")
    _assert_loss(
        losses,
        "TREATMENT_ENDPOINT_OUTSIDE_NODE_UNIVERSE",
        len(excluded_calls),
        len(raw_calls),
        requirement_id="MAGNET-ENDPOINT-REJECTION-UNIVERSE",
    )
    _assert_loss(
        losses,
        "IMPLICIT_METHOD_INITIALIZER_EXCLUDED",
        len(excluded_entities),
        len(parser_executables),
        requirement_id="MAGNET-INITIALIZER-EXCLUSION",
    )
    _assert_loss(
        losses,
        "DIRECTION_AND_MULTIPLICITY_COLLAPSE",
        len(occurrences),
        len(occurrences),
        requirement_id="MAGNET-DIRECTION-MULTIPLICITY-COLLAPSE",
    )
    _assert_loss(
        losses,
        "SELF_OCCURRENCE_COLLAPSE",
        len(self_occurrences),
        len(occurrences),
        requirement_id="MAGNET-SELF-OCCURRENCE-POLICY",
    )
    _assert_loss(
        losses,
        "DOCUMENT_NATIVE_EMBEDDING_PARITY_UNVERIFIED",
        empty_count,
        len(documents),
        requirement_id="MAGNET-DOCUMENT-NATIVE-EMBEDDING-PARITY",
    )
    isolate_ids = _isolate_ids(adjacency, entities)
    _assert_entity_order(root, entities, kind="EXECUTABLE", isolated_ids=isolate_ids)
    _assert_coverage(
        root,
        candidate=len(parser_executables),
        admitted=len(entities),
        excluded=len(excluded_entities),
        isolated=len(isolate_ids),
        native_rows=len(entities),
    )


def _verify_monoembed(
    root: Path,
    manifest: Mapping[str, Any],
    oracle: _Oracle,
    mappings: Sequence[Mapping[str, Any]],
) -> None:
    subject_id = _string(_as_mapping(manifest.get("subject"), "run subject").get("subject_id"), "subject_id")
    relative = f"analysis/{subject_id}/typeData.json"
    parser_types = oracle.entities("TYPE")
    raw_ordinals: dict[str, int] = {}
    for ordinal, raw in enumerate(oracle.family("entities")):
        identity = raw.get("id")
        if not isinstance(identity, str) or not identity:
            continue
        if identity in raw_ordinals:
            error = _InvalidParserEvidence("duplicate canonical entity identity while indexing MonoEmbed pointers")
            _verify_invalid(root, manifest, error, (relative,))
            return
        raw_ordinals[identity] = ordinal
    missing = [entity.canonical_id for entity in parser_types if entity.canonical_id not in raw_ordinals]
    if missing:
        error = _InvalidParserEvidence(
            "canonical type identity is absent from the entities array",
            fact_id=missing[0],
        )
        _verify_invalid(root, manifest, error, (relative,))
        return
    omitted = [entity for entity in parser_types if entity.qualified_name is None or not entity.qualified_name.strip()]
    admitted = [entity for entity in parser_types if entity not in omitted]
    missing_slice = next(
        (entity for entity in admitted if not entity.exact_source_slice or not entity.exact_source_slice.strip()),
        None,
    )
    if missing_slice is not None:
        message = f"named canonical type {missing_slice.canonical_id} has no exact nonempty declaration slice"
        error = _InvalidParserEvidence(
            message,
            fact_id=missing_slice.canonical_id,
            diagnostic={
                "code": "MONOEMBED_TYPE_DOCUMENT_ABSENT",
                "reason_code": "CANONICAL_TYPE_SLICE_ABSENT",
                "source_id": missing_slice.canonical_id,
                "target_id": None,
                "source_file": missing_slice.path,
                "source_document": oracle.index.contract.canonical_path.relative_to(
                    oracle.index.contract.root
                ).as_posix(),
                "parser_family": "entities",
                "fact_id": missing_slice.canonical_id,
                "fact_kind": "TYPE",
                "source_pointer": f"/entities/{raw_ordinals[missing_slice.canonical_id]}/exact_source_slice",
                "resolution_status": None,
                "endpoint_id": missing_slice.canonical_id,
                "expected_kind": "TYPE",
                "observed_kind": "TYPE",
                "source_span": missing_slice.span,
                "message": message,
            },
        )
        _verify_invalid(root, manifest, error, (relative,))
        return
    qualified_names = [cast(str, entity.qualified_name) for entity in admitted]
    if len(qualified_names) != len(set(qualified_names)):
        if manifest.get("terminal") != _NON_BIJECTIVE:
            _fail("MonoEmbed composite identity collides but terminal is not NON_BIJECTIVE_ENTITY_MAPPING")
        if _artifact(root, relative, required=False).exists():
            _fail("non-bijective MonoEmbed package contains typeData.json")
        failure = _load_object(root, "structured-failure.json")
        if failure.get("terminal") != _NON_BIJECTIVE:
            _fail("MonoEmbed collision is not preserved by the structured terminal")
        return

    _require_emitted(manifest, "monoembed")
    _assert_native_artifacts(manifest, (relative,))
    expected = [
        {
            "serviceName": "NO_NAME_FOUND_0",
            "fullName": cast(str, entity.qualified_name),
            "content": entity.exact_source_slice,
        }
        for entity in admitted
    ]
    if _load_array(root, relative) != expected:
        _fail("MonoEmbed typeData.json contradicts exact Parser qualified names or declaration slices")
    for ordinal, entity in enumerate(admitted):
        source_pointer = f"/entities/{raw_ordinals[entity.canonical_id]}/exact_source_slice"
        composite = f"NO_NAME_FOUND_0\x1f{entity.qualified_name}"
        content_hash = _sha256(entity.exact_source_slice.encode("utf-8"))
        row = _one_mapping(
            mappings,
            lambda row,
            entity=entity,
            ordinal=ordinal,
            source_pointer=source_pointer,
            composite=composite,
            content_hash=content_hash: row.get("native_artifact") == relative
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("parser_fact_ids") == [entity.canonical_id]
            and row.get("native_location") == f"record:{ordinal}"
            and row.get("native_pointer") == f"/{ordinal}"
            and row.get("source_pointer") == source_pointer
            and row.get("output_ordinal") == ordinal
            and row.get("output_identity") == composite
            and row.get("composite_identity") == composite
            and row.get("content_sha256") == content_hash
            and row.get("source_slice_sha256") == content_hash
            and row.get("content_utf8_byte_count") == len(entity.exact_source_slice.encode("utf-8"))
            and row.get("semantic_keys") == [entity.semantic_key]
            and row.get("source_files") == [entity.path]
            and row.get("roles") == ["TYPE_DOCUMENT"]
            and row.get("transformation_ids") == ["MONOEMBED-TYPE-001"],
            f"MonoEmbed output row {ordinal}",
        )
        contributors = row.get("contributors")
        expected_contributor = {
            "canonical_id": entity.canonical_id,
            "entity_kind": "TYPE",
            "nesting_kind": entity.nesting_kind,
            "path": entity.path,
            "role": "EXACT_TYPE_DECLARATION_SLICE",
            "semantic_key": entity.semantic_key,
            "source_pointer": source_pointer,
            "native_record_ordinal": ordinal,
            "span": entity.span,
            "qualified_name": entity.qualified_name,
            "contributor_ordinal": 0,
        }
        if (
            contributors != [expected_contributor]
            or oracle.resolve_pointer(source_pointer) != entity.exact_source_slice
        ):
            _fail(f"MonoEmbed row {ordinal} does not map its exact Parser array slice")
    for entity in omitted:
        source_pointer = f"/entities/{raw_ordinals[entity.canonical_id]}"
        row = _one_mapping(
            mappings,
            lambda row, entity=entity, source_pointer=source_pointer: row.get("native_artifact") == relative
            and row.get("canonical_ids") == [entity.canonical_id]
            and row.get("parser_fact_ids") == [entity.canonical_id]
            and row.get("native_location") == "OMITTED_NULL_QUALIFIED_NAME"
            and row.get("mapping_status") == "OMITTED"
            and row.get("source_pointer") == source_pointer
            and row.get("candidate_denominator") == len(parser_types)
            and row.get("omission_severity") == "S3_HIGH"
            and row.get("roles") == ["QUALIFIED_NAME_ABSENT"]
            and row.get("transformation_ids") == ["MONOEMBED-TYPE-001"],
            f"MonoEmbed omitted type {entity.canonical_id}",
        )
        if row.get("native_pointer") is not None or row.get("output_ordinal") is not None:
            _fail(f"MonoEmbed omitted type {entity.canonical_id} falsely claims an output location")
        expected_contributor = {
            "canonical_id": entity.canonical_id,
            "entity_kind": "TYPE",
            "nesting_kind": entity.nesting_kind,
            "path": entity.path,
            "role": "OMITTED_ANONYMOUS_OR_UNNAMED_TYPE",
            "semantic_key": entity.semantic_key,
            "span": entity.span,
            "qualified_name": entity.qualified_name,
            "contributor_ordinal": 0,
            "source_pointer": source_pointer,
            "native_record_ordinal": None,
        }
        if row.get("contributors") != [expected_contributor]:
            _fail("MonoEmbed omitted declaration loses exact contributor metadata")

    losses = _loss_rows(root)
    _assert_loss(
        losses,
        "ANONYMOUS_OR_QUALIFIED_NAME_NULL_TYPE_EXCLUDED",
        len(omitted),
        len(parser_types),
        requirement_id="ME-R01",
    )
    for requirement, loss_type in (
        ("ME-R02", "COMPOSITE_IDENTITY_COLLISION"),
        ("ME-R03", "TYPE_DOCUMENT_SLICE_LOSS"),
        ("ME-R08", "TYPE_DOCUMENT_ORDER_LOSS"),
    ):
        _assert_loss(losses, loss_type, 0, len(admitted), requirement_id=requirement)
    _assert_loss(
        losses,
        "SENTINEL_SERVICE_NAME_CONVENTION",
        len(admitted),
        len(admitted),
        requirement_id="ME-R10",
    )
    _assert_entity_order(root, admitted, kind="TYPE")
    _assert_coverage(
        root,
        candidate=len(parser_types),
        admitted=len(admitted),
        excluded=len(omitted),
        isolated=0,
        native_rows=len(admitted),
    )


def _dcp_kind(annotation: Mapping[str, Any]) -> str | None:
    resolution = annotation.get("annotation_type")
    if not isinstance(resolution, Mapping):
        return None
    descriptor = resolution.get("descriptor")
    target = resolution.get("target")
    if (
        not isinstance(descriptor, str)
        or resolution.get("attempted") is not True
        or resolution.get("status") not in _RESOLVED_ANNOTATION_STATES
        or not isinstance(target, Mapping)
        or target.get("descriptor") != descriptor
    ):
        return None
    return next((kind for kind, descriptors in _JPA_DESCRIPTORS.items() if descriptor in descriptors), None)


def _dcp_name(annotation: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]] | None:
    annotation_type = annotation.get("annotation_type")
    descriptor = annotation_type.get("descriptor") if isinstance(annotation_type, Mapping) else None
    members = annotation.get("member_values")
    if not isinstance(members, Sequence) or isinstance(members, (str, bytes)):
        return None
    matches: list[tuple[str, Mapping[str, Any]]] = []
    for member in members:
        if not isinstance(member, Mapping) or member.get("member_name") != "name" or member.get("origin") != "EXPLICIT":
            continue
        normalized = member.get("normalized_value")
        resolution = member.get("resolution")
        if not isinstance(normalized, Mapping) or not isinstance(resolution, Mapping):
            continue
        expected = f"{descriptor}.name()" if isinstance(descriptor, str) else None
        target = resolution.get("target")
        value = normalized.get("canonical_value")
        if (
            normalized.get("kind") == "LITERAL"
            and normalized.get("literal_kind") == "STRING"
            and isinstance(value, str)
            and bool(value)
            and resolution.get("attempted") is True
            and resolution.get("status") in _RESOLVED_ANNOTATION_STATES
            and resolution.get("descriptor") == expected
            and isinstance(target, Mapping)
            and target.get("descriptor") == expected
        ):
            matches.append((value, member))
    return matches[0] if len(matches) == 1 else None


def _dcp_bijection_error(values: Sequence[tuple[str, str]], label: str) -> str | None:
    exact: dict[str, str] = {}
    folded: dict[str, tuple[str, str]] = {}
    for value, canonical_id in values:
        previous = exact.get(value)
        if previous is not None and previous != canonical_id:
            return f"{label} exact-name collision: {value!r}"
        exact[value] = canonical_id
        prior = folded.get(value.casefold())
        if prior is not None and prior != (value, canonical_id):
            return f"{label} Unicode-casefold collision: {prior[0]!r}, {value!r}"
        folded[value.casefold()] = (value, canonical_id)
    return None


def _dcp_annotation_record(
    annotation: Mapping[str, Any],
    annotation_ordinal: Mapping[int, int],
    member_ordinal: Mapping[tuple[int, int], int],
) -> dict[str, Any]:
    members = annotation.get("member_values")
    member_rows = (
        [member for member in members if isinstance(member, Mapping)]
        if isinstance(members, Sequence) and not isinstance(members, (str, bytes))
        else []
    )
    annotation_pointer = f"/annotation_facts/{annotation_ordinal[id(annotation)]}"
    serialized_members: list[dict[str, Any]] = []
    for member in member_rows:
        normalized = member.get("normalized_value")
        resolution = member.get("resolution")
        serialized_members.append(
            {
                "annotation_id": str(annotation.get("id", "")),
                "annotation_descriptor": (
                    annotation.get("annotation_type", {}).get("descriptor")
                    if isinstance(annotation.get("annotation_type"), Mapping)
                    else None
                ),
                "annotation_source_pointer": annotation_pointer,
                "member_source_pointer": (
                    f"{annotation_pointer}/member_values/{member_ordinal[(id(annotation), id(member))]}"
                ),
                "member_name": member.get("member_name"),
                "member_origin": member.get("origin"),
                "member_resolution_status": resolution.get("status") if isinstance(resolution, Mapping) else None,
                "raw_value": member.get("raw_value", member.get("raw_expression")),
                "canonical_value": normalized.get("canonical_value") if isinstance(normalized, Mapping) else None,
            }
        )
    return {
        "annotation_id": str(annotation.get("id", "")),
        "resolved_kind": _dcp_kind(annotation),
        "source_pointer": annotation_pointer,
        "span": dict(annotation["span"]) if isinstance(annotation.get("span"), Mapping) else {},
        "members": serialized_members,
    }


def _pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _verify_source_view(
    root: Path,
    subject_id: str,
    oracle: _Oracle,
    mappings: Sequence[Mapping[str, Any]],
) -> list[str]:
    source_roots = {str(row.get("id")): row.get("build_unit_id") for row in oracle.family("source_roots")}
    scope = {
        str(row.get("path")): str(row.get("inclusion_state", "UNKNOWN")) for row in oracle.family("scope_decisions")
    }
    source_sequence = oracle.family("source_files")
    selected: list[tuple[int, dict[str, Any]]] = [
        (ordinal, {"path": row.get("path")} if oracle._selected_storage else row)
        for ordinal, row in enumerate(source_sequence)
        if row.get("inclusion_state") == "INCLUDED" and row.get("source_set_role") == "PRODUCTION"
    ]
    selected.sort(key=lambda item: _utf8(str(item[1].get("path", ""))))
    records: list[dict[str, Any]] = []
    paths: list[str] = []
    folded: set[str] = set()
    for raw_ordinal, row in selected:
        if oracle._selected_storage:
            row = source_sequence[raw_ordinal]
        source_path = _string(row.get("path"), "DCP source path").replace("\\", "/")
        if source_path.casefold() in folded:
            _fail(f"DCP source paths collide under case folding: {source_path}")
        folded.add(source_path.casefold())
        encoded = _string(row.get("original_content_base64"), f"source {source_path} bytes")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise SemanticVerificationError(f"invalid original source bytes for {source_path}") from exc
        digest = _sha256(data)
        if row.get("original_byte_length") != len(data) or row.get("original_hash") != digest:
            _fail(f"DCP original source custody contradicts Parser evidence: {source_path}")
        file_id = _string(row.get("id"), f"source {source_path} id")
        materialized = f"governed-source-view/{source_path}"
        record = {
            "canonical_file_id": file_id,
            "source_path": source_path,
            "materialized_path": materialized,
            "original_sha256": digest,
            "materialized_sha256": digest,
            "encoding": str(row.get("encoding")),
            "original_byte_length": len(data),
            "source_root_id": str(row.get("source_root_id")),
            "build_unit_id": source_roots.get(str(row.get("source_root_id"))),
            "source_set_role": "PRODUCTION",
            "inclusion_state": "INCLUDED",
            "scope_terminal": scope.get(source_path, "INCLUDED"),
            "byte_preserving": True,
        }
        records.append(record)
        paths.append(materialized)
        if _artifact(root, materialized).read_bytes() != data:
            _fail(f"DCP governed source view is not byte-preserving: {source_path}")
        source_pointer = f"/source_files/{raw_ordinal}"
        content_size = len(data)
        _one_mapping(
            mappings,
            lambda mapping,
            file_id=file_id,
            materialized=materialized,
            source_pointer=source_pointer,
            digest=digest,
            content_size=content_size: mapping.get("native_artifact") == materialized
            and mapping.get("canonical_ids") == [file_id]
            and mapping.get("parser_fact_ids") == [file_id]
            and mapping.get("roles") == ["GOVERNED_SOURCE_FILE"]
            and mapping.get("source_pointer") == source_pointer
            and mapping.get("content_sha256") == digest
            and mapping.get("content_utf8_byte_count") == content_size,
            f"DCP governed source file {file_id}",
        )
    expected_manifest = {
        "schema_version": "m2m-source-view-manifest-v1",
        "subject_id": subject_id,
        "records": records,
    }
    if _load_object(root, "source-view-manifest.json") != expected_manifest:
        _fail("DCP source-view manifest contradicts Parser source custody")
    return paths


def _verify_data_centric(
    root: Path,
    manifest: Mapping[str, Any],
    oracle: _Oracle,
    mappings: Sequence[Mapping[str, Any]],
) -> None:
    subject_id = _string(_as_mapping(manifest.get("subject"), "run subject").get("subject_id"), "subject_id")
    type_rows = oracle.entities("TYPE")
    field_rows = oracle.entities("FIELD")
    types = {row.canonical_id: row for row in type_rows}
    annotations = oracle.family("annotation_facts")
    annotation_ordinals = {id(row): ordinal for ordinal, row in enumerate(annotations)}
    member_ordinals: dict[tuple[int, int], int] = {}
    for annotation in annotations:
        members = annotation.get("member_values")
        if isinstance(members, Sequence) and not isinstance(members, (str, bytes)):
            for ordinal, member in enumerate(members):
                if isinstance(member, Mapping):
                    member_ordinals[(id(annotation), id(member))] = ordinal
    by_kind: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for annotation in annotations:
        kind = _dcp_kind(annotation)
        target = annotation.get("target_id")
        if kind is not None and isinstance(target, str):
            by_kind[kind][target].append(annotation)
    for annotation_targets in by_kind.values():
        for annotation_rows in annotation_targets.values():
            annotation_rows.sort(key=lambda row: (_span_start(row.get("span")), _utf8(str(row.get("id", "")))))
    entity_ids = sorted((value for value in by_kind["Entity"] if value in types), key=_utf8)
    owned_fields: dict[str, list[_Entity]] = defaultdict(list)
    for field in field_rows:
        owner = oracle.owner_type_id(field.canonical_id)
        if owner is not None:
            owned_fields[owner].append(field)
    for owner_fields in owned_fields.values():
        owner_fields.sort(
            key=lambda row: (
                row.source_order_ordinal if row.source_order_ordinal is not None else _MAX_ORDINAL,
                row.start_utf8_byte,
                _utf8(row.canonical_id),
            )
        )

    defects: list[dict[str, Any]] = []

    def defect(
        code: str,
        terminal: str,
        requirement: str,
        *,
        entity_id: str | None = None,
        field_id: str | None = None,
        fact_ids: Sequence[str] = (),
    ) -> None:
        defects.append(
            {
                "code": code,
                "terminal": terminal,
                "requirement": requirement,
                "entity_id": entity_id,
                "field_id": field_id,
                "parser_fact_ids": list(fact_ids),
            }
        )

    gates: list[dict[str, Any]] = []
    for entity_id in entity_ids:
        entity = types[entity_id]
        local_start = len(defects)
        entity_annotations = list(by_kind["Entity"].get(entity_id, []))
        if len(entity_annotations) != 1:
            defect(
                "DCP_EXPLICIT_ORM_ENTITY_IDENTITY_NON_UNIQUE",
                _UNSUPPORTED,
                f"exactly one exact resolved Entity annotation for canonical type {entity_id}",
                entity_id=entity_id,
                fact_ids=[str(row.get("id", "")) for row in entity_annotations],
            )
        table_rows = list(by_kind["Table"].get(entity_id, []))
        named_tables = [(row, _dcp_name(row)) for row in table_rows]
        named_tables = [(row, pair) for row, pair in named_tables if pair is not None]
        table_annotation: dict[str, Any] | None = None
        table_member: Mapping[str, Any] | None = None
        table_name: str | None = None
        if len(table_rows) == 1 and len(named_tables) == 1:
            table_annotation = named_tables[0][0]
            pair = cast(tuple[str, Mapping[str, Any]], named_tables[0][1])
            table_name, table_member = pair
        else:
            defect(
                "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT",
                _UNSUPPORTED,
                f"exactly one explicit @Table.name for canonical type {entity_id}",
                entity_id=entity_id,
                fact_ids=[str(row.get("id", "")) for row in table_rows],
            )
        columns: list[tuple[str, _Entity, dict[str, Any], Mapping[str, Any], list[dict[str, Any]]]] = []
        joins: list[tuple[str, _Entity, dict[str, Any], Mapping[str, Any]]] = []
        primary_keys: list[tuple[str, _Entity, dict[str, Any], dict[str, Any], Mapping[str, Any]]] = []
        field_gates: list[dict[str, Any]] = []
        for field in owned_fields.get(entity_id, []):
            column_rows = list(by_kind["Column"].get(field.canonical_id, []))
            join_rows = list(by_kind["JoinColumn"].get(field.canonical_id, []))
            id_rows = list(by_kind["Id"].get(field.canonical_id, []))
            missing_requirements: list[str] = []
            named_columns = [(row, _dcp_name(row)) for row in column_rows]
            named_columns = [(row, pair) for row, pair in named_columns if pair is not None]
            named_joins = [(row, _dcp_name(row)) for row in join_rows]
            named_joins = [(row, pair) for row, pair in named_joins if pair is not None]
            if (
                len(column_rows) > 1
                or len(named_columns) != len(column_rows)
                or len(join_rows) > 1
                or len(named_joins) != len(join_rows)
            ):
                requirement = f"complete explicit Column/JoinColumn identity for canonical field {field.canonical_id}"
                missing_requirements.append(requirement)
                defect(
                    "DCP_EXPLICIT_COLUMN_IDENTITY_ABSENT",
                    _UNSUPPORTED,
                    requirement,
                    entity_id=entity_id,
                    field_id=field.canonical_id,
                    fact_ids=[str(row.get("id", "")) for row in [*column_rows, *join_rows]],
                )
            if id_rows and (len(id_rows) != 1 or len(named_columns) != 1):
                requirement = f"co-targeted explicit @Id and @Column.name for canonical field {field.canonical_id}"
                missing_requirements.append(requirement)
                defect(
                    "DCP_EXPLICIT_PK_IDENTITY_ABSENT",
                    _UNSUPPORTED,
                    requirement,
                    entity_id=entity_id,
                    field_id=field.canonical_id,
                    fact_ids=[str(row.get("id", "")) for row in [*id_rows, *column_rows]],
                )
            for row, raw_pair in named_columns:
                name, member = cast(tuple[str, Mapping[str, Any]], raw_pair)
                columns.append((name, field, row, member, id_rows))
            for row, raw_pair in named_joins:
                name, member = cast(tuple[str, Mapping[str, Any]], raw_pair)
                joins.append((name, field, row, member))
            if len(id_rows) == 1 and len(named_columns) == 1:
                column, raw_pair = named_columns[0]
                name, member = cast(tuple[str, Mapping[str, Any]], raw_pair)
                primary_keys.append((name, field, id_rows[0], column, member))
            field_gates.append(
                {
                    "field": field,
                    "column_rows": column_rows,
                    "join_rows": join_rows,
                    "id_rows": id_rows,
                    "missing_requirements": missing_requirements,
                    "evidence_status": "EXPLICIT_ANNOTATION_EVIDENCE"
                    if column_rows or join_rows or id_rows
                    else "NO_EXPLICIT_COLUMN_JOIN_OR_ID",
                    "explicit_column_identity_valid": len(column_rows) == 1 and len(named_columns) == 1,
                }
            )
        if not primary_keys:
            requirement = f"at least one co-targeted explicit primary-key identity for canonical type {entity_id}"
            defect(
                "DCP_EXPLICIT_PK_IDENTITY_ABSENT",
                _UNSUPPORTED,
                requirement,
                entity_id=entity_id,
                fact_ids=[str(row.get("id", "")) for gate in field_gates for row in gate["id_rows"]],
            )
        if table_name is not None:
            for values, label, ids_for_defect in (
                (
                    [(name, field.canonical_id) for name, field, *_ in columns],
                    f"{table_name} column",
                    [str(row.get("id", "")) for _, _, row, _, _ in columns],
                ),
                (
                    [(name, field.canonical_id) for name, field, *_ in joins],
                    f"{table_name} foreign key",
                    [str(row.get("id", "")) for _, _, row, _ in joins],
                ),
            ):
                if _dcp_bijection_error(values, label) is not None:
                    defect(
                        "DCP_COLUMN_IDENTITY_NON_BIJECTIVE",
                        _NON_BIJECTIVE,
                        f"case-sensitive and Unicode-casefold-bijective {'Column' if ' column' in label else 'JoinColumn'} identity in table {table_name}",
                        entity_id=entity_id,
                        fact_ids=ids_for_defect,
                    )
        gates.append(
            {
                "entity": entity,
                "entity_annotations": entity_annotations,
                "table_rows": table_rows,
                "table_annotation": table_annotation,
                "table_member": table_member,
                "table_name": table_name,
                "field_gates": field_gates,
                "columns": columns,
                "joins": joins,
                "primary_keys": primary_keys,
                "locally_complete": len(defects) == local_start,
            }
        )
    valid_gates_before_sort = [gate for gate in gates if gate["table_name"] is not None]
    table_collision = _dcp_bijection_error(
        [(str(gate["table_name"]), gate["entity"].canonical_id) for gate in valid_gates_before_sort],
        "table",
    )
    if table_collision is not None:
        defect(
            "DCP_TABLE_IDENTITY_NON_BIJECTIVE",
            _NON_BIJECTIVE,
            "case-sensitive and Unicode-casefold-bijective table identity",
            fact_ids=[
                str(gate["table_annotation"].get("id", ""))
                for gate in valid_gates_before_sort
                if isinstance(gate["table_annotation"], Mapping)
            ],
        )
    gates.sort(
        key=lambda gate: (
            _utf8(gate["entity"].semantic_key),
            _utf8(gate["entity"].canonical_id),
            _utf8(str(gate["table_name"] or "")),
        )
    )
    if not entity_ids:
        defect(
            "DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT",
            _UNSUPPORTED,
            "at least one exact resolved explicit JPA Entity annotation",
        )
    partial_gates = [gate for gate in gates if gate["table_name"] is not None]
    success = bool(entity_ids) and not defects
    expected_terminal = (
        _EMITTED
        if success
        else (_NON_BIJECTIVE if any(row["terminal"] == _NON_BIJECTIVE for row in defects) else _UNSUPPORTED)
    )
    if manifest.get("terminal") != expected_terminal:
        _fail(f"DCP terminal contradicts the independently reconstructed mandatory gates: {expected_terminal}")

    relationship_ids = [str(row.get("id", "")) for gate in gates for _, _, row, _ in gate["joins"]]
    primary_names = [str(name) for gate in gates for name, *_ in gate["primary_keys"]]
    alias_overlaps: list[dict[str, Any]] = []
    for gate in gates:
        columns_by_fold = {name.casefold(): name for name, *_ in gate["columns"]}
        joins_by_fold = {name.casefold(): name for name, *_ in gate["joins"]}
        for folded in sorted(set(columns_by_fold) & set(joins_by_fold), key=_utf8):
            alias_overlaps.append(
                {
                    "entity_id": gate["entity"].canonical_id,
                    "table_name": gate["table_name"],
                    "column_name": columns_by_fold[folded],
                    "join_column_name": joins_by_fold[folded],
                }
            )
    inventory = _load_object(root, "dcp-evidence-inventory.json")
    if (
        inventory.get("schema_version") != DCP_EVIDENCE_CONTRACT
        or inventory.get("scientific_profile_id") != SCIENTIFIC_PROFILE_ID
        or inventory.get("subject_id") != subject_id
        or inventory.get("terminal") != expected_terminal
    ):
        _fail("DCP inventory identity/terminal contradicts the current profile")
    universes = _as_mapping(inventory.get("universes"), "DCP universes")
    expected_parser_entities = [
        {
            "canonical_id": row.canonical_id,
            "semantic_key": row.semantic_key,
            "source_pointer": row.source_pointer,
        }
        for row in type_rows
    ]
    expected_universes = {
        "parser_types": {"count": len(type_rows), "entities": expected_parser_entities},
        "explicit_orm_entities": {"count": len(entity_ids), "canonical_ids": entity_ids},
        "explicit_table_annotations": {
            "count": sum(len(gate["table_rows"]) for gate in gates),
            "annotation_ids": [str(row["id"]) for gate in gates for row in gate["table_rows"]],
            "canonical_ids": [gate["entity"].canonical_id for gate in gates if gate["table_rows"]],
        },
        "explicit_table_names": {
            "count": len(valid_gates_before_sort),
            "canonical_ids": [gate["entity"].canonical_id for gate in valid_gates_before_sort],
        },
        "entity_owned_fields": {
            "count": sum(len(gate["field_gates"]) for gate in gates),
            "canonical_ids": [field["field"].canonical_id for gate in gates for field in gate["field_gates"]],
        },
        "partial_table_evidence": {
            "count": sum(
                bool(
                    gate["table_rows"]
                    or any(
                        field["column_rows"] or field["id_rows"] or field["join_rows"] for field in gate["field_gates"]
                    )
                )
                for gate in gates
            ),
            "canonical_ids": [
                gate["entity"].canonical_id
                for gate in gates
                if gate["table_rows"]
                or any(field["column_rows"] or field["id_rows"] or field["join_rows"] for field in gate["field_gates"])
            ],
        },
        "treatment_eligible_tables": {
            "count": len(gates) if success else 0,
            "canonical_ids": [gate["entity"].canonical_id for gate in gates] if success else [],
        },
        "emitted_tables": {
            "count": len(gates) if success else 0,
            "canonical_ids": [gate["entity"].canonical_id for gate in gates] if success else [],
        },
    }
    if dict(universes) != expected_universes:
        _fail("DCP evidence universes contradict exact Parser gate reconstruction")
    expected_counts = {
        "annotation_facts_inspected": len(annotations),
        "entity_owned_fields": sum(len(gate["field_gates"]) for gate in gates),
        "inspected_entity_owned_fields": sum(len(gate["field_gates"]) for gate in gates),
        "fields_without_explicit_column_join_or_id": sum(
            field["evidence_status"] == "NO_EXPLICIT_COLUMN_JOIN_OR_ID"
            for gate in gates
            for field in gate["field_gates"]
        ),
        **{
            f"exact_{name}_annotations": sum(len(field[key]) for gate in gates for field in gate["field_gates"])
            for name, key in (("column", "column_rows"), ("id", "id_rows"), ("join_column", "join_rows"))
        },
        **{
            f"{name}_annotated_fields": sum(bool(field[key]) for gate in gates for field in gate["field_gates"])
            for name, key in (("column", "column_rows"), ("id", "id_rows"), ("join_column", "join_rows"))
        },
        "valid_explicit_column_fields": sum(
            field["explicit_column_identity_valid"] for gate in gates for field in gate["field_gates"]
        ),
        "exact_entity_annotations": sum(len(gate["entity_annotations"]) for gate in gates),
        "exact_table_annotations": sum(len(gate["table_rows"]) for gate in gates),
        "explicit_column_names": sum(len(gate["columns"]) for gate in gates),
        "co_targeted_primary_keys": len(primary_names),
        "explicit_join_column_names": len(relationship_ids),
        "global_repeated_primary_key_name_entities": sum(
            count for count in Counter(primary_names).values() if count > 1
        ),
        "same_table_column_join_alias_overlaps": len(alias_overlaps),
        "failed_mandatory_gates": len(defects),
    }
    if inventory.get("counts") != expected_counts:
        _fail("DCP inventory counts contradict exact annotation occurrences")
    defect_counts = Counter(str(row["code"]) for row in defects)
    if inventory.get("failed_mandatory_gate_counts") != dict(
        sorted(defect_counts.items(), key=lambda item: _utf8(item[0]))
    ):
        _fail("DCP defect-code multiset contradicts mandatory gate reconstruction")
    observed_defects = inventory.get("defects")
    if not isinstance(observed_defects, list) or [
        (row.get("code"), row.get("terminal"), row.get("entity_id"), row.get("field_id"), row.get("parser_fact_ids"))
        for row in observed_defects
        if isinstance(row, Mapping)
    ] != [(row["code"], row["terminal"], row["entity_id"], row["field_id"], row["parser_fact_ids"]) for row in defects]:
        _fail("DCP defect identities/order contradict mandatory gate reconstruction")
    if inventory.get("same_table_alias_overlaps") != alias_overlaps:
        _fail("DCP same-table Column/JoinColumn overlaps contradict Parser evidence")
    relationship = _as_mapping(inventory.get("relationship_semantics"), "DCP relationship semantics")
    if (
        relationship.get("observed_join_column_source_names") != len(relationship_ids)
        or relationship.get("authoritative_database_relationships") is not None
        or relationship.get("authority_status") != "UNKNOWN"
    ):
        _fail("DCP relationship evidence promotes unknown database semantics")

    observed_gates = inventory.get("gates")
    if not isinstance(observed_gates, list) or len(observed_gates) != len(gates):
        _fail("DCP gate inventory length contradicts exact Entity candidates")
    expected_data: dict[str, dict[str, Any]] = {}
    for gate_ordinal, (gate, observed_raw) in enumerate(zip(gates, observed_gates, strict=True)):
        observed = _as_mapping(observed_raw, f"DCP gate {gate_ordinal}")
        entity = cast(_Entity, gate["entity"])
        gate_defects = [row for row in defects if row["entity_id"] == entity.canonical_id]
        table_name = gate["table_name"]
        table_pointer = f"/{_pointer_token(str(table_name))}" if table_name is not None and success else None
        expected_fields: list[dict[str, Any]] = []
        for _field_ordinal, field_gate in enumerate(gate["field_gates"]):
            field = cast(_Entity, field_gate["field"])
            targets: list[str] = []
            if success and table_pointer is not None:
                for ordinal, (_, candidate, *_rest) in enumerate(gate["columns"]):
                    if candidate.canonical_id == field.canonical_id:
                        targets.append(f"{table_pointer}/columns/{ordinal}")
                for ordinal, (_, candidate, *_rest) in enumerate(gate["primary_keys"]):
                    if candidate.canonical_id == field.canonical_id:
                        targets.append(
                            f"{table_pointer}/primaryKey"
                            if len(gate["primary_keys"]) == 1
                            else f"{table_pointer}/primaryKey/{ordinal}"
                        )
                for ordinal, (_, candidate, *_rest) in enumerate(gate["joins"]):
                    if candidate.canonical_id == field.canonical_id:
                        targets.append(f"{table_pointer}/foreignKeys/{ordinal}")
            expected_fields.append(
                {
                    "canonical_id": field.canonical_id,
                    "semantic_key": field.semantic_key,
                    "source_pointer": field.source_pointer,
                    "column_annotations": [
                        _dcp_annotation_record(row, annotation_ordinals, member_ordinals)
                        for row in field_gate["column_rows"]
                    ],
                    "id_annotations": [
                        _dcp_annotation_record(row, annotation_ordinals, member_ordinals)
                        for row in field_gate["id_rows"]
                    ],
                    "join_column_annotations": [
                        _dcp_annotation_record(row, annotation_ordinals, member_ordinals)
                        for row in field_gate["join_rows"]
                    ],
                    "missing_requirements": field_gate["missing_requirements"],
                    "evidence_status": field_gate["evidence_status"],
                    "explicit_column_identity_valid": field_gate["explicit_column_identity_valid"],
                    "native_targets": targets,
                }
            )
        expected_gate = {
            "canonical_id": entity.canonical_id,
            "semantic_key": entity.semantic_key,
            "source_pointer": entity.source_pointer,
            "entity_annotations": [
                _dcp_annotation_record(row, annotation_ordinals, member_ordinals) for row in gate["entity_annotations"]
            ],
            "table_annotations": [
                _dcp_annotation_record(row, annotation_ordinals, member_ordinals) for row in gate["table_rows"]
            ],
            "explicit_table_name": table_name,
            "fields": expected_fields,
            "missing_requirements": [row["requirement"] for row in gate_defects],
            "locally_complete": gate["locally_complete"],
            "native_target": table_pointer,
        }
        if dict(observed) != expected_gate:
            _fail(f"DCP gate {gate_ordinal} contradicts exact annotations, members, or native targets")
        if success:
            primary_names_for_gate = [str(name) for name, *_ in gate["primary_keys"]]
            expected_data[str(table_name)] = {
                "columns": [name for name, *_ in gate["columns"]],
                "primaryKey": (
                    primary_names_for_gate[0] if len(primary_names_for_gate) == 1 else primary_names_for_gate
                ),
                "foreignKeys": [name for name, *_ in gate["joins"]],
            }

    represented = {
        id(row)
        for gate in gates
        for row in [
            *gate["entity_annotations"],
            *gate["table_rows"],
            *(
                row
                for field in gate["field_gates"]
                for key in ("column_rows", "id_rows", "join_rows")
                for row in field[key]
            ),
        ]
    }
    outside = []
    entity_pointers = {str(row["id"]): f"/entities/{ordinal}" for ordinal, row in enumerate(oracle.family("entities"))}
    for annotation in annotations:
        if _dcp_kind(annotation) is not None and id(annotation) not in represented:
            target_id = str(annotation["target_id"])
            raw_target = oracle.entity_rows().get(target_id)
            outside.append(
                {
                    "annotation": _dcp_annotation_record(annotation, annotation_ordinals, member_ordinals),
                    "target_canonical_id": target_id,
                    "target_kind": raw_target.get("kind") if raw_target else None,
                    "target_source_pointer": entity_pointers.get(target_id),
                    "rejection_reason": "EXACT_JPA_ANNOTATION_OUTSIDE_ENTITY_OWNED_TREATMENT_TARGETS",
                }
            )
    if inventory.get("outside_treatment_annotations") != outside:
        _fail("DCP out-of-treatment annotation inventory contradicts raw exact JPA facts")
    from .semantic_mappings import verify_dcp_mappings

    verify_dcp_mappings(root, oracle, mappings, inventory)

    losses = _loss_rows(root)
    _assert_loss(
        losses,
        "GLOBAL_PRIMARY_KEY_NAME_COLLISION",
        sum(count for count in Counter(primary_names).values() if count > 1),
        len(primary_names),
        requirement_id="DCP-PK-NAME-COLLISION",
    )
    _assert_loss(
        losses,
        "COLUMN_JOINCOLUMN_ALIAS_AGGREGATION",
        len(alias_overlaps),
        len(relationship_ids),
        requirement_id="DCP-SAME-TABLE-ALIAS-AGGREGATION",
    )
    if success:
        raw_expected = json.dumps(expected_data, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        if _artifact(root, "data.json").read_bytes() != raw_expected.encode("utf-8") + b"\n":
            _fail("DCP data.json values or scientifically significant insertion order contradict Parser evidence")
        source_paths = _verify_source_view(root, subject_id, oracle, mappings)
        expected_native = ["data.json", "dcp-evidence-inventory.json", "source-view-manifest.json", *source_paths]
        _assert_native_artifacts(manifest, expected_native)
        emitted = [cast(_Entity, gate["entity"]) for gate in gates]
        _assert_entity_order(root, emitted, kind="TYPE")
        _assert_coverage(
            root,
            candidate=len(entity_ids),
            admitted=len(emitted),
            excluded=0,
            isolated=0,
            native_rows=len(emitted),
        )
    else:
        _assert_native_artifacts(manifest, ("structured-failure.json", "dcp-evidence-inventory.json"))
        for prohibited in ("data.json", "source-view-manifest.json", "governed-source-view"):
            if _artifact(root, prohibited, required=False).exists():
                _fail(f"DCP failed terminal contains prohibited partial native artifact: {prohibited}")
        priority = {
            "DCP_TABLE_IDENTITY_NON_BIJECTIVE": 0,
            "DCP_COLUMN_IDENTITY_NON_BIJECTIVE": 1,
            "DCP_EXPLICIT_ORM_ENTITY_IDENTITY_NON_UNIQUE": 2,
            "DCP_EXPLICIT_TABLE_IDENTITY_ABSENT": 3,
            "DCP_EXPLICIT_COLUMN_IDENTITY_ABSENT": 4,
            "DCP_EXPLICIT_PK_IDENTITY_ABSENT": 5,
            "DCP_EXPLICIT_ORM_ENTITY_UNIVERSE_ABSENT": 6,
        }
        primary = min(
            defects,
            key=lambda row: (
                priority.get(str(row["code"]), 99),
                _utf8(str(row.get("entity_id") or "")),
                _utf8(str(row.get("field_id") or "")),
            ),
        )
        failure = _load_object(root, "structured-failure.json")
        if failure.get("terminal") != expected_terminal or failure.get("code") != primary["code"]:
            _fail("DCP structured failure does not preserve deterministic primary defect disposition")
        partial_entities = sorted(
            [cast(_Entity, gate["entity"]) for gate in partial_gates],
            key=lambda entity: (
                _utf8(entity.path),
                entity.start_utf8_byte,
                _utf8(entity.semantic_key),
                _utf8(entity.canonical_id),
            ),
        )
        _assert_entity_order(root, partial_entities, kind="TYPE" if partial_entities else "NONE")
        _assert_coverage(
            root,
            candidate=len(entity_ids),
            admitted=len(partial_entities),
            excluded=max(0, len(entity_ids) - len(partial_entities)),
            isolated=0,
            native_rows=None,
        )


def _verify_upstream_scope(root: Path, oracle: _Oracle) -> None:
    contract = oracle.index.contract
    declared = contract.semantic.get("path_scope_ledger_path")
    if not isinstance(declared, str):
        _fail("full verification requires the authenticated Parser path-scope ledger")
    scope_path = contract.root / declared
    scope_path.resolve(strict=True).relative_to(contract.root.resolve())
    raw = scope_path.read_bytes()
    scope = json.loads(raw)
    ledger = scope.get("ledger", {})
    if (
        scope.get("artifact_version") != "java-path-scope-package-v1"
        or ledger.get("contract_version") != "java-path-scope-v1"
    ):
        _fail("unrecognized Parser discovery scope contract")
    terminals = (
        "ADMITTED_PRODUCTION",
        "EXCLUDED_DORMANT",
        "EXCLUDED_GENERATED",
        "EXCLUDED_OPERATIONAL",
        "EXCLUDED_SHARED_OR_AUXILIARY",
        "EXCLUDED_TEST",
        "RESOLUTION_ONLY",
        "SCOPE_UNRESOLVED",
        "UNSUPPORTED_SOURCE_ROLE",
    )
    entries = ledger["entries"]
    paths = [row["path"] for row in entries]
    counted = Counter(row["terminal"] for row in entries)
    counts = {terminal: counted[terminal] for terminal in terminals}
    if (
        len(set(paths)) != len(paths)
        or set(counted) - set(terminals)
        or counts != ledger.get("terminal_counts")
        or ledger.get("discovered_java_paths") != len(entries)
        or ledger.get("conserved") is not True
    ):
        _fail("Parser discovery scope does not conserve exact raw path terminals")
    production = {row["path"] for row in entries if row["terminal"] == "ADMITTED_PRODUCTION"}
    actual_sources = {
        row["path"]
        for row in oracle.family("source_files")
        if row.get("inclusion_state") == "INCLUDED" and row.get("source_set_role") == "PRODUCTION"
    }
    if production != actual_sources:
        _fail("Parser production source-file inventory contradicts upstream path admission")
    expected = {
        "status": "MEASURED",
        "declared_path": declared,
        "sha256": _sha256(raw),
        "discovered_java_paths": len(entries),
        "terminal_counts": counts,
        "admitted_production_paths": len(production),
        "excluded_paths": len(entries) - len(production),
        "reason": "Adapter coverage is relative to the Parser production scope; upstream discovery exclusions are counted here, separately from method-specific entity candidates.",
    }
    if _coverage(root).get("upstream_scope") != expected:
        _fail("coverage upstream_scope contradicts independent Parser path-ledger reconstruction")


def _verify_atomic_claims(
    root: Path, manifest: Mapping[str, Any], oracle: _Oracle, mappings: list[dict[str, Any]]
) -> dict[str, Any]:
    from ..registry import get_method
    from .requirements import build_requirement_status_inventory, derive_requirement_summary
    from .scientific import build_scientific_claim
    from .semantic_observations import reconstruct_requirement_observations

    method = str(manifest["method"])
    terminal = str(manifest["terminal"])
    failure_reason = None
    if (root / "structured-failure.json").is_file():
        failure_reason = _load_object(root, "structured-failure.json")["message"]
    metrics = reconstruct_requirement_observations(root, dict(manifest), oracle, mappings)
    oracle.requirement_observations = metrics
    expected = build_requirement_status_inventory(
        method_key=method,
        subject_id=str(manifest["subject"]["subject_id"]),
        terminal=terminal,
        evidence_metrics=metrics,
        failure_reason=failure_reason,
    )
    if _load_object(root, "requirement-status.json") != expected:
        actual = _load_object(root, "requirement-status.json")["entries"]
        differences = [
            row["requirement_id"] for row, observed in zip(expected["entries"], actual, strict=False) if row != observed
        ]
        _fail(f"atomic statuses contradict independent carrier observations: {differences}")
    summary = derive_requirement_summary(expected["entries"], terminal)
    coverage = _coverage(root)
    if coverage.get("requirement_summary") != summary:
        _fail("coverage requirement summary contradicts independently derived atoms")
    losses = _loss_rows(root)
    if terminal == _INVALID:
        for row in losses:
            if (
                row["affected_count"] is not None
                or row["denominator"] is not None
                or row["evidence_basis"] != "UNKNOWN"
            ):
                _fail("invalid Parser loss amounts must remain null and not evaluated")
        if any(
            coverage.get(key) != 0
            for key in ("adapter_admitted_entities", "isolated_entities", "collision_affected_entities")
        ):
            _fail("invalid Parser input cannot invent native entity populations")
        if (
            coverage["parser_candidate_entities"] != len(oracle.entities("TYPE"))
            or coverage["adapter_excluded_entities"] != coverage["parser_candidate_entities"]
        ):
            _fail("invalid Parser diagnostic candidate inventory contradicts raw TYPE records")
    # Matrix loss populations are reconstructed by verify_loss_measurements,
    # which runs before this claim reconciliation; TYPE count is not a universal denominator.
    claim = build_scientific_claim(
        method=method,
        spec=get_method(method),
        terminal=terminal,
        parser_candidate_entities=coverage["parser_candidate_entities"],
        adapter_admitted_entities=coverage["adapter_admitted_entities"],
        native_row_expectations=coverage["native_row_expectations"],
        collision_affected_entities=coverage["collision_affected_entities"],
        loss_entries=losses,
    )
    for dimension, category in (("projection", False), ("native_condition_gap", True)):
        field = "projection_loss_max" if dimension == "projection" else "native_condition_gap_max"
        maximum = summary[field]
        candidates = [
            row["evidence_basis"]
            for row in expected["entries"]
            if (row["input_category"] == "NATIVE_GAP") == category and row["observed_severity"] == maximum
        ]
        claim[field] = maximum
        claim[
            "projection_loss_evidence_basis" if dimension == "projection" else "native_condition_gap_evidence_basis"
        ] = candidates[0] if candidates else "UNKNOWN"
    claim["projection_loss_reason"] = (
        "Derived from the exact per-run atomic requirement dispositions; the loss ledger supplies supporting rows."
    )
    claim["native_condition_gap_reason"] = (
        "Derived from the exact per-run native-gap requirement dispositions; unknown and not-evaluated states are explicit."
    )
    for field, value in claim.items():
        if manifest.get(field) != value or coverage.get(field) != value:
            _fail(f"scientific scalar {field} contradicts independent reconstruction")
    if failure_reason is not None:
        failure = _load_object(root, "structured-failure.json")
        failed = sorted(
            (
                row["requirement_id"]
                for row in expected["entries"]
                if row["disposition"] not in {"SATISFIED", "NOT_APPLICABLE"}
            ),
            key=_utf8,
        )
        if failure.get("failed_requirement_ids") != failed or failure.get("loss_ids") != [
            row["loss_id"] for row in losses
        ]:
            _fail("structured failure is not bound to the complete independent atomic/loss inventory")
    return summary


def _canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode("utf8")


def _typed_matrix_evidence(matrix: npt.NDArray[np.float64], ids: list[str]) -> dict[str, Any]:
    value = np.ascontiguousarray(matrix, dtype="<f8")
    header = {"column_axis": ids, "dtype": "<f8", "order": "C", "row_axis": ids, "shape": list(value.shape)}
    digest = hashlib.sha256(b"M2M-TYPED-MATRIX-V1\n" + _canonical_bytes(header))
    content = hashlib.sha256()
    view = value.data.cast("B")
    for start in range(0, len(view), 1024 * 1024):
        digest.update(view[start : start + 1024 * 1024])
        content.update(view[start : start + 1024 * 1024])
    return {
        "shape": list(value.shape),
        "dtype": "<f8",
        "order": "C",
        "typed_matrix_sha256": digest.hexdigest(),
        "value_only_sha256": content.hexdigest(),
        "value_byte_count": value.nbytes,
        "sum": int(value.sum()),
        "nonzero_count": int(np.count_nonzero(value)),
        "isolated_type_count": int(np.count_nonzero((value.sum(axis=0) + value.sum(axis=1)) == 0)),
    }


def _structural_target_evidence(oracle: _Oracle, witness: Mapping[str, Any]) -> dict[str, Any] | None:
    """Corroborate the same dangling TYPE target even when its source fails first."""

    if witness.get("parser_family") != "java_extension.structural_relations":
        return None
    matches = [
        (f"/extensions/{extension_ordinal}/payload/structural_relations/{ordinal}", raw)
        for extension_ordinal, extension in enumerate(oracle.extension_payloads())
        for ordinal, raw in enumerate(extension.get("payload", {}).get("structural_relations", []))
        if raw.get("id") == witness.get("fact_id")
    ]
    if len(matches) != 1:
        return None
    pointer, raw = matches[0]
    target_id = raw.get("resolved_target")
    if (
        pointer != witness.get("source_pointer")
        or raw.get("kind") not in _STRUCTURAL_KINDS
        or raw.get("resolution_status") != "RESOLVED_LOCAL"
        or not isinstance(target_id, str)
        or not target_id
        or target_id in oracle.entity_rows()
        or any(
            raw.get(raw_field) != witness.get(witness_field)
            for raw_field, witness_field in (
                ("id", "fact_id"),
                ("kind", "fact_kind"),
                ("source_declaration_id", "source_id"),
                ("resolved_target", "target_id"),
                ("resolution_status", "resolution_status"),
                ("span", "source_span"),
            )
        )
    ):
        return None
    return {
        **{
            field: witness.get(field)
            for field in (
                "fact_id",
                "fact_kind",
                "source_id",
                "target_id",
                "parser_family",
                "source_document",
                "source_file",
                "source_pointer",
                "source_span",
                "resolution_status",
            )
        },
        "expected_kind": "TYPE",
        "canonical_target_count": 0,
    }


def _method_evidence(
    root: Path, manifest: Mapping[str, Any], oracle: _Oracle, summary: dict[str, Any]
) -> dict[str, Any]:
    from .publication import sha256_file

    method = str(manifest["method"])
    order = _load_object(root, "entity-order-manifest.json")["entries"]
    ids = [row["canonical_id"] for row in order]
    kind = "EXECUTABLE" if method == "magnet" else "TYPE"
    candidates = [row.canonical_id for row in oracle.entities(kind)]
    result: dict[str, Any] = {
        "method": method,
        "subject_id": manifest["subject"]["subject_id"],
        "terminal": manifest["terminal"],
        "ordered_canonical_ids": ids,
        "canonical_id_axis_sha256": _sha256(b"M2M-CANONICAL-AXIS-V1\n" + _canonical_bytes(ids)),
        "excluded_canonical_ids": [identifier for identifier in candidates if identifier not in set(ids)],
        "counts": {"parser_candidates": len(candidates), "admitted_entities": len(ids)},
        "requirement_summary": summary,
        "artifacts": [
            {"path": relative, "sha256": sha256_file(root / relative), "bytes": (root / relative).stat().st_size}
            for relative in manifest["scientific_artifacts"]
        ],
    }
    if manifest["terminal"] == _INVALID:
        result["invalid_witness"] = _load_object(root, "structured-failure.json")["parser_diagnostics"]
        if method == "rldec" and oracle.invalid_evidence is not None:
            target_evidence = _structural_target_evidence(oracle, oracle.invalid_evidence.diagnostic)
            if target_evidence is not None:
                result["structural_target_evidence"] = target_evidence
        return result
    if method in {"rldec", "msextractor", "hierdec"}:
        calls, _ = _calls(oracle)
        selected = [row for row in calls if row.carrier_kind == _METHOD_CALL]
        broad = [row for row in calls if row.kind in _INVOCATION_KINDS]
        result["current_method_call"] = _typed_matrix_evidence(_directed_counts(ids, selected), ids)
        selected_mode = "selected_parser_identity" in oracle.index.contract.manifest
        if not selected_mode:
            result["historical_broad"] = _typed_matrix_evidence(_directed_counts(ids, broad), ids)
        result["counts"].update(
            {
                "selected_method_call_occurrences": len(selected),
                "historical_broad_occurrences": len(broad),
                "removed_constructor_or_enum_occurrences": len(broad) - len(selected),
            }
        )
        result["raw_resolved_local_by_exact_kind"] = dict(Counter(row.kind for row in calls))
        result["raw_resolved_local_by_carrier_kind"] = dict(Counter(row.carrier_kind for row in calls))
        result["displayed_label_axis_sha256"] = _sha256(
            b"M2M-DISPLAY-LABEL-AXIS-V1\n" + _canonical_bytes([row["native_alias"] for row in order])
        )
        if selected_mode:
            result["historical_comparison"] = "NOT_APPLICABLE"
            result["counts"]["non_method_call_occurrences"] = result["counts"].pop(
                "historical_broad_occurrences"
            ) - len(selected)
            if method == "rldec":
                structural, _ = _structural(oracle)
                combined = _directed_counts(ids, selected)
                positions = {identifier: ordinal for ordinal, identifier in enumerate(ids)}
                for fact in structural:
                    combined[positions[fact.source_type_id], positions[fact.target_type_id]] += 1.0
                result["combined_projection"] = _typed_matrix_evidence(combined, ids)
                result["structural_contributions_by_kind"] = dict(Counter(fact.kind for fact in structural))
                result["counts"]["structural_contributions"] = len(structural)
    elif method == "magnet":
        descriptor = _load_object(root, "adapted-runner-contract.json")
        result["counts"].update(
            {key: value for key, value in descriptor["adjacency_contract"].items() if type(value) is int}
        )
        result["dotted_alias_groups"] = descriptor["adjacency_contract"]["axis_alias_collision_groups"]
        result["dotted_alias_absent_canonical_ids"] = descriptor["adjacency_contract"][
            "dotted_alias_absent_canonical_ids"
        ]
        with (root / "occurrences.csv").open(encoding="utf8", newline="") as stream:
            result["occurrences"] = list(csv.DictReader(stream))
        result["documents"] = [
            {"canonical_id": row["canonical_id"], "document_hash": row["document_hash"]}
            for row in _load_jsonl(root, "method-documents.jsonl")
        ]
        calls, _ = _calls(oracle)
        result["counts"]["endpoint_excluded_occurrences"] = sum(
            row.kind in _INVOCATION_KINDS and (row.source_id not in ids or row.target_id not in ids) for row in calls
        )
        result["counts"]["kind_excluded_occurrences"] = sum(
            row.kind not in _INVOCATION_KINDS and row.source_id in ids and row.target_id in ids for row in calls
        )
    elif method == "data-centric":
        inventory = _load_object(root, "dcp-evidence-inventory.json")
        result["counts"].update(inventory["counts"])
        result["dcp_gates"] = inventory["gates"]
        result["tables"] = _load_object(root, "data.json") if manifest["terminal"] == _EMITTED else {}
    elif method == "mo2om" and manifest["terminal"] == _EMITTED:
        result["source_sha256"] = sha256_file(root / "OneFileSource.java")
        result["source_contributions"] = _load_object(root, "source-transformation-evidence.json")["files"]
    elif method == "monoembed" and manifest["terminal"] == _EMITTED:
        records = _load_array(root, f"analysis/{manifest['subject']['subject_id']}/typeData.json")
        result["content_sha256"] = [_sha256(row["content"].encode("utf8")) for row in records]
    return result


_METHOD_IDENTITIES: dict[str, tuple[str, str]] = {
    "rldec": ("RLDEC-ADAPTER-V1", "RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1"),
    "mo2om": ("MO2OM-ADAPTER-V1", "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2"),
    "msextractor": ("MSEXTRACTOR-ADAPTER-V1", "MSEX_CURR_CLASS_PARSER_ADAPTED_V1"),
    "hierdec": ("HIERDEC-ADAPTER-V1", "HIERDEC_CURR_STATIC_CLASS_PARSER_ADAPTED_V1"),
    "magnet": ("MAGNET-FRDG-ADAPTER-V1", "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1"),
    "data-centric": (
        "DCP-EXPLICIT-ORM-ADAPTER-V1",
        "DCP_PARSER_EXPLICIT_ORM_TABLE_DOCUMENT_RELATIONSHIP_LOSS_FEASIBILITY_V1",
    ),
    "monoembed": ("MONOEMBED-ADAPTER-V1", "MONOEMBED_340K_AP_PARSERDOC_ADAPTED_V1"),
}


def _verify_invalid_calls(
    root: Path, manifest: Mapping[str, Any], oracle: _Oracle, mappings: Sequence[Mapping[str, Any]], method: str
) -> None:
    try:
        _calls(oracle)
        if method == "rldec":
            _structural(oracle)
    except _InvalidParserEvidence as error:
        oracle.invalid_evidence = error
        _verify_invalid(root, manifest, error, ())
        _assert_native_artifacts(manifest, ["structured-failure.json"])
        _assert_entity_order(root, [], kind="NONE")
        if mappings:
            _fail("invalid Parser input must not publish fabricated native mappings")
    else:
        _fail("invalid Parser terminal was not reproduced from raw consumed facts")


def verify_current_method_semantics(
    run_root: str | Path,
    input_root: str | Path,
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Independently verify one current-v3 method package against Parser input.

    Method artifacts, identity order, isolate flags and complete mappings are
    checked before artifact values can be used by the independent status layer.
    """

    from .custody import assert_no_reparse_ancestors

    assert_no_reparse_ancestors(Path(run_root))
    assert_no_reparse_ancestors(Path(input_root))
    root = Path(run_root).resolve(strict=True)
    if manifest.get("schema_version") != "m2m-adapter-run-v3":
        _fail("independent method verification accepts only the current v3 run contract")
    if manifest.get("scientific_profile_id") != SCIENTIFIC_PROFILE_ID:
        _fail("run manifest does not identify the active current scientific profile")
    method = _string(manifest.get("method"), "run method")
    identity = _METHOD_IDENTITIES.get(method)
    if identity is None:
        _fail(f"unknown current method: {method}")
    if (manifest.get("adapter_id"), manifest.get("treatment_id")) != identity:
        _fail(f"{method} adapter/treatment identity contradicts the frozen method profile")
    subject = _as_mapping(manifest.get("subject"), "run subject")
    subject_id = _string(subject.get("subject_id"), "run subject_id")
    from .selected import INPUT_MODE, SelectedPackageContext

    selected_mode = manifest.get("parser", {}).get("input_mode") == INPUT_MODE
    context: Any = (
        SelectedPackageContext.open(Path(input_root).resolve(strict=True))
        if selected_mode
        else ExportContext.open(Path(input_root).resolve(strict=True))
    )
    try:
        contract = context.load_subject(subject_id)
    except ParserPackageError as exc:
        raise SemanticVerificationError(f"cannot open authenticated Parser subject: {exc}") from exc
    exact_subject = {
        "subject_id": contract.subject_id,
        "display_name": contract.manifest.get("display_name"),
        "system_kind": contract.manifest.get("system_kind"),
        "repository_identity": contract.manifest.get("repository_identity"),
        "repository_revision": contract.manifest.get("repository_revision"),
        "repository_tree": contract.manifest.get("repository_tree"),
    }
    if dict(subject) != exact_subject:
        _fail("run subject identity/revision/tree contradicts the opened Parser subject")
    parser = _as_mapping(manifest.get("parser"), "run parser identity")
    if selected_mode:
        from .governance import parser_identity_from_subject

        if dict(parser) != parser_identity_from_subject(contract):
            _fail("selected Parser provenance contradicts independently authenticated dependencies")
    semantic = contract.semantic
    if (
        parser.get("primary_repetition") != semantic.get("primary_repetition")
        or parser.get("canonical_sha256") != semantic.get("canonical_sha256")
        or parser.get("extension_sha256") != semantic.get("extension_sha256")
    ):
        _fail("run Parser repetition or authenticated bundle hashes contradict the opened input root")
    # Capture authenticated bytes before any lazy raw fact stream is consumed.
    # A later rehash must equal this state, never replace the evidence read.
    from .custody import _assert_no_reparse_chain
    from .publication import sha256_file

    dependencies = {
        contract.canonical_path,
        contract.extension_path,
        contract.package_manifest_path,
        contract.package_integrity_path,
        contract.base_schema_path,
        contract.extension_schema_path,
    }
    verified = getattr(context, "_verified", {})
    dependencies.update(contract.root / relative for relative in verified)
    if selected_mode:
        dependencies.update(context.dependencies)
    for relative in (
        ()
        if selected_mode
        else ("adapter-input-catalog.json", "export-manifest.json", "checksums.sha256", "export-integrity.json")
    ):
        if (contract.root / relative).is_file():
            dependencies.add(contract.root / relative)
    declared_scope = contract.semantic.get("path_scope_ledger_path")
    if isinstance(declared_scope, str):
        dependencies.add(contract.root / declared_scope)
    initial_inputs = {}
    for path in sorted(dependencies, key=lambda value: _utf8(value.as_posix())):
        _assert_no_reparse_chain(path)
        relative = (
            path.resolve(strict=True).as_posix()
            if selected_mode
            else path.resolve(strict=True).relative_to(Path(input_root).resolve(strict=True)).as_posix()
        )
        if selected_mode and (
            path.resolve(strict=True) not in context.dependencies
            or sha256_file(path) != context.dependencies[path.resolve(strict=True)][1]
        ):
            _fail("selected dependency was not authenticated by this verifier")
        digest = sha256_file(path)
        if relative in verified and digest != verified[relative][1]:
            _fail(f"authenticated Parser dependency changed before reconstruction: {relative}")
        initial_inputs[path] = (relative, digest)
    for path, key in ((contract.canonical_path, "canonical_sha256"), (contract.extension_path, "extension_sha256")):
        if initial_inputs[path][1] != semantic[key]:
            _fail(f"authenticated Parser bundle changed before reconstruction: {key}")
    index = SubjectIndex(contract)
    try:
        oracle = _Oracle(index)
        mappings = _mapping_rows(root, oracle)
        mapping_header = _load_object(root, "parser-native-mapping-ledger.json")
        if (
            mapping_header.get("scientific_profile_id") != SCIENTIFIC_PROFILE_ID
            or mapping_header.get("adapter_id") != identity[0]
            or mapping_header.get("treatment_id") != identity[1]
            or mapping_header.get("subject_id") != subject_id
        ):
            _fail("mapping ledger identity contradicts the run/Parser identity")
        if manifest["terminal"] == _INVALID:
            if method == "monoembed":
                _verify_monoembed(root, manifest, oracle, mappings)
                _assert_native_artifacts(manifest, ["structured-failure.json"])
                _assert_entity_order(root, [], kind="NONE")
                if mappings:
                    _fail("invalid Parser input must not publish fabricated native mappings")
            else:
                _verify_invalid_calls(root, manifest, oracle, mappings, method)
        elif method in {"rldec", "msextractor", "hierdec"}:
            _verify_matrix_method(root, manifest, oracle, mappings, method)
        elif method == "mo2om":
            _verify_mo2om(root, manifest, oracle, mappings)
        elif method == "magnet":
            _verify_magnet(root, manifest, oracle, mappings)
        elif method == "data-centric":
            _verify_data_centric(root, manifest, oracle, mappings)
        else:
            _verify_monoembed(root, manifest, oracle, mappings)
        from .semantic_mappings import verify_pointer_bindings

        verify_pointer_bindings(oracle, mappings)
        if isinstance(mappings, _MappingPopulation) and mappings.claimed != {row["mapping_id"] for row in mappings}:
            unclaimed = [row.get("roles") for row in mappings if row["mapping_id"] not in mappings.claimed]
            _fail(f"mapping population contains unaccounted extra evidence roles: {unclaimed[:5]}")
        from .semantic_operations import verify_operation_policy

        verify_operation_policy(root, manifest)
        from .semantic_losses import verify_loss_measurements

        verify_loss_measurements(root, manifest, oracle)
        _verify_upstream_scope(root, oracle)
        summary = _verify_atomic_claims(root, manifest, oracle, mappings)
        evidence = _method_evidence(root, manifest, oracle, summary)
        if selected_mode:
            evidence["input_mode"] = INPUT_MODE
            evidence["requirement_observations"] = oracle.requirement_observations
        for path, (relative, digest) in initial_inputs.items():
            _assert_no_reparse_chain(path)
            if sha256_file(path) != digest:
                _fail(f"authenticated Parser dependency changed during reconstruction: {relative}")
        evidence["parser_inputs"] = [
            {"path": relative, "sha256": digest} for relative, digest in initial_inputs.values()
        ]
        return evidence
    except ParserPackageError as exc:
        raise SemanticVerificationError(f"independent Parser reconstruction failed closed: {exc}") from exc
    finally:
        if "oracle" in locals():
            oracle.close()
        index.close()


__all__ = ["SemanticVerificationError", "verify_current_method_semantics"]
