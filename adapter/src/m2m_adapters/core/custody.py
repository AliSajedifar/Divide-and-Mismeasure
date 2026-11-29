from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Any, NoReturn

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError, ValidationError  # type: ignore[import-untyped]
from jsonschema.validators import validator_for  # type: ignore[import-untyped]

from .contracts import (
    BASE_SCHEMA_SHA256,
    CATALOG_CONTRACT,
    EXPORT_GATE,
    EXTENSION_SCHEMA_SHA256,
    PARSER_GATE,
    PROFILE_ID,
    SUBJECT_CONTRACT,
    ParserPackageError,
    SubjectContract,
)
from .streaming import stream_top_level

EXPORT_ID = "java-ten-subject-validated-parser-v1"
EXPORT_MANIFEST_CONTRACT = "java-parser-export-manifest-v1"
EXPORT_INTEGRITY_CONTRACT = "java-parser-adapter-input-export-integrity-v1"
CATALOG_SCHEMA_PATH = "contracts/java-parser-adapter-input-catalog-v1.schema.json"
SUBJECT_SCHEMA_PATH = "contracts/java-parser-subject-adapter-input-v1.schema.json"
BASE_SCHEMA_PATH = "schemas/active/schema-2.1.json"
EXTENSION_SCHEMA_PATH = "schemas/active/java-static-semantics-extension-v1-schema-r2.json"

EXPECTED_MONOLITHS = (
    "foodfrenzy",
    "personal-finance",
    "ticket-monster",
    "sismics-docs",
    "apache-roller",
)
EXPECTED_MICROSERVICES = (
    "eventuate-customers-orders",
    "spring-petclinic-microservices",
    "ecommerce-microservices",
    "teastore",
    "pivotal-bank-demo",
)
EXPECTED_SUBJECTS = EXPECTED_MONOLITHS + EXPECTED_MICROSERVICES

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CHECKSUM_RE = re.compile(r"^([0-9a-f]{64})  /(.+)$")
_PACKAGE_DIGEST_POLICY = "RAW_SHA256_ALL_PAYLOAD_MEMBERS; PACKAGE_INTEGRITY_IS_SELF_EXCLUDING_OUTER_CONTROL"
_PACKAGE_SET_POLICY = "RAW_SHA256_PACKAGE_MANIFEST_AND_ALL_PAYLOAD_MEMBERS; PACKAGE_INTEGRITY_EXCLUDED"
_PACKAGE_MANIFEST_POLICY = "RAW_SHA256_PACKAGE_MANIFEST_BYTES"
_REPARSE_FLAG = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _fail(message: str) -> NoReturn:
    raise ParserPackageError(message)


def normalize_relative_path(value: str, *, allow_dot: bool = False) -> str:
    """Return a canonical POSIX relative path or reject it.

    Contract paths are deliberately stricter than host ``Path`` parsing.  In
    particular, a drive-relative Windows path (``C:foo``), UNC path,
    backslash spelling, empty component, or traversal is never accepted.
    """

    if not isinstance(value, str) or not value or "\x00" in value:
        _fail(f"declared path must be a non-empty string: {value!r}")
    if value == ".":
        if allow_dot:
            return value
        _fail("a file declaration cannot name the export root")
    if "\\" in value:
        _fail(f"declared paths must use forward slashes: {value!r}")

    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if posix.is_absolute() or windows.is_absolute() or windows.drive or windows.root:
        _fail(f"absolute or drive-qualified declared path is prohibited: {value!r}")
    raw_parts = value.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts):
        _fail(f"non-canonical or traversing declared path is prohibited: {value!r}")
    if any(":" in part for part in raw_parts):
        _fail(f"colon-bearing declared path component is prohibited: {value!r}")
    canonical = PurePosixPath(*raw_parts).as_posix()
    if canonical != value:
        _fail(f"declared path is not canonical POSIX relative form: {value!r}")
    return canonical


def _is_reparse_point(path: Path) -> bool:
    try:
        metadata = os.lstat(path)
    except OSError as exc:
        raise ParserPackageError(f"cannot inspect path custody for {path}: {exc}") from exc
    attributes = int(getattr(metadata, "st_file_attributes", 0))
    return stat.S_ISLNK(metadata.st_mode) or bool(attributes & _REPARSE_FLAG)


def assert_no_reparse_ancestors(path: Path, *, allow_missing: bool = False) -> None:
    """Inspect the supplied spelling and every ancestor before resolving it."""

    original = path.absolute()
    for component in (*reversed(original.parents), original):
        if not os.path.lexists(component):
            if allow_missing:
                continue
            _fail(f"custody path does not exist: {component}")
        if _is_reparse_point(component):
            _fail(f"path crosses a symlink or Windows reparse point: {component}")


def _assert_no_reparse_chain(root: Path, relative: str | None = None) -> None:
    assert_no_reparse_ancestors(root)
    current = root
    if _is_reparse_point(current):
        _fail(f"Parser export root is a symlink or Windows reparse point: {current}")
    if relative is None:
        return
    for part in PurePosixPath(relative).parts:
        current = current / part
        if not os.path.lexists(current):
            _fail(f"declared Parser path does not exist: {current}")
        if _is_reparse_point(current):
            _fail(f"declared Parser path crosses a symlink or Windows reparse point: {current}")


def _contained(root: Path, target: Path) -> bool:
    try:
        common = os.path.commonpath((os.path.normcase(str(root)), os.path.normcase(str(target))))
    except ValueError:
        return False
    return os.path.normcase(common) == os.path.normcase(str(root))


def safe_declared_path(
    root: Path,
    relative: str,
    *,
    require_file: bool = True,
) -> Path:
    """Resolve one declared Parser path with containment and reparse protection."""

    canonical = normalize_relative_path(relative)
    _assert_no_reparse_chain(root, canonical)
    try:
        resolved_root = root.resolve(strict=True)
    except OSError as exc:
        raise ParserPackageError(f"Parser export root is unreadable: {root}: {exc}") from exc
    if not resolved_root.is_dir():
        _fail(f"Parser export root is not a directory: {resolved_root}")
    _assert_no_reparse_chain(resolved_root, canonical)
    try:
        resolved = (resolved_root / Path(*PurePosixPath(canonical).parts)).resolve(strict=True)
    except OSError as exc:
        raise ParserPackageError(f"declared Parser path is unreadable: {canonical}: {exc}") from exc
    if not _contained(resolved_root, resolved):
        _fail(f"declared Parser path escapes the active export root: {canonical}")
    if require_file and not resolved.is_file():
        _fail(f"declared Parser member is not a regular file: {canonical}")
    return resolved


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(chunk_size), b""):
                digest.update(chunk)
    except OSError as exc:
        raise ParserPackageError(f"cannot hash declared Parser member {path}: {exc}") from exc
    return digest.hexdigest()


