from __future__ import annotations

import base64
import binascii
import hashlib
import os
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal

from .contracts import EntityRecord, ParserPackageError, SubjectContract
from .custody import normalize_relative_path
from .neutral_families import _NeutralFamilyCatalog
from .streaming import (
    iter_extension_family_items,
    iter_extension_payloads,
    iter_json_items,
    iter_selected_families,
)

_RESOLUTION_STATES = (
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
)
_EXTENSION_ARRAY_FAMILIES = frozenset(
    {
        "declarations",
        "structural_relations",
        "annotation_targets",
        "invocation_details",
        "native_candidate_universe",
        "coverage_families",
        "requirement_refs",
    }
)


def _byte_key(value: str) -> bytes:
    return value.encode("utf-8")


def _span_start(value: Mapping[str, Any] | None) -> int:
    if value is None:
        return 2**63 - 1
    candidate = value.get("start_utf8_byte")
    return int(candidate) if isinstance(candidate, int) and not isinstance(candidate, bool) else 2**63 - 1


def _copy_without_content(record: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value for key, value in record.items() if key not in {"original_content_base64", "canonical_utf8_text"}
    }


class SubjectIndex:
    """Bounded-memory canonical identity and fact access for one verified subject.

    Identity projections are cached, but source bodies and high-volume fact
    families are streamed on demand.  Canonical IDs remain the authority;
    aliases never participate in joins.
    """

    def __init__(self, contract: SubjectContract):
        self.contract = contract
        self._identity_loaded = False
        self._source_roots: dict[str, dict[str, Any]] = {}
        self._files: dict[str, dict[str, Any]] = {}
        self._entities: dict[str, dict[str, Any]] = {}
        self._declarations: dict[str, dict[str, Any]] = {}
        self._type_details: dict[str, dict[str, Any]] = {}
        self._executable_details: dict[str, dict[str, Any]] = {}
        self._field_details: dict[str, dict[str, Any]] = {}
        self._owner_overrides: dict[str, str] = {}
        self._type_records: tuple[EntityRecord, ...] = ()
        self._executable_records: tuple[EntityRecord, ...] = ()
        self._field_records: tuple[EntityRecord, ...] = ()
        self._records_by_id: dict[str, EntityRecord] = {}
        self._local_calls_cache: tuple[dict[str, Any], ...] | None = None
        self._structural_cache: tuple[dict[str, Any], ...] | None = None
        self._resolution_counts_cache: dict[str, int] | None = None
        self._invocation_carriers_cache: tuple[dict[str, Any], ...] | None = None
        self._neutral_catalog: _NeutralFamilyCatalog | None = None

    @contextmanager
    def neutral_families(
        self, families: Iterable[str], *, role: str, configuration: Mapping[str, Any]
    ) -> Iterator[None]:
        """Decode selected canonical families once for this synchronous operation."""
        if self._neutral_catalog is not None:
            raise ParserPackageError("nested neutral family operations are not supported")
        selected = frozenset(families)
        for family in sorted(selected):
            self._check_family(family)
        catalog = _NeutralFamilyCatalog(self.contract, selected, role, configuration)
        self._neutral_catalog = catalog
        try:
            yield
            catalog.check_current()
        finally:
            self._neutral_catalog = None
            catalog.close()

    @property
    def subject_id(self) -> str:
        return self.contract.subject_id

    def _check_family(self, family: str) -> None:
        available = self.contract.manifest.get("available_fact_families", [])
        if family not in available:
            raise ParserPackageError(f"fact family is not declared for {self.subject_id}: {family}")
        if family in _EXTENSION_ARRAY_FAMILIES - {"requirement_refs"}:
            raise ParserPackageError(f"{family} is an extension family; use iter_extension_family()")

    def iter_family(self, family: str) -> Iterator[dict[str, Any]]:
        self._check_family(family)
        if self._neutral_catalog is not None and family in self._neutral_catalog.families:
            yield from self._neutral_catalog.records(family)
            return
        for value in iter_json_items(self.contract.canonical_path, family):
            if not isinstance(value, Mapping):
                raise ParserPackageError(f"canonical family {family} contains a non-object value")
            yield dict(value)

    def iter_extension_payloads(self) -> Iterator[dict[str, Any]]:
        yield from iter_extension_payloads(self.contract.extension_path)

    def iter_extension_family(self, family: str) -> Iterator[Any]:
        if family not in _EXTENSION_ARRAY_FAMILIES:
            raise ParserPackageError(f"unknown Java extension family: {family}")
        yield from iter_extension_family_items(self.contract.extension_path, family)

    def _ensure_identity(self) -> None:
        if self._identity_loaded:
            return
        selected = {
            "source_roots",
            "source_files",
            "entities",
            "java_types",
            "executables",
            "fields",
        }
        for family, raw_value in iter_selected_families(self.contract.canonical_path, selected):
            if not isinstance(raw_value, Mapping):
                raise ParserPackageError(f"canonical identity family {family} contains a non-object")
            value = dict(raw_value)
            if family == "source_roots":
                identifier = value.get("id")
                if not isinstance(identifier, str) or identifier in self._source_roots:
                    raise ParserPackageError("duplicate/missing source-root ID")
                self._source_roots[identifier] = value
            elif family == "source_files":
                identifier = value.get("id")
                if not isinstance(identifier, str) or identifier in self._files:
                    raise ParserPackageError("duplicate/missing source-file ID")
                path = normalize_relative_path(str(value.get("path")))
                metadata = _copy_without_content(value)
                metadata["path"] = path
                self._files[identifier] = metadata
            elif family == "entities":
                identifier = value.get("id")
                if not isinstance(identifier, str) or identifier in self._entities:
                    raise ParserPackageError("duplicate/missing entity ID")
                self._entities[identifier] = value
            elif family == "java_types":
                identifier = value.get("entity_id")
                if not isinstance(identifier, str) or identifier in self._type_details:
                    raise ParserPackageError("duplicate/missing java-type entity_id")
                self._type_details[identifier] = value
            elif family == "executables":
                identifier = value.get("entity_id")
                owner = value.get("owner_type_id")
                if not isinstance(identifier, str) or identifier in self._executable_details:
                    raise ParserPackageError("duplicate/missing executable entity_id")
                if not isinstance(owner, str):
                    raise ParserPackageError(f"executable owner_type_id is missing: {identifier}")
                self._executable_details[identifier] = value
                self._owner_overrides[identifier] = owner
            elif family == "fields":
                identifier = value.get("entity_id")
                owner = value.get("owner_type_id")
                if not isinstance(identifier, str) or identifier in self._field_details:
                    raise ParserPackageError("duplicate/missing field entity_id")
                if not isinstance(owner, str):
                    raise ParserPackageError(f"field owner_type_id is missing: {identifier}")
                self._field_details[identifier] = value
                self._owner_overrides[identifier] = owner

        folded_paths: dict[str, str] = {}
        for file_id, metadata in self._files.items():
            root = self._source_roots.get(str(metadata.get("source_root_id")))
            if root is None:
                raise ParserPackageError(f"source file refers to an unknown source root: {file_id}")
            metadata["build_unit_id"] = root.get("build_unit_id")
            folded = str(metadata["path"]).casefold()
            previous = folded_paths.get(folded)
            if previous is not None and previous != file_id:
                raise ParserPackageError(f"source paths collide under Windows case folding: {metadata['path']}")
            folded_paths[folded] = file_id
        for entity_id, entity in self._entities.items():
            entity_file_id = entity.get("file_id")
            if not isinstance(entity_file_id, str) or entity_file_id not in self._files:
                raise ParserPackageError(f"entity refers to an unknown source file: {entity_id}")
            expected_owner = self._owner_overrides.get(entity_id)
            declared_owner = entity.get("owner_id")
            if expected_owner is not None and declared_owner not in {None, expected_owner}:
                raise ParserPackageError(f"entity/detail owner disagreement: {entity_id}")

        if "selected_parser_identity" in self.contract.manifest:
            for wrapper in self.iter_extension_payloads():
                if wrapper.get("namespace") != "org.mono2micro.java.staticsemantics":
                    continue
                payload = wrapper["payload"]
                for declaration in payload["declarations"]:
                    identifier = declaration["id"]
                    if identifier in self._entities or identifier in self._declarations:
                        raise ParserPackageError("duplicate declaration endpoint identity")
                    self._declarations[identifier] = {
                        "kind": declaration["kind"],
                        "owner_id": declaration.get("owner_id"),
                        "file_id": payload["source_file_id"],
                    }
        self._type_records = self._build_records("TYPE", self._type_details)
        self._executable_records = self._build_records("EXECUTABLE", self._executable_details)
        self._field_records = self._build_records("FIELD", self._field_details)
        self._records_by_id = {
            record.canonical_id: record
            for records in (self._type_records, self._executable_records, self._field_records)
            for record in records
        }
        self._identity_loaded = True

    def _is_admitted(self, entity: Mapping[str, Any]) -> bool:
        if entity.get("inclusion_state") != "INCLUDED":
            return False
        file_metadata = self._files.get(str(entity.get("file_id")))
        return bool(
            file_metadata
            and file_metadata.get("inclusion_state") == "INCLUDED"
            and file_metadata.get("source_set_role") == "PRODUCTION"
        )

    def _build_records(self, kind: str, details: Mapping[str, Mapping[str, Any]]) -> tuple[EntityRecord, ...]:
        records: list[EntityRecord] = []
        for entity_id, detail in details.items():
            entity = self._entities.get(entity_id)
            if entity is None or entity.get("kind") != kind:
                raise ParserPackageError(f"{kind.lower()} detail refers to a wrong/missing entity: {entity_id}")
            if not self._is_admitted(entity):
                continue
            file_id = str(entity["file_id"])
            file_metadata = self._files[file_id]
            span = entity.get("span")
            if not isinstance(span, Mapping):
                fallback = detail.get("declaration_span")
                span = fallback if isinstance(fallback, Mapping) else {}
            exact_slice = entity.get("exact_source_slice")
            if not isinstance(exact_slice, str):
                fallback_slice = detail.get("exact_source_slice")
                exact_slice = fallback_slice if isinstance(fallback_slice, str) else ""
            qualified = entity.get("qualified_name")
            qualified_name = qualified if isinstance(qualified, str) else None
            simple_name = str(entity["name"])
            signature = entity.get("signature")
            if not isinstance(signature, str):
                detail_signature = detail.get("declaration_signature")
                signature = detail_signature if isinstance(detail_signature, str) else None
            owner = self._owner_overrides.get(entity_id)
            if owner is None and isinstance(entity.get("owner_id"), str):
                owner = str(entity["owner_id"])
            native_alias = qualified_name or signature or simple_name
            source_order = detail.get("source_order_ordinal")
            if isinstance(source_order, bool) or not isinstance(source_order, int):
                source_order = None
            records.append(
                EntityRecord(
                    canonical_id=entity_id,
                    native_alias=native_alias,
                    simple_name=simple_name,
                    path=str(file_metadata["path"]),
                    start_utf8_byte=_span_start(span),
                    semantic_key=str(entity["semantic_key"]),
                    file_id=file_id,
                    qualified_name=qualified_name,
                    owner_id=owner,
                    signature=signature,
                    span=dict(span),
                    exact_source_slice=exact_slice,
                    origin=str(entity.get("origin", "")),
                    implicit=bool(detail.get("implicit", False)),
                    entity_kind=kind,
                    declaration_kind=(
                        str(detail["declaration_kind"]) if isinstance(detail.get("declaration_kind"), str) else None
                    ),
                    nesting_kind=(str(detail["nesting_kind"]) if isinstance(detail.get("nesting_kind"), str) else None),
                    executable_kind=(
                        str(detail["executable_kind"]) if isinstance(detail.get("executable_kind"), str) else None
                    ),
                    source_order_ordinal=source_order,
                )
            )
        records.sort(
            key=lambda record: (
                _byte_key(record.path),
                record.start_utf8_byte,
                _byte_key(record.semantic_key),
                _byte_key(record.canonical_id),
            )
        )
        return tuple(records)

    def types(self, *, require_qualified_name: bool = False) -> tuple[EntityRecord, ...]:
        self._ensure_identity()
        if not require_qualified_name:
            return self._type_records
        return tuple(record for record in self._type_records if record.qualified_name is not None)

    def executables(self, *, explicit_only: bool = False) -> tuple[EntityRecord, ...]:
        self._ensure_identity()
        if not explicit_only:
            return self._executable_records
        return tuple(record for record in self._executable_records if not record.implicit)

    def fields(self) -> tuple[EntityRecord, ...]:
        self._ensure_identity()
        return self._field_records

    @property
    def type_order(self) -> tuple[str, ...]:
        return tuple(record.canonical_id for record in self.types())

    @property
    def executable_order(self) -> tuple[str, ...]:
        return tuple(record.canonical_id for record in self.executables())

    def entity_record(self, entity_id: str) -> EntityRecord | None:
        self._ensure_identity()
        return self._records_by_id.get(entity_id)

    def _endpoint_error(
        self, message: str, entity_id: object, expected_kind: str | None, fact_id: object
    ) -> ParserPackageError:
        facts: list[tuple[str, dict[str, Any]]] = []
        for family in ("relations", "invocation_sites"):
            facts.extend(
                (f"/{family}/{ordinal}", row)
                for ordinal, row in enumerate(self.iter_family(family))
                if row.get("id") == fact_id
            )
        for extension_ordinal, extension in enumerate(self.iter_extension_payloads()):
            payload = extension.get("payload", {})
            for ordinal, row in enumerate(payload.get("structural_relations", [])):
                if row.get("id") == fact_id:
                    facts.append((f"/extensions/{extension_ordinal}/payload/structural_relations/{ordinal}", row))
        pointer, fact = facts[0] if len(facts) == 1 else (None, {})
        observed = self._entities.get(str(entity_id)) or (
            self._declarations.get(str(entity_id)) if expected_kind is None else None
        )
        source_id = fact.get("source_declaration_id", fact.get("source_id", fact.get("caller_id")))
        resolution = fact.get("declared_target") or {}
        target = resolution.get("target") or {}
        target_id = fact.get("resolved_target", target.get("stable_id"))
        source_entity = self._entities.get(str(source_id), {})
        span = fact.get("span")
        source_file_id = fact.get("file_id", (span or {}).get("file_id", source_entity.get("file_id")))
        file = self._files.get(str(source_file_id), {})
        extension_fact = bool(pointer and pointer.startswith("/extensions/"))
        source_document = self.contract.extension_path if extension_fact else self.contract.canonical_path
        reason = (
            "CANONICAL_ENDPOINT_MISSING_ID"
            if not isinstance(entity_id, str) or not entity_id
            else "CANONICAL_ENDPOINT_ABSENT"
            if observed is None
            else "CANONICAL_ENDPOINT_WRONG_KIND"
        )
        return ParserPackageError(
            message,
            diagnostics=[
                {
                    "code": reason,
                    "reason_code": reason,
                    "source_id": source_id,
                    "target_id": target_id,
                    "source_file": file.get("path"),
                    "source_document": source_document.relative_to(self.contract.root).as_posix(),
                    "parser_family": "java_extension.structural_relations"
                    if extension_fact
                    else (pointer or "").split("/")[1],
                    "fact_id": fact_id,
                    "fact_kind": fact.get("kind"),
                    "source_pointer": pointer,
                    "resolution_status": "RESOLVED_LOCAL",
                    "endpoint_id": entity_id,
                    "expected_kind": expected_kind,
                    "observed_kind": observed.get("kind") if observed is not None else None,
                    "source_span": fact.get("span"),
                    "message": message,
                }
            ],
        )

    def _require_endpoint(self, entity_id: object, expected_kind: str, *, fact_id: object) -> str:
        """Validate a consumed canonical reference without name-based recovery.

        ``_entities`` is constructed with duplicate rejection, so membership here
        also proves the endpoint exists exactly once in the canonical universe.
        """

        if not isinstance(entity_id, str) or not entity_id:
            message = f"consumed RESOLVED_LOCAL fact {fact_id!r} lacks a canonical {expected_kind} endpoint"
            raise self._endpoint_error(message, entity_id, expected_kind, fact_id)
        entity = self._entities.get(entity_id)
        if entity is None:
            message = f"consumed RESOLVED_LOCAL fact {fact_id!r} references absent canonical endpoint {entity_id}"
            raise self._endpoint_error(message, entity_id, expected_kind, fact_id)
        observed_kind = entity.get("kind")
        if observed_kind != expected_kind:
            message = f"consumed RESOLVED_LOCAL fact {fact_id!r} endpoint {entity_id} has kind {observed_kind!r}, expected {expected_kind!r}"
            raise self._endpoint_error(message, entity_id, expected_kind, fact_id)
        return entity_id

    def _require_existing_endpoint(self, entity_id: object, *, fact_id: object) -> str:
        if not isinstance(entity_id, str) or not entity_id:
            message = f"consumed RESOLVED_LOCAL fact {fact_id!r} lacks a canonical source endpoint"
            raise self._endpoint_error(message, entity_id, None, fact_id)
        if entity_id not in self._entities and entity_id not in self._declarations:
            message = f"consumed RESOLVED_LOCAL fact {fact_id!r} references absent canonical endpoint {entity_id}"
            raise self._endpoint_error(message, entity_id, None, fact_id)
        return entity_id

    def invocation_resolution_facts(self, allowed_kinds: Iterable[str] | None = None) -> tuple[dict[str, Any], ...]:
        """Return the exact pre-resolution-filter invocation carrier inventory."""

        self._ensure_identity()
        if self._invocation_carriers_cache is None:
            sites: dict[str, dict[str, Any]] = {}
            for site in self.iter_family("invocation_sites"):
                identifier = site.get("id")
                if not isinstance(identifier, str) or identifier in sites:
                    raise ParserPackageError("duplicate/missing invocation site ID")
                sites[identifier] = site
            details: dict[str, dict[str, Any]] = {}
            for raw in self.iter_extension_family("invocation_details"):
                if not isinstance(raw, Mapping):
                    raise ParserPackageError("invocation_details contains a non-object")
                detail = dict(raw)
                site_id = detail.get("base_invocation_site_id")
                if not isinstance(site_id, str) or site_id in details:
                    raise ParserPackageError("duplicate/missing invocation detail site link")
                details[site_id] = detail
            if set(details) != set(sites):
                raise ParserPackageError("invocation detail coverage is not exactly one record per base site")
            rows: list[dict[str, Any]] = []
            for site_id, site in sites.items():
                resolution = site.get("declared_target")
                if not isinstance(resolution, Mapping):
                    raise ParserPackageError(f"invocation site lacks declared_target resolution: {site_id}")
                status = resolution.get("status")
                if not isinstance(status, str) or status not in _RESOLUTION_STATES:
                    raise ParserPackageError(f"unknown invocation resolution status: {status!r}")
                detail = details[site_id]
                exact_kind = detail.get("exact_kind")
                if site.get("kind") not in {"METHOD_CALL", "CONSTRUCTOR_CALL", "METHOD_REFERENCE"}:
                    raise ParserPackageError(
                        f"unknown pinned Parser invocation kind for {site_id}: {site.get('kind')!r}"
                    )
                if exact_kind not in {
                    "METHOD_INVOCATION",
                    "CONSTRUCTOR_INVOCATION",
                    "EXPLICIT_CONSTRUCTOR_INVOCATION",
                    "METHOD_REFERENCE",
                    "CONSTRUCTOR_REFERENCE",
                    "ENUM_CONSTANT_CONSTRUCTION",
                }:
                    raise ParserPackageError(
                        f"unknown pinned Parser invocation exact_kind for {site_id}: {exact_kind!r}"
                    )
                permitted_exact = {
                    "METHOD_CALL": {"METHOD_INVOCATION"},
                    "CONSTRUCTOR_CALL": {
                        "CONSTRUCTOR_INVOCATION",
                        "EXPLICIT_CONSTRUCTOR_INVOCATION",
                        "ENUM_CONSTANT_CONSTRUCTION",
                    },
                    "METHOD_REFERENCE": {"METHOD_REFERENCE", "CONSTRUCTOR_REFERENCE"},
                }
                if exact_kind not in permitted_exact[str(site["kind"])]:
                    raise ParserPackageError(
                        f"contradictory pinned Parser invocation carrier/exact-kind pair for {site_id}: "
                        f"{site['kind']!r}/{exact_kind!r}"
                    )
                kind = exact_kind if isinstance(exact_kind, str) else site.get("kind")
                if not isinstance(kind, str) or not kind:
                    raise ParserPackageError(f"invocation carrier lacks exact kind: {site_id}")
                target = resolution.get("target")
                target_id = target.get("stable_id") if isinstance(target, Mapping) else None
                rows.append(
                    {
                        "id": site_id,
                        "detail_id": detail.get("id"),
                        "carrier_kind": site.get("kind"),
                        "kind": kind,
                        "resolution_status": status,
                        "source_id": site.get("caller_id"),
                        "target_id": target_id,
                    }
                )
            rows.sort(key=lambda row: _byte_key(str(row["id"])))
            self._invocation_carriers_cache = tuple(rows)
        kind_filter = None if allowed_kinds is None else frozenset(allowed_kinds)
        return tuple(
            dict(row) for row in self._invocation_carriers_cache if kind_filter is None or row["kind"] in kind_filter
        )

    def structural_resolution_facts(self, kinds: Iterable[str]) -> tuple[dict[str, Any], ...]:
        """Return exact structural carriers, validating endpoints only when consumed local."""

        return tuple(self.structural_relations(local_only=False, kinds=set(kinds)))

    def owner_type_id(self, entity_id: str) -> str | None:
        self._ensure_identity()
        current = entity_id
        visited: set[str] = set()
        while current not in visited:
            visited.add(current)
            if current in self._type_details:
                return current
            owner = self._owner_overrides.get(current)
            if owner is None:
                entity = self._entities.get(current)
                if entity is None and current in self._declarations:
                    entity = self._declarations[current]
                    parent_id = entity.get("owner_id")
                    parent = self._entities.get(str(parent_id)) or self._declarations.get(str(parent_id))
                    allowed = {
                        "TYPE_DETAIL": {"TYPE", "EXECUTABLE"},
                        "EXECUTABLE_DETAIL": {"TYPE"},
                        "FIELD_DETAIL": {"TYPE"},
                        "RECORD_COMPONENT": {"TYPE"},
                        "PARAMETER": {"EXECUTABLE"},
                        "INITIALIZER": {"EXECUTABLE"},
                        "LOCAL": {"EXECUTABLE"},
                    }
                    if parent_id is None and entity["kind"] in {"PACKAGE", "TYPE_DETAIL"}:
                        return None
                    if (
                        parent is None
                        or parent.get("file_id") != entity["file_id"]
                        or (
                            parent.get("kind") == "PACKAGE"
                            if entity["kind"] == "TYPE_USE"
                            else parent.get("kind") not in allowed.get(entity["kind"], set())
                        )
                    ):
                        raise ParserPackageError("extension declaration owner kind/source binding is invalid")
                raw_owner = entity.get("owner_id") if entity else None
                owner = raw_owner if isinstance(raw_owner, str) else None
            if owner is None:
                return None
            current = owner
        raise ParserPackageError(f"cyclic entity ownership chain at {entity_id}")

    def file_metadata(self, file_id: str) -> dict[str, Any] | None:
        self._ensure_identity()
        value = self._files.get(file_id)
        return dict(value) if value is not None else None

    def source_files(
        self,
        *,
        included_only: bool = True,
        production_only: bool = True,
        include_content: bool = False,
    ) -> Iterator[dict[str, Any]]:
        """Iterate safe repository-relative source-file records in path order.

        The default yields cached metadata without retaining source bodies.  Set
        ``include_content`` for a one-pass raw record stream when input order is
        acceptable; use :meth:`iter_source_file_contents` for deterministic
        path order with bounded memory.
        """

        if include_content:
            for record in self.iter_family("source_files"):
                if self._source_file_selected(record, included_only, production_only):
                    normalize_relative_path(str(record.get("path")))
                    yield record
            return
        self._ensure_identity()
        values = [
            dict(value)
            for value in self._files.values()
            if self._source_file_selected(value, included_only, production_only)
        ]
        values.sort(key=lambda value: (_byte_key(str(value["path"])), _byte_key(str(value["id"]))))
        yield from values

    @staticmethod
    def _source_file_selected(record: Mapping[str, Any], included_only: bool, production_only: bool) -> bool:
        if included_only and record.get("inclusion_state") != "INCLUDED":
            return False
        return not production_only or record.get("source_set_role") == "PRODUCTION"

    def iter_source_file_contents(
        self,
        *,
        content: Literal["original", "canonical_utf8"] = "original",
        included_only: bool = True,
        production_only: bool = True,
        staging_root: Path | None = None,
    ) -> Iterator[tuple[dict[str, Any], bytes]]:
        """Yield selected file bytes in canonical relative-path order.

        Files are decoded and hash-checked one at a time, staged outside the
        Parser export, then replayed in sorted path order.  This avoids holding
        Roller source content in memory merely to sort it.
        """

        if content not in {"original", "canonical_utf8"}:
            raise ValueError(f"unknown source content mode: {content}")
        self._ensure_identity()
        temp_parent: str | None = None
        if staging_root is not None:
            resolved_stage = staging_root.resolve(strict=False)
            try:
                common = Path(os.path.commonpath((str(self.contract.root.resolve()), str(resolved_stage))))
            except ValueError:
                common = Path("__different_drive__")
            if common == self.contract.root.resolve():
                raise ParserPackageError("source staging must be outside the Parser export")
            staging_root.mkdir(parents=True, exist_ok=True)
            resolved_stage = staging_root.resolve(strict=True)
            temp_parent = str(resolved_stage)

        with tempfile.TemporaryDirectory(prefix="m2m-source-stage-", dir=temp_parent) as temporary:
            temporary_path = Path(temporary)
            staged: list[tuple[bytes, bytes, dict[str, Any], Path]] = []
            folded_paths: set[str] = set()
            for ordinal, record in enumerate(self.iter_family("source_files")):
                if not self._source_file_selected(record, included_only, production_only):
                    continue
                relative = normalize_relative_path(str(record.get("path")))
                folded = relative.casefold()
                if folded in folded_paths:
                    raise ParserPackageError(f"duplicate/case-colliding materialized source path: {relative}")
                folded_paths.add(folded)
                original_base64 = record.get("original_content_base64")
                canonical_text = record.get("canonical_utf8_text")
                if not isinstance(original_base64, str) or not isinstance(canonical_text, str):
                    raise ParserPackageError(f"source content is missing for {relative}")
                try:
                    original = base64.b64decode(original_base64, validate=True)
                except (ValueError, binascii.Error) as exc:
                    raise ParserPackageError(f"invalid original source base64 for {relative}") from exc
                expected_length = record.get("original_byte_length")
                expected_hash = record.get("original_hash")
                if len(original) != expected_length:
                    raise ParserPackageError(f"original source byte length mismatch for {relative}")
                if hashlib.sha256(original).hexdigest() != expected_hash:
                    raise ParserPackageError(f"original source SHA-256 mismatch for {relative}")
                canonical_bytes = canonical_text.encode("utf-8")
                if len(canonical_bytes) != record.get("canonical_utf8_length"):
                    raise ParserPackageError(f"canonical UTF-8 byte length mismatch for {relative}")
                selected_bytes = original if content == "original" else canonical_bytes
                stage_path = temporary_path / f"{ordinal:08d}.bin"
                with stage_path.open("xb") as handle:
                    handle.write(selected_bytes)
                metadata = _copy_without_content(record)
                metadata["path"] = relative
                root = self._source_roots.get(str(record.get("source_root_id")))
                metadata["build_unit_id"] = root.get("build_unit_id") if root else None
                metadata["content_mode"] = content
                metadata["materialized_sha256"] = hashlib.sha256(selected_bytes).hexdigest()
                metadata["materialized_byte_length"] = len(selected_bytes)
                metadata["byte_preserving"] = content == "original"
                staged.append((_byte_key(relative), _byte_key(str(record["id"])), metadata, stage_path))
                del original, canonical_bytes, selected_bytes
            staged.sort(key=lambda item: (item[0], item[1]))
            for _, _, metadata, stage_path in staged:
                try:
                    data = stage_path.read_bytes()
                except OSError as exc:
                    raise ParserPackageError(f"cannot replay staged source file: {exc}") from exc
                if hashlib.sha256(data).hexdigest() != metadata["materialized_sha256"]:
                    raise ParserPackageError(f"staged source hash changed for {metadata['path']}")
                yield metadata, data

    def local_call_occurrences(self) -> Iterator[dict[str, Any]]:
        """Yield only explicit RESOLVED_LOCAL calls between admitted executables."""

        self.invocation_resolution_facts()
        if self._local_calls_cache is not None:
            yield from self._local_calls_cache
            return
        self._ensure_identity()
        admitted_executables = set(self.executable_order)
        admitted_types = set(self.type_order)
        sites: dict[str, dict[str, Any]] = {}
        for site in self.iter_family("invocation_sites"):
            identifier = site.get("id")
            if not isinstance(identifier, str) or identifier in sites:
                raise ParserPackageError("duplicate/missing invocation site ID")
            sites[identifier] = site
        details: dict[str, dict[str, Any]] = {}
        for raw in self.iter_extension_family("invocation_details"):
            if not isinstance(raw, Mapping):
                raise ParserPackageError("invocation_details contains a non-object")
            detail = dict(raw)
            site_id = detail.get("base_invocation_site_id")
            if not isinstance(site_id, str) or site_id in details:
                raise ParserPackageError("duplicate/missing invocation detail site link")
            details[site_id] = detail
        if set(details) != set(sites):
            raise ParserPackageError("invocation detail coverage is not exactly one record per base site")

        rows: list[dict[str, Any]] = []
        for relation in self.iter_family("relations"):
            if relation.get("kind") != "INVOKES_DECLARED":
                continue
            resolution = relation.get("declared_target")
            if not isinstance(resolution, Mapping) or resolution.get("status") != "RESOLVED_LOCAL":
                continue
            target_reference = resolution.get("target")
            relation_reference = relation.get("target_reference")
            if not isinstance(target_reference, Mapping) or not isinstance(relation_reference, Mapping):
                raise ParserPackageError("RESOLVED_LOCAL relation lacks its local target references")
            target_id = target_reference.get("stable_id")
            if target_id != relation_reference.get("stable_id"):
                raise ParserPackageError("local relation target references disagree")
            source_id = relation.get("source_id")
            site_id = relation.get("site_id")
            if not isinstance(site_id, str):
                raise ParserPackageError("local invocation relation lacks source/site IDs")
            relation_id = relation.get("id")
            source_id = self._require_endpoint(source_id, "EXECUTABLE", fact_id=relation_id)
            target_id = self._require_endpoint(target_id, "EXECUTABLE", fact_id=relation_id)
            joined_site = sites.get(site_id)
            joined_detail = details.get(site_id)
            if joined_site is None:
                raise ParserPackageError("local invocation relation/site join failed")
            if joined_detail is None:
                raise ParserPackageError("local invocation relation/detail join failed")
            if joined_site.get("caller_id") != source_id:
                raise ParserPackageError("local invocation relation/site/detail join failed")
            if source_id not in admitted_executables or target_id not in admitted_executables:
                # The Parser state remains preserved in resolution_counts(); an
                # excluded endpoint is never promoted into an admitted edge.
                continue
            source_type = self.owner_type_id(source_id)
            target_type = self.owner_type_id(target_id)
            if source_type not in admitted_types or target_type not in admitted_types:
                raise ParserPackageError(
                    f"consumed RESOLVED_LOCAL invocation {relation_id!r} does not map both executable endpoints "
                    "to admitted canonical TYPE owners"
                )
            detail_id = joined_detail.get("id")
            if not isinstance(relation_id, str) or not isinstance(detail_id, str):
                raise ParserPackageError("local invocation provenance ID is missing")
            requirement_refs = {
                *relation.get("requirement_refs", []),
                *joined_site.get("requirement_refs", []),
                *joined_detail.get("requirement_refs", []),
            }
            exact_kind = joined_detail.get("exact_kind")
            invocation_kind = exact_kind if isinstance(exact_kind, str) else str(joined_site.get("kind"))
            rows.append(
                {
                    "id": relation_id,
                    "relation_id": relation_id,
                    "semantic_key": relation.get("semantic_key"),
                    "kind": invocation_kind,
                    "invocation_kind": invocation_kind,
                    "carrier_kind": joined_site.get("kind"),
                    "source": source_id,
                    "target": target_id,
                    "source_id": source_id,
                    "target_id": target_id,
                    "source_type_id": source_type,
                    "target_type_id": target_type,
                    "site_id": site_id,
                    "occurrence_index": relation.get("occurrence_index"),
                    "resolution_status": "RESOLVED_LOCAL",
                    "file_id": joined_site.get("file_id"),
                    "span": joined_site.get("span"),
                    "exact_source_slice": joined_site.get("exact_source_slice"),
                    "parser_fact_ids": [relation_id, site_id, detail_id],
                    "requirement_refs": sorted(requirement_refs, key=_byte_key),
                    "relation": relation,
                    "site": joined_site,
                    "invocation_detail": joined_detail,
                }
            )
        rows.sort(key=lambda row: _byte_key(str(row["id"])))
        self._local_calls_cache = tuple(rows)
        yield from self._local_calls_cache

    def structural_relations(
        self,
        *,
        local_only: bool = False,
        kinds: Iterable[str] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Yield extension structural relations with conservative owner joins."""

        self._ensure_identity()
        kind_filter = None if kinds is None else frozenset(kinds)
        if self._structural_cache is None:
            admitted_types = set(self.type_order)
            rows: list[dict[str, Any]] = []
            for raw in self.iter_extension_family("structural_relations"):
                if not isinstance(raw, Mapping):
                    raise ParserPackageError("structural_relations contains a non-object")
                relation = dict(raw)
                status = relation.get("resolution_status")
                source_id = relation.get("source_declaration_id")
                if not isinstance(source_id, str):
                    raise ParserPackageError("structural relation source_declaration_id is missing")
                raw_target = relation.get("resolved_target")
                target_id = raw_target if status == "RESOLVED_LOCAL" and isinstance(raw_target, str) else None
                source_type = self.owner_type_id(source_id)
                target_type = self.owner_type_id(target_id) if target_id is not None else None
                relation["source_id"] = source_id
                relation["target_id"] = target_id
                relation["source_type_id"] = source_type if source_type in admitted_types else None
                relation["target_type_id"] = target_type if target_type in admitted_types else None
                rows.append(relation)
            rows.sort(key=lambda row: _byte_key(str(row["id"])))
            self._structural_cache = tuple(rows)
        admitted_types = set(self.type_order) if kind_filter is not None else set()
        for relation in self._structural_cache:
            if kind_filter is not None and relation.get("kind") not in kind_filter:
                continue
            if local_only and relation.get("resolution_status") != "RESOLVED_LOCAL":
                continue
            if kind_filter is not None and relation.get("resolution_status") == "RESOLVED_LOCAL":
                source_id = self._require_existing_endpoint(
                    relation.get("source_id"),
                    fact_id=relation.get("id"),
                )
                target_id = self._require_endpoint(
                    relation.get("target_id"),
                    "TYPE",
                    fact_id=relation.get("id"),
                )
                source_type = self.owner_type_id(source_id)
                target_type = self.owner_type_id(target_id)
                relation = dict(relation)
                if source_type not in admitted_types:
                    raise ParserPackageError(
                        f"consumed RESOLVED_LOCAL structural fact {relation.get('id')!r} source endpoint "
                        "does not map to an admitted canonical TYPE owner"
                    )
                relation["source_type_id"] = source_type
                relation["target_type_id"] = target_type if target_type in admitted_types else None
            yield relation

    def annotations(self, target_id: str | None = None) -> Iterator[dict[str, Any]]:
        for annotation in self.iter_family("annotation_facts"):
            if target_id is None or annotation.get("target_id") == target_id:
                yield annotation

    def extension_annotations(self, target_id: str | None = None) -> Iterator[dict[str, Any]]:
        for raw in self.iter_extension_family("annotation_targets"):
            if not isinstance(raw, Mapping):
                raise ParserPackageError("annotation_targets contains a non-object")
            annotation = dict(raw)
            if target_id is None or annotation.get("target_id") == target_id:
                yield annotation

    def lexical(self, target_id: str | None = None) -> Iterator[dict[str, Any]]:
        for fact in self.iter_family("lexical_facts"):
            if target_id is None or fact.get("target_id") == target_id:
                yield fact

    def comments(self, target_id: str | None = None) -> Iterator[dict[str, Any]]:
        for fact in self.iter_family("comment_facts"):
            if target_id is None:
                yield fact
                continue
            adjacency = fact.get("adjacency_target_ids")
            if (
                fact.get("containment_owner_id") == target_id
                or fact.get("doc_target_id") == target_id
                or (isinstance(adjacency, list) and target_id in adjacency)
            ):
                yield fact

    def diagnostics(self) -> Iterator[dict[str, Any]]:
        yield from self.iter_family("diagnostics")

    def resolution_counts(self) -> dict[str, int]:
        """Count preserved Parser resolution states without collapsing weak states."""

        if self._resolution_counts_cache is not None:
            return dict(self._resolution_counts_cache)
        counts: Counter[str] = Counter({state: 0 for state in _RESOLUTION_STATES})

        def add(resolution: Any) -> None:
            if not isinstance(resolution, Mapping):
                return
            status = resolution.get("status")
            if not isinstance(status, str) or status not in counts:
                raise ParserPackageError(f"unknown Parser resolution status: {status!r}")
            counts[status] += 1

        for field in self.iter_family("fields"):
            add(field.get("declared_type"))
        for site in self.iter_family("invocation_sites"):
            add(site.get("declared_target"))
        for annotation in self.iter_family("annotation_facts"):
            add(annotation.get("annotation_type"))
            values = annotation.get("member_values")
            if isinstance(values, list):
                for member in values:
                    if isinstance(member, Mapping):
                        add(member.get("resolution"))
        for relation in self.structural_relations():
            status = relation.get("resolution_status")
            if not isinstance(status, str) or status not in counts:
                raise ParserPackageError(f"unknown structural resolution status: {status!r}")
            counts[status] += 1
        for annotation in self.extension_annotations():
            status = annotation.get("resolution_status")
            if not isinstance(status, str) or status not in counts:
                raise ParserPackageError(f"unknown extension annotation resolution status: {status!r}")
            counts[status] += 1
        self._resolution_counts_cache = {state: counts[state] for state in _RESOLUTION_STATES}
        return dict(self._resolution_counts_cache)

    def close(self) -> None:
        """Release staged in-memory indexes before the campaign advances a subject."""

        if self._neutral_catalog is not None:
            self._neutral_catalog.close()
            self._neutral_catalog = None
        self._source_roots.clear()
        self._files.clear()
        self._entities.clear()
        self._declarations.clear()
        self._type_details.clear()
        self._executable_details.clear()
        self._field_details.clear()
        self._owner_overrides.clear()
        self._type_records = ()
        self._executable_records = ()
        self._field_records = ()
        self._records_by_id.clear()
        self._local_calls_cache = None
        self._structural_cache = None
        self._resolution_counts_cache = None
        self._invocation_carriers_cache = None
        self._identity_loaded = False