def file_fingerprint(path: Path) -> dict[str, int | str]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ParserPackageError(f"cannot stat declared Parser member {path}: {exc}") from exc
    return {"bytes": size, "sha256": sha256_file(path)}


def hash_file(path: Path) -> tuple[int, str]:
    """Compatibility helper returning ``(byte_size, lower_case_sha256)``."""

    fingerprint = file_fingerprint(path)
    return int(fingerprint["bytes"]), str(fingerprint["sha256"])


class _StrictObject(dict[str, Any]):
    pass


def _strict_pairs(pairs: list[tuple[str, Any]]) -> _StrictObject:
    result = _StrictObject()
    for key, value in pairs:
        if key in result:
            _fail(f"duplicate JSON object key: {key!r}")
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    _fail(f"non-finite JSON number is prohibited: {value}")


def load_json_strict(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        value = json.loads(
            text,
            object_pairs_hook=_strict_pairs,
            parse_constant=_invalid_constant,
        )
    except ParserPackageError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ParserPackageError(f"cannot read strict UTF-8 JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        _fail(f"JSON contract root must be an object: {path}")
    return dict(value)


def _format_json_path(parts: Iterable[Any]) -> str:
    rendered = "$"
    for part in parts:
        rendered += f"[{part}]" if isinstance(part, int) else f".{part}"
    return rendered


def _validate_instance(instance: Any, schema: Mapping[str, Any], label: str) -> None:
    try:
        validator_class = validator_for(schema)
        validator_class.check_schema(schema)
        validator = validator_class(schema)
        error = next(iter(validator.iter_errors(instance)), None)
    except SchemaError as exc:
        raise ParserPackageError(f"active JSON schema is invalid for {label}: {exc.message}") from exc
    if error is not None:
        location = _format_json_path(error.absolute_path)
        raise ParserPackageError(f"{label} fails active schema at {location}: {error.message}")


def _subschema_validator(root_schema: Mapping[str, Any], subschema: Mapping[str, Any]) -> Draft202012Validator:
    wrapper: dict[str, Any] = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$defs": root_schema.get("$defs", {}),
    }
    wrapper.update(subschema)
    try:
        Draft202012Validator.check_schema(wrapper)
    except SchemaError as exc:
        raise ParserPackageError(f"active streamed subschema is invalid: {exc.message}") from exc
    return Draft202012Validator(wrapper)


@dataclass(frozen=True, slots=True)
class _InstanceValidator:
    """Expose only instance checks, never the validator's mutable schema/config."""

    _validator: Any

    def iter_errors(self, value: Any) -> Any:
        return self._validator.iter_errors(value)


@dataclass(frozen=True, slots=True, init=False)
class _ValidatorBundle:
    """One owner's fixed Draft 2020-12 construction, with no instance verdicts.

    The authenticated Parser schemas use local references only. A resource or
    configuration outside that closed bundle is deliberately not cacheable here.
    Original standalone helpers retain their original resolver behavior.
    """

    identity: tuple[str, ...]
    _validators: Mapping[str, _InstanceValidator]
    _configuration: tuple[Any, ...]
    _extension: tuple[_InstanceValidator, _InstanceValidator]
    _annotation: _InstanceValidator | None

    def __init__(
        self,
        base_schema: Mapping[str, Any],
        extension_schema: Mapping[str, Any],
        *,
        authenticated_sha256: tuple[str, str] | None = None,
        annotation_schema: Mapping[str, Any] | None = None,
    ) -> None:
        object.__setattr__(self, "_configuration", self._configuration_key())
        base = deepcopy(dict(base_schema))
        extension = deepcopy(dict(extension_schema))
        for schema in (base, extension):
            if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
                _fail("validator bundle requires the authenticated Draft 2020-12 dialect")
            self._require_local_refs(schema)
        validators: dict[str, _InstanceValidator] = {}
        for declaration in base["properties"].values():
            sub = declaration["items"] if declaration.get("type") == "array" else declaration
            key = self._key(sub)
            if key not in validators:
                validators[key] = _InstanceValidator(_subschema_validator(base, sub))
        wrapper = base["properties"]["extensions"]["items"]
        key = self._key(wrapper)
        if key not in validators:
            validators[key] = _InstanceValidator(_subschema_validator(base, wrapper))
        object.__setattr__(self, "_validators", MappingProxyType(validators))
        object.__setattr__(self, "_extension", (validators[key], _InstanceValidator(Draft202012Validator(extension))))
        annotation = deepcopy(dict(annotation_schema)) if annotation_schema is not None else None
        if annotation is not None:
            self._require_local_refs(annotation)
            Draft202012Validator.check_schema(annotation)
        object.__setattr__(
            self, "_annotation", _InstanceValidator(Draft202012Validator(annotation)) if annotation else None
        )
        object.__setattr__(
            self,
            "identity",
            (
                hashlib.sha256(self._key(base).encode()).hexdigest(),
                hashlib.sha256(self._key(extension).encode()).hexdigest(),
                "https://json-schema.org/draft/2020-12/schema",
                version("jsonschema"),
                version("referencing"),
                "Draft202012Validator; default type checker; no format checker; default registry; local refs only",
                *(authenticated_sha256 or ()),
                *([hashlib.sha256(self._key(annotation).encode()).hexdigest()] if annotation else []),
            ),
        )

    @staticmethod
    def _key(schema: Mapping[str, Any]) -> str:
        # Keep object order: error ordering is part of this construction identity.
        return json.dumps(schema, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _require_local_refs(value: Any) -> None:
        if isinstance(value, Mapping):
            for key, child in value.items():
                if key in {"$ref", "$dynamicRef"} and (not isinstance(child, str) or not child.startswith("#")):
                    _fail("validator bundle cannot retain unauthenticated external reference resources")
                _ValidatorBundle._require_local_refs(child)
        elif isinstance(value, list):
            for child in value:
                _ValidatorBundle._require_local_refs(child)

    @staticmethod
    def _configuration_key() -> tuple[Any, ...]:
        return (
            Draft202012Validator,
            Draft202012Validator.TYPE_CHECKER,
            tuple(Draft202012Validator.VALIDATORS.items()),
            _ValidatorBundle._key(Draft202012Validator.META_SCHEMA),
        )

    def _check_configuration(self) -> None:
        if self._configuration != self._configuration_key():
            _fail("validator configuration changed during operation")

    def subschema(self, subschema: Mapping[str, Any]) -> _InstanceValidator:
        self._check_configuration()
        return self._validators[self._key(subschema)]

    def extension_validators(self) -> tuple[_InstanceValidator, _InstanceValidator]:
        self._check_configuration()
        return self._extension

    def annotation_validator(self) -> _InstanceValidator | None:
        self._check_configuration()
        return self._annotation


def _validate_with(validator: Draft202012Validator, value: Any, label: str) -> None:
    error: ValidationError | None = next(iter(validator.iter_errors(value)), None)
    if error is not None:
        location = _format_json_path(error.absolute_path)
        raise ParserPackageError(f"{label} fails active schema at {location}: {error.message}")


def _require_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        _fail(f"{label} must be a lower-case SHA-256 value")
    return value


def _canonical_json_digest(value: Any) -> str:
    def encode_decimal(item: Any) -> Any:
        if isinstance(item, Decimal):
            return {"$decimal": str(item)}
        raise TypeError(f"unsupported JSON value: {type(item).__name__}")

    data = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=encode_decimal,
    ).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _defined_id(family: str, value: Mapping[str, Any]) -> str | None:
    if family == "diagnostics":
        candidate = value.get("diagnostic_id")
    elif family in {
        "repository_snapshots",
        "build_units",
        "source_roots",
        "scope_decisions",
        "source_files",
        "entities",
        "annotation_facts",
        "lexical_facts",
        "comment_facts",
        "invocation_sites",
        "relations",
        "extensions",
    }:
        candidate = value.get("id")
    else:
        candidate = None
    return candidate if isinstance(candidate, str) else None


class ExportContext:
    """Verified, declaration-only access to the frozen active Parser export."""

    def __init__(self, input_root: str | Path):
        requested_root = Path(input_root)
        assert_no_reparse_ancestors(requested_root)
        if ".failed-" in requested_root.name.casefold():
            _fail("the historical failed Parser export is prohibited")
        try:
            self.root = requested_root.resolve(strict=True)
        except OSError as exc:
            raise ParserPackageError(f"active Parser input root is missing or unreadable: {input_root}") from exc
        if not self.root.is_dir():
            _fail(f"active Parser input root is not a directory: {self.root}")
        _assert_no_reparse_chain(self.root)

        self._verified: dict[str, tuple[int, str]] = {}
        self._subject_cache: dict[str, SubjectContract] = {}

        # The handoff contract requires this exact fixed entry point; there is
        # intentionally no directory discovery or sibling fallback here.
        catalog_path = safe_declared_path(self.root, "adapter-input-catalog.json")
        self.catalog = load_json_strict(catalog_path)
        self._validate_catalog_basics()
        if self.root.name != self.catalog["export_id"]:
            _fail(
                "input-root basename must equal the catalog export_id; newest/sibling/fallback selection is prohibited"
            )

        manifest_path = safe_declared_path(self.root, self.catalog["final_export_manifest_path"])
        self.export_manifest = load_json_strict(manifest_path)
        self._manifest_entries = self._validate_export_manifest()

        checksum_path = safe_declared_path(self.root, self.catalog["final_checksum_path"])
        self._checksum_entries, checksum_order = self._load_checksums(checksum_path)
        manifest_order = [str(item["path"]) for item in self.export_manifest["files"]]
        if checksum_order != manifest_order:
            _fail("export checksum order/set does not exactly replay export-manifest.json")
        for relative, entry in self._manifest_entries.items():
            if self._checksum_entries.get(relative) != entry["sha256"]:
                _fail(f"export manifest/checksum digest disagreement for {relative}")

        controls = self.export_manifest.get("recursive_control_exclusions")
        if not isinstance(controls, list) or "export-integrity.json" not in controls:
            _fail("export-manifest.json does not declare export-integrity.json as an outer control")
        integrity_path = safe_declared_path(self.root, "export-integrity.json")
        self.export_integrity = load_json_strict(integrity_path)
        self._validate_export_integrity(manifest_path, checksum_path)

        self._verify_export_member("adapter-input-catalog.json")
        catalog_schema = self._verified_json(CATALOG_SCHEMA_PATH)
        subject_schema = self._verified_json(SUBJECT_SCHEMA_PATH)
        _validate_instance(self.catalog, catalog_schema, "adapter-input-catalog.json")
        self._subject_schema = subject_schema

        self.base_schema = self._verified_json(BASE_SCHEMA_PATH)
        self.extension_schema = self._verified_json(EXTENSION_SCHEMA_PATH)
        if self._manifest_entries[BASE_SCHEMA_PATH]["sha256"] != BASE_SCHEMA_SHA256:
            _fail("active Schema 2.1 digest does not match the frozen Adapter contract")
        if self._manifest_entries[EXTENSION_SCHEMA_PATH]["sha256"] != EXTENSION_SCHEMA_SHA256:
            _fail("active Java extension schema digest does not match the frozen Adapter contract")
        try:
            Draft202012Validator.check_schema(self.base_schema)
            Draft202012Validator.check_schema(self.extension_schema)
        except SchemaError as exc:
            raise ParserPackageError(f"active Parser schema is invalid: {exc.message}") from exc
        self._validators: _ValidatorBundle | None = None

    def _validator_bundle(self) -> _ValidatorBundle:
        # Hash actual bytes, never path/mtime, before using this owner's bundle.
        for relative in (BASE_SCHEMA_PATH, EXTENSION_SCHEMA_PATH):
            if hash_file(safe_declared_path(self.root, relative)) != self._verified[relative]:
                _fail(f"declared Parser schema changed during operation: {relative}")
        if self._validators is None:
            self._validators = _ValidatorBundle(
                self.base_schema,
                self.extension_schema,
                authenticated_sha256=(self._verified[BASE_SCHEMA_PATH][1], self._verified[EXTENSION_SCHEMA_PATH][1]),
            )
        if self._validators.identity[:2] != (
            hashlib.sha256(_ValidatorBundle._key(self.base_schema).encode()).hexdigest(),
            hashlib.sha256(_ValidatorBundle._key(self.extension_schema).encode()).hexdigest(),
        ):
            _fail("parsed Parser schema changed during operation")
        return self._validators

    @classmethod
    def open(cls, input_root: str | Path) -> ExportContext:
        return cls(input_root)

    def subject_ids(self, *, monolith_only: bool = True) -> tuple[str, ...]:
        subjects = self.catalog["subjects"]
        return tuple(
            str(item["subject_id"]) for item in subjects if not monolith_only or item["system_kind"] == "MONOLITH"
        )

    def _validate_catalog_basics(self) -> None:
        catalog = self.catalog
        exact = {
            "contract_version": CATALOG_CONTRACT,
            "export_id": EXPORT_ID,
            "profile_id": PROFILE_ID,
            "parser_final_gate": PARSER_GATE,
            "export_root": ".",
            "subject_count": 10,
            "monolith_count": 5,
            "microservice_count": 5,
            "semantic_package_count": 20,
            "derivation_package_count": 10,
            "final_export_manifest_path": "export-manifest.json",
            "final_checksum_path": "checksums.sha256",
        }
        for key, expected in exact.items():
            if catalog.get(key) != expected:
                _fail(f"catalog {key} must be exactly {expected!r}")
        if catalog.get("overall_semantic_repeatability") != "PASS":
            _fail("catalog semantic repeatability gate is not PASS")
        if catalog.get("overall_derivation_repeatability") != "PASS":
            _fail("catalog derivation repeatability gate is not PASS")

        schemas = catalog.get("schemas")
        if not isinstance(schemas, Mapping):
            _fail("catalog schemas must be an object")
        active_base = schemas.get("active_schema_2_1")
        active_extension = schemas.get("active_java_extension_schema_r2")
        if active_base != {"path": BASE_SCHEMA_PATH, "sha256": BASE_SCHEMA_SHA256}:
            _fail("catalog active Schema 2.1 declaration is not the frozen path/hash")
        if active_extension != {
            "path": EXTENSION_SCHEMA_PATH,
            "sha256": EXTENSION_SCHEMA_SHA256,
        }:
            _fail("catalog active Java extension schema declaration is not the frozen path/hash")

        subjects = catalog.get("subjects")
        if not isinstance(subjects, list) or len(subjects) != 10:
            _fail("catalog must contain exactly ten subject entries")
        ids: list[str] = []
        directories: set[str] = set()
        adapter_paths: set[str] = set()
        for expected_order, item in enumerate(subjects, start=1):
            if not isinstance(item, Mapping):
                _fail("catalog subject entry must be an object")
            if item.get("order") != expected_order:
                _fail("catalog subject orders must be exactly 1..10")
            subject_id = item.get("subject_id")
            if not isinstance(subject_id, str):
                _fail("catalog subject_id must be a string")
            ids.append(subject_id)
            expected_kind = "MONOLITH" if expected_order <= 5 else "MICROSERVICE"
            if item.get("system_kind") != expected_kind:
                _fail(f"catalog system_kind mismatch for {subject_id}")
            directory = normalize_relative_path(str(item.get("subject_directory")))
            adapter_path = normalize_relative_path(str(item.get("adapter_input_path")))
            expected_directory = f"subjects/{expected_order:02d}-{subject_id}"
            if directory != expected_directory:
                _fail(f"catalog subject_directory mismatch for {subject_id}")
            if adapter_path != f"{directory}/adapter-input.json":
                _fail(f"catalog adapter_input_path mismatch for {subject_id}")
            folded_directory = directory.casefold()
            folded_adapter = adapter_path.casefold()
            if folded_directory in directories or folded_adapter in adapter_paths:
                _fail("catalog contains duplicate/case-colliding subject paths")
            directories.add(folded_directory)
            adapter_paths.add(folded_adapter)
        if tuple(ids) != EXPECTED_SUBJECTS or len(set(ids)) != 10:
            _fail("catalog subject IDs/order do not match the frozen ten-subject profile")

    def _validate_export_manifest(self) -> dict[str, dict[str, Any]]:
        manifest = self.export_manifest
        if manifest.get("contract_version") != EXPORT_MANIFEST_CONTRACT:
            _fail("wrong export-manifest contract_version")
        if manifest.get("export_id") != EXPORT_ID:
            _fail("wrong export-manifest export_id")
        if manifest.get("path_order") != "UNSIGNED_UTF8_BYTEWISE":
            _fail("wrong export-manifest path order policy")
        files = manifest.get("files")
        if not isinstance(files, list) or not files:
            _fail("export-manifest files must be a non-empty array")
        entries: dict[str, dict[str, Any]] = {}
        ordered: list[str] = []
        folded: set[str] = set()
        for item in files:
            if not isinstance(item, Mapping):
                _fail("export-manifest member must be an object")
            relative = normalize_relative_path(str(item.get("path")))
            if relative in entries or relative.casefold() in folded:
                _fail(f"duplicate/case-colliding export-manifest path: {relative}")
            expected_bytes = item.get("bytes")
            if not isinstance(expected_bytes, int) or isinstance(expected_bytes, bool) or expected_bytes < 0:
                _fail(f"invalid export-manifest byte size for {relative}")
            digest = _require_sha256(item.get("sha256"), f"export-manifest {relative} sha256")
            copied = dict(item)
            copied["path"] = relative
            copied["sha256"] = digest
            entries[relative] = copied
            ordered.append(relative)
            folded.add(relative.casefold())
        if ordered != sorted(ordered, key=lambda value: value.encode("utf-8")):
            _fail("export-manifest paths are not unsigned UTF-8 bytewise ordered")
        return entries

    def _load_checksums(self, path: Path) -> tuple[dict[str, str], list[str]]:
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeError) as exc:
            raise ParserPackageError(f"cannot read export checksums: {exc}") from exc
        if text.startswith("\ufeff") or "\r" in text or not text.endswith("\n"):
            _fail("export checksums must be UTF-8/LF with one final LF")
        entries: dict[str, str] = {}
        order: list[str] = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            match = _CHECKSUM_RE.fullmatch(line)
            if match is None:
                _fail(f"invalid checksums.sha256 line {line_number}")
            digest, raw_path = match.groups()
            relative = normalize_relative_path(raw_path)
            if relative in entries:
                _fail(f"duplicate checksum path: {relative}")
            entries[relative] = digest
            order.append(relative)
        return entries, order

    def _validate_export_integrity(self, manifest_path: Path, checksum_path: Path) -> None:
        integrity = self.export_integrity
        exact = {
            "contract_version": EXPORT_INTEGRITY_CONTRACT,
            "export_id": EXPORT_ID,
            "source_final_gate": PARSER_GATE,
            "final_gate": EXPORT_GATE,
            "status": "PASS",
            "manifest_replay_status": "PASS",
            "missing_count": 0,
            "extra_count": 0,
            "modified_count": 0,
            "duplicate_normalized_path_count": 0,
            "case_fold_collision_count": 0,
            "symlink_count": 0,
            "reparse_point_count": 0,
            "hard_link_count": 0,
        }
        for key, expected in exact.items():
            if integrity.get(key) != expected:
                _fail(f"export-integrity {key} must be exactly {expected!r}")
        if integrity.get("manifest_file_count") != len(self._manifest_entries):
            _fail("export-integrity manifest_file_count mismatch")
        selected = integrity.get("selected_source_package_counts")
        expected_selected = {
            "semantic_packages": 20,
            "semantic_subjects": 10,
            "schema_r2_validation_envelopes": 20,
            "derivation_packages": 10,
            "derivation_subjects": 5,
        }
        if selected != expected_selected:
            _fail("export-integrity selected package/subject counts are not exact")
        if sha256_file(manifest_path) != integrity.get("export_manifest_sha256"):
            _fail("export-manifest raw hash does not match export-integrity")
        if sha256_file(checksum_path) != integrity.get("checksums_sha256"):
            _fail("checksums.sha256 raw hash does not match export-integrity")
        for key in (
            "semantic_package_validation",
            "semantic_subject_validation",
            "schema_r2_envelope_validation",
            "derivation_package_validation",
            "derivation_subject_validation",
            "catalog_validation",
            "subject_manifest_validation",
            "adapter_path_validation",
        ):
            value = integrity.get(key)
            if not isinstance(value, Mapping) or value.get("status") != "PASS":
                _fail(f"export-integrity gate {key} is not PASS")

    def _verify_export_member(self, relative: str) -> tuple[int, str]:
        canonical = normalize_relative_path(relative)
        entry = self._manifest_entries.get(canonical)
        if entry is None:
            _fail(f"attempt to access a path not declared by export-manifest.json: {canonical}")
        cached = self._verified.get(canonical)
        if cached is not None:
            return cached
        path = safe_declared_path(self.root, canonical)
        actual = hash_file(path)
        expected = (int(entry["bytes"]), str(entry["sha256"]))
        if actual != expected:
            _fail(f"declared Parser member size/hash mismatch for {canonical}: expected {expected}, got {actual}")
        if self._checksum_entries.get(canonical) != expected[1]:
            _fail(f"declared Parser member is absent or inconsistent in checksums.sha256: {canonical}")
        self._verified[canonical] = actual
        return actual

    def _verified_json(self, relative: str) -> dict[str, Any]:
        self._verify_export_member(relative)
        return load_json_strict(safe_declared_path(self.root, relative))

    def _catalog_entry(self, subject_id: str) -> dict[str, Any]:
        matches = [item for item in self.catalog["subjects"] if item["subject_id"] == subject_id]
        if len(matches) != 1:
            _fail(f"subject is not uniquely declared by the active catalog: {subject_id}")
        return dict(matches[0])

    def load_subject(self, subject_id: str) -> SubjectContract:
        cached = self._subject_cache.get(subject_id)
        if cached is not None:
            return cached
        entry = self._catalog_entry(subject_id)
        if entry["system_kind"] != "MONOLITH":
            _fail(f"Adapter study subject must be MONOLITH: {subject_id}")

        manifest_relative = str(entry["adapter_input_path"])
        manifest = self._verified_json(manifest_relative)
        _validate_instance(manifest, self._subject_schema, manifest_relative)
        self._validate_subject_manifest(entry, manifest)
        semantic = manifest["semantic"]

        package_manifest_relative = str(semantic["package_manifest_path"])
        package_integrity_relative = str(semantic["package_integrity_path"])
        package_manifest = self._verified_json(package_manifest_relative)
        package_integrity = self._verified_json(package_integrity_relative)
        package_report = self._replay_package(manifest, package_manifest, package_integrity)

        # Every selected non-package path is also an export member.  The
        # validation envelope is outside the package but still declared by the
        # subject contract, so verify it independently.
        self._verify_export_member(str(semantic["validation_envelope_path"]))

        canonical_relative = str(semantic["canonical_bundle_path"])
        extension_relative = str(semantic["java_extension_path"])
        canonical_path = safe_declared_path(self.root, canonical_relative)
        extension_path = safe_declared_path(self.root, extension_relative)
        canonical_report = _validate_canonical_bundle_streaming(
            canonical_path,
            self.base_schema,
            self.extension_schema,
            manifest,
            bundle=self._validator_bundle(),
        )
        extension_report = _validate_extension_wrapper_streaming(
            extension_path,
            self.base_schema,
            self.extension_schema,
            manifest,
            canonical_report,
            bundle=self._validator_bundle(),
        )

        report = {
            "export_id": EXPORT_ID,
            "final_gate": EXPORT_GATE,
            "export_status": "PASS",
            "package": package_report,
            "canonical_schema_validation": canonical_report,
            "extension_schema_validation": extension_report,
        }
        contract = SubjectContract(
            root=self.root,
            catalog=self.catalog,
            catalog_entry=entry,
            manifest=manifest,
            canonical_path=canonical_path,
            extension_path=extension_path,
            package_manifest_path=safe_declared_path(self.root, package_manifest_relative),
            package_integrity_path=safe_declared_path(self.root, package_integrity_relative),
            base_schema_path=safe_declared_path(self.root, BASE_SCHEMA_PATH),
            extension_schema_path=safe_declared_path(self.root, EXTENSION_SCHEMA_PATH),
            export_integrity=report,
        )
        self._subject_cache[subject_id] = contract
        return contract

    def _validate_subject_manifest(self, entry: Mapping[str, Any], manifest: Mapping[str, Any]) -> None:
        exact = {
            "contract_version": SUBJECT_CONTRACT,
            "profile_id": PROFILE_ID,
            "parser_final_gate": PARSER_GATE,
            "subject_id": entry["subject_id"],
            "display_name": entry["display_name"],
            "system_kind": "MONOLITH",
            "subject_directory": entry["subject_directory"],
            "classification": "SCHEMA_CONTRACT_REVALIDATED",
        }
        for key, expected in exact.items():
            if manifest.get(key) != expected:
                _fail(f"subject manifest {key} must be exactly {expected!r}")
        for key in ("repository_identity", "repository_revision", "repository_tree"):
            if not isinstance(manifest.get(key), str) or not manifest[key]:
                _fail(f"subject manifest {key} is missing")

        semantic = manifest.get("semantic")
        if not isinstance(semantic, Mapping):
            _fail("subject manifest semantic section is missing")
        if semantic.get("primary_repetition") != 1:
            _fail("only semantic primary_repetition 1 is admissible")
        if semantic.get("repeatability_status") != "PASS" or semantic.get("silent_loss_count") != 0:
            _fail("subject semantic repeatability/silent-loss gate failed")
        primary_root = normalize_relative_path(str(semantic.get("primary_package_root")))
        expected_root = f"{entry['subject_directory']}/semantic/repetition-1"
        if primary_root != expected_root:
            _fail("subject primary package root is not the declared repetition-1 root")
        secondary = semantic.get("secondary_package_root")
        if secondary != f"{entry['subject_directory']}/semantic/repetition-2":
            _fail("subject secondary package declaration is malformed")

        expected_paths = {
            "canonical_bundle_path": f"{primary_root}/canonical-bundle.json",
            "java_extension_path": f"{primary_root}/java-static-semantics-extension.json",
            "evidence_sidecar_path": f"{primary_root}/evidence-sidecar.json",
            "path_scope_ledger_path": f"{primary_root}/java-path-scope-ledger.json",
            "coverage_loss_record_path": f"{primary_root}/native-coverage-loss-record.json",
            "execution_record_path": f"{primary_root}/execution-record.json",
            "execution_telemetry_path": f"{primary_root}/execution-telemetry.json",
            "package_manifest_path": f"{primary_root}/package-manifest.json",
            "package_integrity_path": f"{primary_root}/package-integrity.json",
            "active_base_schema_path": BASE_SCHEMA_PATH,
            "active_extension_schema_path": EXTENSION_SCHEMA_PATH,
        }
        for key, expected in expected_paths.items():
            if semantic.get(key) != expected:
                _fail(f"subject semantic path {key} is not the exact declared repetition-1 path")

        canonical_entry = self._manifest_entries.get(expected_paths["canonical_bundle_path"])
        extension_entry = self._manifest_entries.get(expected_paths["java_extension_path"])
        if canonical_entry is None or extension_entry is None:
            _fail("subject scientific payload path is absent from export-manifest.json")
        if semantic.get("canonical_sha256") != canonical_entry["sha256"]:
            _fail("subject canonical SHA-256 disagrees with export manifest")
        if semantic.get("canonical_bytes") != canonical_entry["bytes"]:
            _fail("subject canonical byte count disagrees with export manifest")
        if semantic.get("extension_sha256") != extension_entry["sha256"]:
            _fail("subject extension SHA-256 disagrees with export manifest")
        if semantic.get("extension_bytes") != extension_entry["bytes"]:
            _fail("subject extension byte count disagrees with export manifest")

        families = manifest.get("available_fact_families")
        required_families = set(self.base_schema["required"]) | {
            "declarations",
            "structural_relations",
            "annotation_targets",
            "invocation_details",
            "native_candidate_universe",
            "generated_source_provenance",
            "coverage_families",
            "requirement_refs",
        }
        if not isinstance(families, list) or len(families) != len(set(families)):
            _fail("subject available_fact_families must be a unique array")
        if not required_families.issubset(families):
            _fail("subject manifest omits one or more required active fact families")
        service = manifest.get("service_dependency")
        if not isinstance(service, Mapping) or service.get("applicable") is not False:
            _fail("monolith service_dependency must be explicitly not applicable")

    def _replay_package(
        self,
        subject_manifest: Mapping[str, Any],
        package_manifest: Mapping[str, Any],
        package_integrity: Mapping[str, Any],
    ) -> dict[str, Any]:
        semantic = subject_manifest["semantic"]
        primary_root = str(semantic["primary_package_root"])
        if package_manifest.get("manifest_version") != "final-scientific-package-v2":
            _fail("wrong scientific package manifest version")
        if package_manifest.get("digest_policy") != _PACKAGE_DIGEST_POLICY:
            _fail("wrong scientific package member digest policy")
        members = package_manifest.get("members")
        if not isinstance(members, list) or not members:
            _fail("scientific package manifest has no members")

        by_path: dict[str, dict[str, Any]] = {}
        folded: set[str] = set()
        for member in members:
            if not isinstance(member, Mapping):
                _fail("scientific package member must be an object")
            local = normalize_relative_path(str(member.get("path")))
            if local in by_path or local.casefold() in folded:
                _fail(f"duplicate/case-colliding scientific package member: {local}")
            combined = normalize_relative_path(f"{primary_root}/{local}")
            actual_bytes, actual_sha = self._verify_export_member(combined)
            expected_bytes = member.get("bytes")
            expected_sha = _require_sha256(member.get("sha256"), f"package member {local} sha256")
            if expected_bytes != actual_bytes or expected_sha != actual_sha:
                _fail(f"scientific package member replay failed for {combined}")
            if not isinstance(member.get("role"), str) or not member["role"]:
                _fail(f"scientific package member role is missing for {local}")
            by_path[local] = dict(member)
            folded.add(local.casefold())

        required_member_keys = (
            "canonical_bundle_path",
            "java_extension_path",
            "evidence_sidecar_path",
            "path_scope_ledger_path",
            "coverage_loss_record_path",
            "execution_record_path",
            "execution_telemetry_path",
        )
        for key in required_member_keys:
            declared = str(semantic[key])
            prefix = f"{primary_root}/"
            if not declared.startswith(prefix) or declared[len(prefix) :] not in by_path:
                _fail(f"subject-declared package member is absent from package-manifest.json: {key}")
        canonical_member = by_path["canonical-bundle.json"]
        extension_member = by_path["java-static-semantics-extension.json"]
        if canonical_member["role"] != "CANONICAL_SCIENTIFIC_PAYLOAD":
            _fail("canonical bundle has the wrong scientific package role")
        if extension_member["role"] != "JAVA_STATIC_SEMANTICS_EXTENSION":
            _fail("Java extension has the wrong scientific package role")

        if package_integrity.get("integrity_version") != package_manifest["manifest_version"]:
            _fail("package integrity/manifest version disagreement")
        manifest_relative = str(semantic["package_manifest_path"])
        manifest_digest = self._verify_export_member(manifest_relative)[1]
        if package_integrity.get("manifest_digest") != manifest_digest:
            _fail("package-integrity manifest_digest does not replay raw package-manifest bytes")
        if package_integrity.get("manifest_digest_policy") != _PACKAGE_MANIFEST_POLICY:
            _fail("wrong package manifest digest policy")
        if package_integrity.get("package_set_digest_policy") != _PACKAGE_SET_POLICY:
            _fail("wrong package set digest policy")
        for key in (
            "package_set_digest",
            "content_seal",
            "custody_seal",
            "approval_sha256",
            "authority_sha256",
            "registry_sha256",
            "source_classpath_runtime_pre_digest",
            "source_classpath_runtime_post_digest",
        ):
            _require_sha256(package_integrity.get(key), f"package-integrity {key}")
        validator_results = package_integrity.get("validator_results")
        if not isinstance(validator_results, Mapping) or not validator_results:
            _fail("package-integrity validator_results are missing")
        if any(value != "PASS" for value in validator_results.values()):
            _fail("one or more package-integrity validator results are not PASS")

        # The member hashes and the only explicitly reproducible outer digest
        # (manifest_digest) are replayed above.  The package-set and seal fields
        # do not specify a byte framing/canonicalisation algorithm, so deriving
        # one here would invent custody semantics.  Preserve and report them.
        return {
            "manifest_version": package_manifest["manifest_version"],
            "member_count": len(by_path),
            "member_replay": "PASS",
            "manifest_digest_replay": "PASS",
            "package_set_digest": package_integrity["package_set_digest"],
            "package_set_digest_rederived": False,
            "opaque_seals_rederived": False,
            "opaque_derivation_reason": "NO_BYTE_FRAMING_OR_CANONICALIZATION_ALGORITHM_DECLARED",
        }


def _extension_validators(
    base_schema: Mapping[str, Any], extension_schema: Mapping[str, Any]
) -> tuple[Draft202012Validator, Draft202012Validator]:
    wrapper_property = base_schema["properties"]["extensions"]
    wrapper_validator = _subschema_validator(base_schema, wrapper_property["items"])
    payload_validator = Draft202012Validator(extension_schema)
    return wrapper_validator, payload_validator


def _validate_extension_item(
    wrapper: Any,
    wrapper_validator: Draft202012Validator,
    payload_validator: Draft202012Validator,
    *,
    analysis_id: str,
    label: str,
    annotation_validator: _InstanceValidator | None = None,
) -> tuple[str, str, str, set[str], set[str]]:
    if not isinstance(wrapper, Mapping):
        _fail(f"{label} extension item must be an object")
    _validate_with(wrapper_validator, wrapper, f"{label} wrapper")
    payload = wrapper.get("payload")
    if not isinstance(payload, Mapping):
        _fail(f"{label} payload must be an object")
    annotation = wrapper.get("namespace") == "org.mono2micro.java.annotationoccurrences"
    if annotation and annotation_validator is not None:
        _validate_with(annotation_validator, payload, f"{label} annotation occurrence payload")
    else:
        _validate_with(payload_validator, payload, f"{label} payload")
    if wrapper.get("namespace") != "org.mono2micro.java.staticsemantics" and not (annotation and annotation_validator):
        _fail(f"{label} has the wrong Java extension namespace")
    if wrapper.get("version") != "1.0.0" or wrapper.get("profile_id") != PROFILE_ID:
        _fail(f"{label} has the wrong Java extension version/profile")
    if wrapper.get("required_semantics") is not True:
        _fail(f"{label} must mark Java static semantics as required")
    expected_schema = "java-annotation-occurrence-extension-v1" if annotation else "java-static-semantics-extension-v1"
    if payload.get("schema_version") != expected_schema:
        _fail(f"{label} has the wrong payload schema_version")
    if payload.get("profile_id") != PROFILE_ID or payload.get("base_analysis_id") != analysis_id:
        _fail(f"{label} payload does not bind to the active profile/analysis")
    source_file_id = payload.get("source_file_id")
    if not isinstance(source_file_id, str):
        _fail(f"{label} payload source_file_id is missing")
    if wrapper.get("subjects") != [source_file_id]:
        _fail(f"{label} wrapper subjects must contain exactly its source_file_id")
    extension_id = wrapper.get("id")
    if not isinstance(extension_id, str):
        _fail(f"{label} extension ID is missing")

    defined_ids: set[str] = set()
    semantic_keys: set[str] = set()
    families = (
        ("application_values", "default_values")
        if annotation
        else ("declarations", "structural_relations", "annotation_targets", "invocation_details")
    )
    for family in families:
        values = payload.get(family)
        if not isinstance(values, list):
            _fail(f"{label} payload family {family} is not an array")
        for item in values:
            if not isinstance(item, Mapping):
                _fail(f"{label} payload family {family} contains a non-object")
            identifier = item.get("id")
            semantic_key = item.get("semantic_key")
            if not isinstance(identifier, str) or identifier in defined_ids:
                _fail(f"{label} contains a duplicate/missing payload ID")
            if not isinstance(semantic_key, str) or semantic_key in semantic_keys:
                _fail(f"{label} contains a duplicate/missing payload semantic key")
            defined_ids.add(identifier)
            semantic_keys.add(semantic_key)
    return extension_id, source_file_id, _canonical_json_digest(wrapper), defined_ids, semantic_keys


def _validate_canonical_bundle_streaming(
    path: Path,
    base_schema: Mapping[str, Any],
    extension_schema: Mapping[str, Any],
    subject_manifest: Mapping[str, Any],
    *,
    bundle: _ValidatorBundle | None = None,
) -> dict[str, Any]:
    properties = base_schema.get("properties")
    required = base_schema.get("required")
    if not isinstance(properties, Mapping) or not isinstance(required, list):
        _fail("active base schema lacks root properties/required declarations")

    validators: dict[str, Draft202012Validator] = {}
    array_families: set[str] = set()
    min_items: dict[str, int] = {}
    for family, declaration in properties.items():
        if not isinstance(declaration, Mapping):
            _fail(f"active base schema property is malformed: {family}")
        if declaration.get("type") == "array":
            array_families.add(family)
            validators[family] = (
                bundle.subschema(declaration["items"])
                if bundle is not None
                else _subschema_validator(base_schema, declaration["items"])
            )
            min_items[family] = int(declaration.get("minItems", 0))
        else:
            validators[family] = (
                bundle.subschema(declaration) if bundle is not None else _subschema_validator(base_schema, declaration)
            )

    wrapper_validator, payload_validator = (
        bundle.extension_validators() if bundle is not None else _extension_validators(base_schema, extension_schema)
    )
    seen: set[str] = set()
    counts: dict[str, int] = {}
    global_ids: set[str] = set()
    global_semantic_keys: set[str] = set()
    source_file_ids: set[str] = set()
    extension_source_ids: set[tuple[str, str]] = set()
    extension_ids: set[str] = set()
    extension_records: list[tuple[str, str, str]] = []
    analysis_id = ""
    active_profile = False

    for event in stream_top_level(path):
        family = event.family
        if family not in properties:
            _fail(f"canonical bundle contains undeclared top-level family: {family}")
        if event.kind in {"start_array", "value"}:
            if family in seen:
                _fail(f"canonical bundle repeats top-level family: {family}")
            seen.add(family)
        if event.kind == "start_array":
            if family not in array_families:
                _fail(f"canonical family {family} must not be an array")
            counts[family] = 0
            continue
        if event.kind == "end_array":
            count = int(event.count or 0)
            counts[family] = count
            if count < min_items.get(family, 0):
                _fail(f"canonical family {family} violates active minItems")
            continue
        if event.kind == "value" and family in array_families:
            _fail(f"canonical family {family} must be an array")

        value = event.value
        _validate_with(validators[family], value, f"canonical {family}[{event.index}]")
        if event.kind == "item":
            counts[family] = counts.get(family, 0) + 1
        if not isinstance(value, Mapping):
            continue
        if family == "analysis":
            candidate = value.get("analysis_id")
            if not isinstance(candidate, str):
                _fail("canonical analysis_id is missing")
            analysis_id = candidate
            active_profile = PROFILE_ID in value.get("active_profiles", [])
        identifier = _defined_id(family, value)
        if identifier is not None:
            if identifier in global_ids:
                _fail(f"duplicate canonical fact ID: {identifier}")
            global_ids.add(identifier)
        semantic_key = value.get("semantic_key")
        if isinstance(semantic_key, str):
            if semantic_key in global_semantic_keys:
                _fail(f"duplicate canonical semantic key: {semantic_key}")
            global_semantic_keys.add(semantic_key)
        if family == "source_files":
            source_id = value.get("id")
            if isinstance(source_id, str) and (
                bundle is None or bundle.annotation_validator() is None or value.get("parse_status") != "NOT_ATTEMPTED"
            ):
                source_file_ids.add(source_id)
            normalize_relative_path(str(value.get("path")))
        elif family == "extensions":
            if not analysis_id:
                _fail("canonical analysis must precede extension validation")
            result = _validate_extension_item(
                value,
                wrapper_validator,
                payload_validator,
                analysis_id=analysis_id,
                label=f"canonical extensions[{event.index}]",
                annotation_validator=bundle.annotation_validator() if bundle else None,
            )
            extension_id, source_id, digest, payload_ids, payload_keys = result
            source_key = (str(value["namespace"]), source_id)
            if extension_id in extension_ids or source_key in extension_source_ids:
                _fail("duplicate canonical extension ID or source_file_id")
            if global_ids.intersection(payload_ids):
                _fail("canonical Java extension payload ID collides with another canonical fact")
            if global_semantic_keys.intersection(payload_keys):
                _fail("canonical Java extension semantic key collides with another canonical fact")
            extension_ids.add(extension_id)
            extension_source_ids.add(source_key)
            global_ids.update(payload_ids)
            global_semantic_keys.update(payload_keys)
            extension_records.append((extension_id, source_id, digest))

    missing = set(required) - seen
    extra = seen - set(properties)
    if missing or extra:
        _fail(f"canonical top-level family set mismatch; missing={sorted(missing)}, extra={sorted(extra)}")
    if not analysis_id:
        _fail("canonical analysis_id is absent")
    namespaces = {"org.mono2micro.java.staticsemantics"}
    if active_profile and bundle is not None and bundle.annotation_validator() is not None:
        namespaces.add("org.mono2micro.java.annotationoccurrences")
    if any(
        source_file_ids != {source for ns, source in extension_source_ids if ns == namespace}
        for namespace in namespaces
    ):
        _fail("canonical Java extension source-file coverage is not exactly one payload per source file")
    expected_profile = subject_manifest["profile_id"]
    if expected_profile != PROFILE_ID:
        _fail("subject profile changed during canonical validation")
    return {
        "status": "PASS",
        "analysis_id": analysis_id,
        "family_counts": counts,
        "unique_defined_id_count": len(global_ids),
        "unique_semantic_key_count": len(global_semantic_keys),
        "source_file_count": len(source_file_ids),
        "extension_count": len(extension_records),
        "extension_records": extension_records,
    }


def _validate_extension_wrapper_streaming(
    path: Path,
    base_schema: Mapping[str, Any],
    extension_schema: Mapping[str, Any],
    subject_manifest: Mapping[str, Any],
    canonical_report: Mapping[str, Any],
    *,
    bundle: _ValidatorBundle | None = None,
) -> dict[str, Any]:
    wrapper_validator, payload_validator = (
        bundle.extension_validators() if bundle is not None else _extension_validators(base_schema, extension_schema)
    )
    expected_keys = {"extension_version", "base_canonical_sha256", "extensions"}
    seen: set[str] = set()
    records: list[tuple[str, str, str]] = []
    extension_ids: set[str] = set()
    source_ids: set[tuple[str, str]] = set()
    payload_ids: set[str] = set()
    payload_keys: set[str] = set()
    analysis_id = str(canonical_report["analysis_id"])

    for event in stream_top_level(path):
        family = event.family
        if family not in expected_keys:
            _fail(f"Java extension wrapper contains undeclared top-level key: {family}")
        if event.kind in {"start_array", "value"}:
            if family in seen:
                _fail(f"Java extension wrapper repeats top-level key: {family}")
            seen.add(family)
        if family == "extensions":
            if event.kind == "value":
                _fail("Java extension wrapper extensions member must be an array")
            if event.kind != "item":
                continue
            result = _validate_extension_item(
                event.value,
                wrapper_validator,
                payload_validator,
                analysis_id=analysis_id,
                label=f"external extensions[{event.index}]",
                annotation_validator=bundle.annotation_validator() if bundle else None,
            )
            extension_id, source_id, digest, item_ids, item_keys = result
            source_key = (str(event.value["namespace"]), source_id)
            if extension_id in extension_ids or source_key in source_ids:
                _fail("duplicate external extension ID or source_file_id")
            if payload_ids.intersection(item_ids) or payload_keys.intersection(item_keys):
                _fail("duplicate external Java extension payload ID or semantic key")
            extension_ids.add(extension_id)
            source_ids.add(source_key)
            payload_ids.update(item_ids)
            payload_keys.update(item_keys)
            records.append((extension_id, source_id, digest))
        elif event.kind == "value":
            if family == "extension_version" and event.value != "java-static-semantics-extension-v1":
                _fail("Java extension wrapper has the wrong extension_version")
            if family == "base_canonical_sha256" and event.value != subject_manifest["semantic"]["canonical_sha256"]:
                _fail("Java extension wrapper base hash does not match repetition-1 canonical bytes")
        elif event.kind in {"start_array", "item", "end_array"}:
            _fail(f"Java extension wrapper scalar {family} has the wrong JSON type")

    if seen != expected_keys:
        _fail(f"Java extension wrapper key set mismatch: {sorted(seen)}")
    canonical_records = [tuple(item) for item in canonical_report["extension_records"]]
    if records != canonical_records:
        _fail("external Java extension wrappers do not exactly replay canonical extension wrappers")
    if len(records) != int(canonical_report["extension_count"]):
        _fail("external Java extension count does not match canonical source-file count")
    return {
        "status": "PASS",
        "extension_count": len(records),
        "payload_defined_id_count": len(payload_ids),
        "payload_semantic_key_count": len(payload_keys),
        "wrapper_replay": "PASS",
    }


def load_subject(input_root: str | Path, subject_id: str) -> SubjectContract:
    """Convenience entry point for callers that need one verified subject."""

    return ExportContext.open(input_root).load_subject(subject_id)
