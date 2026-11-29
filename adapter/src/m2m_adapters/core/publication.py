"""Atomic publication and checksum verification for Adapter run packages."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, NoReturn
from weakref import WeakValueDictionary

from .governance import (
    deterministic_run_id,
    relative_artifact_path,
    validate_governance_directory,
)
from .profile import RUN_CONTRACT
from .serialization import utf8_sort_key


@dataclass(frozen=True)
class VerificationReceipt:
    run_id: str
    method: str
    subject_id: str
    terminal: str
    scientific_profile_id: str
    scientific_digest: str
    package_digest: str
    scientific_members: tuple[str, ...]
    package_members: tuple[str, ...]
    identity_digests: tuple[tuple[str, str], ...]
    parser_input_root: Path
    parser_files: tuple[tuple[Path, str], ...]
    method_evidence_json: bytes
    _result_json: bytes
    _issuer: object


_ISSUED_RECEIPTS: WeakValueDictionary[object, VerificationReceipt] = WeakValueDictionary()


@dataclass(frozen=True)
class _PublicationScope:
    """Single-use authority for one already verified staging operation only."""

    receipt: VerificationReceipt
    root: Path
    root_identity: tuple[int, int]
    process_id: int
    _issuer: object

    def __reduce__(self) -> NoReturn:
        raise TypeError("local publication scopes cannot be serialized or copied")


_ISSUED_PUBLICATIONS: WeakValueDictionary[object, _PublicationScope] = WeakValueDictionary()


def _directory_identity(root: Path) -> tuple[int, int]:
    info = root.stat()
    return info.st_dev, info.st_ino


def _consume_publication_scope(scope: _PublicationScope, root: Path, receipt: VerificationReceipt | None) -> None:
    if not isinstance(scope, _PublicationScope) or _ISSUED_PUBLICATIONS.pop(scope._issuer, None) is not scope:
        raise ValueError("publication scope was not issued for this operation")
    if (
        scope.process_id != os.getpid()
        or scope.root != root.resolve(strict=True)
        or scope.root_identity != _directory_identity(root)
        or scope.receipt is not receipt
        or not isinstance(receipt, VerificationReceipt)
        or _ISSUED_RECEIPTS.get(receipt._issuer) is not receipt
    ):
        raise ValueError("publication scope process, root, or receipt changed")


SCIENTIFIC_CHECKSUM_FILE = "checksums.sha256"
PACKAGE_CHECKSUM_FILE = "package-checksums.sha256"
EXECUTION_RECORD_FILE = "execution-record.json"
SCIENTIFIC_EXCLUSIONS = frozenset({SCIENTIFIC_CHECKSUM_FILE, PACKAGE_CHECKSUM_FILE, EXECUTION_RECORD_FILE})
PACKAGE_EXCLUSIONS = frozenset({PACKAGE_CHECKSUM_FILE})
_CHECKSUM_LINE = re.compile(r"^([0-9a-f]{64})  ([^\r\n]+)$")


def sha256_file(path: str | os.PathLike[str]) -> str:
    """Hash a file with bounded memory and return lower-case hexadecimal."""

    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_fingerprint(path: str | os.PathLike[str]) -> dict[str, int | str]:
    file_path = Path(path)
    return {"bytes": file_path.stat().st_size, "sha256": sha256_file(file_path)}


def _is_reparse_point(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except FileNotFoundError:
        return False
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _contained_path(root: Path, relative: str) -> Path:
    normalized = relative_artifact_path(relative)
    candidate = root / Path(*PurePosixPath(normalized).parts)
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError as error:
        raise ValueError(f"package path escapes run root: {relative}") from error
    return candidate


def _iter_regular_files(
    root: Path,
    *,
    exclude: Iterable[str] = (),
) -> Iterator[tuple[str, Path]]:
    """Yield contained regular files in UTF-8 bytewise relative-path order."""

    from .custody import assert_no_reparse_ancestors

    assert_no_reparse_ancestors(root)
    resolved_root = root.resolve()
    if not root.is_dir() or _is_reparse_point(root):
        raise ValueError(f"run root must be a real directory, not a link/reparse point: {root}")
    exclusions = set(exclude)
    records: list[tuple[str, Path]] = []
    for directory, directory_names, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        if _is_reparse_point(current):
            raise ValueError(f"reparse-point directory is prohibited in a run package: {current}")
        retained_directories: list[str] = []
        for name in directory_names:
            child = current / name
            if _is_reparse_point(child):
                raise ValueError(f"linked/reparse-point directory is prohibited in a run package: {child}")
            retained_directories.append(name)
        directory_names[:] = retained_directories
        for name in filenames:
            path = current / name
            if _is_reparse_point(path) or not path.is_file():
                raise ValueError(f"run member must be a regular, non-linked file: {path}")
            relative = path.relative_to(root).as_posix()
            relative_artifact_path(relative)
            if relative in exclusions:
                continue
            try:
                path.resolve().relative_to(resolved_root)
            except ValueError as error:
                raise ValueError(f"run member escapes the package root: {relative}") from error
            records.append((relative, path))
    records.sort(key=lambda record: utf8_sort_key(record[0]))
    yield from records


def checksum_manifest_bytes(
    run_dir: str | os.PathLike[str],
    *,
    exclude: Iterable[str],
) -> bytes:
    """Build lower-case SHA-256 lines sorted by UTF-8 path bytes."""

    root = Path(run_dir)
    lines = [f"{sha256_file(path)}  {relative}" for relative, path in _iter_regular_files(root, exclude=exclude)]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        with suppress(OSError):
            os.close(descriptor)
        temporary.unlink(missing_ok=True)
        raise


def write_checksum_manifest(
    run_dir: str | os.PathLike[str],
    filename: str,
    *,
    exclude: Iterable[str],
) -> Path:
    if Path(filename).name != filename:
        raise ValueError("checksum filename must be a basename")
    root = Path(run_dir)
    destination = root / filename
    _atomic_write(destination, checksum_manifest_bytes(root, exclude=exclude))
    return destination


def write_scientific_checksums(run_dir: str | os.PathLike[str]) -> Path:
    """Write checksums for the deterministic scientific set."""

    return write_checksum_manifest(
        run_dir,
        SCIENTIFIC_CHECKSUM_FILE,
        exclude=SCIENTIFIC_EXCLUSIONS,
    )


def write_package_checksums(run_dir: str | os.PathLike[str]) -> Path:
    """Write checksums for every member except the package checksum itself."""

    root = Path(run_dir)
    if not (root / SCIENTIFIC_CHECKSUM_FILE).is_file():
        raise FileNotFoundError("scientific checksums must be written before package checksums")
    return write_checksum_manifest(
        root,
        PACKAGE_CHECKSUM_FILE,
        exclude=PACKAGE_EXCLUSIONS,
    )


def _write_checksum_pair(root: Path) -> None:
    """Seal both ledgers from one local immutable tuple of raw member hashes.

    This tuple grants no verification authority. Fresh checksum replay follows
    in finalize_run_directory, and all later receipt/publication guards remain.
    Payload storage is bounded by one hash block plus member names/digests.
    """

    snapshot = tuple(
        (relative, sha256_file(path))
        for relative, path in _iter_regular_files(root, exclude=(SCIENTIFIC_CHECKSUM_FILE, PACKAGE_CHECKSUM_FILE))
    )
    scientific = (
        "\n".join(f"{digest}  {name}" for name, digest in snapshot if name not in SCIENTIFIC_EXCLUSIONS) + "\n"
    ).encode("utf8")
    _atomic_write(root / SCIENTIFIC_CHECKSUM_FILE, scientific)
    package = (*snapshot, (SCIENTIFIC_CHECKSUM_FILE, hashlib.sha256(scientific).hexdigest()))
    payload = (
        "\n".join(f"{digest}  {name}" for name, digest in sorted(package, key=lambda row: utf8_sort_key(row[0]))) + "\n"
    ).encode("utf8")
    _atomic_write(root / PACKAGE_CHECKSUM_FILE, payload)


def parse_checksum_manifest(path: str | os.PathLike[str]) -> list[tuple[str, str]]:
    """Parse the strict ``sha256<two spaces>relative/path`` profile."""

    file_path = Path(path)
    raw = file_path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ValueError(f"checksum file must not contain a BOM: {file_path}")
    if not raw.endswith(b"\n") or raw.endswith(b"\n\n"):
        raise ValueError(f"checksum file must contain exactly one final LF: {file_path}")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ValueError(f"checksum file is not UTF-8: {file_path}") from error
    entries: list[tuple[str, str]] = []
    for line_number, line in enumerate(lines, start=1):
        match = _CHECKSUM_LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"invalid checksum line {line_number}: {file_path}")
        digest, relative = match.groups()
        normalized = relative_artifact_path(relative)
        if normalized != relative:
            raise ValueError(f"checksum path is not normalized at line {line_number}: {relative}")
        entries.append((relative, digest))
    paths = [relative for relative, _ in entries]
    if paths != sorted(paths, key=utf8_sort_key):
        raise ValueError(f"checksum paths are not UTF-8 bytewise sorted: {file_path}")
    if len(paths) != len(set(paths)):
        raise ValueError(f"checksum paths are duplicated: {file_path}")
    return entries


def verify_checksum_manifest(
    run_dir: str | os.PathLike[str],
    filename: str,
    *,
    exclude: Iterable[str],
    require_complete: bool = True,
) -> tuple[str, ...]:
    """Replay hashes and, by default, require exact package member coverage."""

    root = Path(run_dir)
    entries = parse_checksum_manifest(root / filename)
    listed = {relative for relative, _ in entries}
    for relative, expected in entries:
        path = _contained_path(root, relative)
        if not path.is_file() or _is_reparse_point(path):
            raise FileNotFoundError(f"checksummed package member is missing: {relative}")
        actual = sha256_file(path)
        if actual != expected:
            raise ValueError(f"checksum mismatch for {relative}: expected {expected}, got {actual}")
    if require_complete:
        expected_members = {relative for relative, _ in _iter_regular_files(root, exclude=exclude)}
        if listed != expected_members:
            missing = sorted(expected_members - listed, key=utf8_sort_key)
            unexpected = sorted(listed - expected_members, key=utf8_sort_key)
            raise ValueError(f"checksum member-set mismatch for {filename}; missing={missing}, unexpected={unexpected}")
    return tuple(relative for relative, _ in entries)


def verify_scientific_checksums(run_dir: str | os.PathLike[str]) -> tuple[str, ...]:
    return verify_checksum_manifest(
        run_dir,
        SCIENTIFIC_CHECKSUM_FILE,
        exclude=SCIENTIFIC_EXCLUSIONS,
    )


def verify_package_checksums(run_dir: str | os.PathLike[str]) -> tuple[str, ...]:
    return verify_checksum_manifest(
        run_dir,
        PACKAGE_CHECKSUM_FILE,
        exclude=PACKAGE_EXCLUSIONS,
    )


def verify_run_checksums(run_dir: str | os.PathLike[str]) -> dict[str, tuple[str, ...]]:
    return {
        "package": verify_package_checksums(run_dir),
        "scientific": verify_scientific_checksums(run_dir),
    }


def checksum_set_digest(run_dir: str | os.PathLike[str], filename: str) -> str:
    """Digest the canonical checksum ledger for campaign-level reporting."""

    return sha256_file(Path(run_dir) / filename)


def scientific_set_digest(run_dir: str | os.PathLike[str]) -> str:
    return checksum_set_digest(run_dir, SCIENTIFIC_CHECKSUM_FILE)


def package_set_digest(run_dir: str | os.PathLike[str]) -> str:
    return checksum_set_digest(run_dir, PACKAGE_CHECKSUM_FILE)


def finalize_run_directory(
    staging_dir: str | os.PathLike[str],
    *,
    schema_dir: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Validate governance, write both checksum sets, and replay verification."""

    root = Path(staging_dir)
    validated = validate_governance_directory(root, schema_dir=schema_dir, require_common=True)
    _write_checksum_pair(root)
    members = verify_run_checksums(root)
    return {
        "package_digest": package_set_digest(root),
        "package_members": list(members["package"]),
        "scientific_digest": scientific_set_digest(root),
        "scientific_members": list(members["scientific"]),
        "validated_governance": list(validated),
    }


def verify_run_directory(
    run_dir: str | os.PathLike[str],
    *,
    schema_dir: str | os.PathLike[str] | None = None,
    input_root: str | os.PathLike[str] | None = None,
    supporting_replay: bool = False,
    input_mode: str | None = None,
) -> dict[str, Any]:
    """Verify a run against independent raw Parser evidence and bind stable bytes."""

    from .custody import assert_no_reparse_ancestors

    root = Path(run_dir)
    assert_no_reparse_ancestors(root)
    if input_root is not None:
        assert_no_reparse_ancestors(Path(input_root))
    assert_no_reparse_ancestors(root / "run-manifest.json")
    manifest = json.loads((root / "run-manifest.json").read_text(encoding="utf-8"))
    from .selected import INPUT_MODE

    observed_mode = manifest.get("parser", {}).get("input_mode", "export-v1")
    if input_mode is not None and input_mode != observed_mode:
        raise ValueError("explicit verification input mode contradicts run provenance")
    if observed_mode == INPUT_MODE and supporting_replay:
        raise ValueError("selected mode uses independent verification; optional writer replay is not supported")
    if manifest.get("schema_version") == RUN_CONTRACT:
        _current_schema_override(schema_dir)
        schema_dir = None
    validated = validate_governance_directory(root, schema_dir=schema_dir, require_common=True)
    members = verify_run_checksums(root)
    contract_version = str(manifest["schema_version"])
    initial_scientific = scientific_set_digest(root)
    initial_package = package_set_digest(root)
    from .profile import identity_digests

    initial_identity = identity_digests() if contract_version == RUN_CONTRACT else None
    method_evidence: dict[str, Any] | None = None
    if contract_version in {"m2m-run-manifest-v1", "m2m-run-manifest-v2"}:
        verification_level = "ARCHIVE_SELF_CONSISTENCY_VERIFIED"
    elif contract_version == RUN_CONTRACT and input_root is None:
        verification_level = "FULL_SEMANTIC_VERIFICATION_REQUIRES_INPUT_ROOT"
    elif contract_version == RUN_CONTRACT:
        assert input_root is not None
        from .semantic_verification import verify_current_method_semantics

        method_evidence = verify_current_method_semantics(root, Path(input_root), manifest)
        if supporting_replay:
            _verify_current_semantics_by_replay(root, Path(input_root), manifest)
        verification_level = "FULL_SEMANTIC_VERIFICATION_PASSED"
    else:
        raise ValueError(f"unknown run contract/profile identity: {contract_version!r}")
    final_members = verify_run_checksums(root)
    if (
        final_members != members
        or scientific_set_digest(root) != initial_scientific
        or package_set_digest(root) != initial_package
    ):
        raise ValueError("run package changed during verification")
    if initial_identity is not None and identity_digests() != initial_identity:
        raise ValueError("scientific implementation identity changed during verification")
    return {
        "package_digest": initial_package,
        "package_members": list(members["package"]),
        "scientific_digest": initial_scientific,
        "scientific_members": list(members["scientific"]),
        "validated_governance": list(validated),
        "verification_level": verification_level,
        "verification_mode": verification_level,
        "method_evidence": method_evidence,
        "identity_digests": initial_identity,
    }


def _current_schema_override(schema_dir: str | os.PathLike[str] | None) -> None:
    from .custody import assert_no_reparse_ancestors

    if schema_dir is not None:
        from .profile import scientific_schema_records

        selected = Path(schema_dir)
        assert_no_reparse_ancestors(selected)
        for record in scientific_schema_records():
            schema = selected / Path(str(record["path"])).name
            assert_no_reparse_ancestors(schema)
            content = schema.read_bytes()
            if len(content) != record["bytes"] or hashlib.sha256(content).hexdigest() != record["sha256"]:
                raise ValueError("current schema override differs from the declared scientific schema identity")
        # Use the receipt-bound installed bytes after proving equivalence.  A
        # caller-owned copy must not remain a mutable authority during validation.


def verify_run_with_receipt(
    run_dir: str | os.PathLike[str],
    *,
    input_root: str | os.PathLike[str],
    schema_dir: str | os.PathLike[str] | None = None,
    supporting_replay: bool = False,
) -> tuple[dict[str, Any], VerificationReceipt]:
    from .serialization import canonical_json_bytes

    result = verify_run_directory(
        run_dir, schema_dir=schema_dir, input_root=input_root, supporting_replay=supporting_replay
    )
    if result["verification_level"] != "FULL_SEMANTIC_VERIFICATION_PASSED":
        raise ValueError("only a complete current independent verification can issue a receipt")
    manifest = json.loads((Path(run_dir) / "run-manifest.json").read_text(encoding="utf8"))
    parser_root = Path(input_root).resolve(strict=True)
    evidence = result["method_evidence"]
    token = object()
    receipt = VerificationReceipt(
        run_id=manifest["run_id"],
        method=manifest["method"],
        subject_id=manifest["subject"]["subject_id"],
        terminal=manifest["terminal"],
        scientific_profile_id=manifest["scientific_profile_id"],
        scientific_digest=result["scientific_digest"],
        package_digest=result["package_digest"],
        scientific_members=tuple(result["scientific_members"]),
        package_members=tuple(result["package_members"]),
        identity_digests=tuple(sorted(result["identity_digests"].items())),
        parser_input_root=parser_root,
        parser_files=tuple((parser_root / row["path"], row["sha256"]) for row in evidence["parser_inputs"]),
        method_evidence_json=canonical_json_bytes(evidence),
        _result_json=canonical_json_bytes(result),
        _issuer=token,
    )
    _ISSUED_RECEIPTS[token] = receipt
    revalidate_verification_receipt(receipt, run_root=run_dir, input_root=input_root)
    return result, receipt


def revalidate_verification_receipt(
    receipt: VerificationReceipt, *, run_root: str | os.PathLike[str], input_root: str | os.PathLike[str]
) -> dict[str, Any]:
    from .custody import assert_no_reparse_ancestors
    from .profile import identity_digests

    if not isinstance(receipt, VerificationReceipt) or _ISSUED_RECEIPTS.get(receipt._issuer) is not receipt:
        raise ValueError("verification receipt was not issued by this process")
    assert_no_reparse_ancestors(Path(input_root))
    assert_no_reparse_ancestors(Path(run_root))
    if Path(input_root).resolve(strict=True) != receipt.parser_input_root:
        raise ValueError("verification receipt belongs to a different Parser root")
    if tuple(sorted(identity_digests().items())) != receipt.identity_digests:
        raise ValueError("verification receipt scientific implementation identity changed")
    root = Path(run_root)
    members = verify_run_checksums(root)
    if members["scientific"] != receipt.scientific_members or members["package"] != receipt.package_members:
        raise ValueError("verification receipt package membership changed")
    if scientific_set_digest(root) != receipt.scientific_digest or package_set_digest(root) != receipt.package_digest:
        raise ValueError("verification receipt checksums changed")
    for path, digest in receipt.parser_files:
        from .custody import _assert_no_reparse_chain

        _assert_no_reparse_chain(path)
        # Selected-mode external members were enumerated and authenticated by
        # the independent context before this process-local receipt was issued.
        # Legacy receipts retain the complete-export containment rule.
        if json.loads(receipt.method_evidence_json).get("input_mode") != "r10-selected-packages-v1":
            path.resolve(strict=True).relative_to(receipt.parser_input_root)
        if _is_reparse_point(path) or sha256_file(path) != digest:
            raise ValueError("verification receipt authenticated Parser dependency changed")
    if tuple(sorted(identity_digests().items())) != receipt.identity_digests:
        raise ValueError("verification receipt scientific implementation changed during revalidation")
    if verify_run_checksums(root) != members:
        raise ValueError("verification receipt package changed during revalidation")
    if scientific_set_digest(root) != receipt.scientific_digest or package_set_digest(root) != receipt.package_digest:
        raise ValueError("verification receipt checksums changed during revalidation")
    result: dict[str, Any] = json.loads(receipt._result_json)
    if result["verification_level"] != "FULL_SEMANTIC_VERIFICATION_PASSED":
        raise ValueError("receipt does not attest full verification")
    return result


def _semantic_member_digests(root: Path) -> dict[str, str]:
    excluded = {EXECUTION_RECORD_FILE, PACKAGE_CHECKSUM_FILE}
    return {relative: sha256_file(path) for relative, path in _iter_regular_files(root, exclude=excluded)}


def _verify_current_semantics_by_replay(
    root: Path,
    input_root: Path,
    manifest: dict[str, Any],
) -> None:
    """Reconstruct one current cell from Parser and compare its full scientific set."""

    from ..registry import method_registry
    from ..run import run_adapter

    matches = [
        method
        for method, spec in method_registry().items()
        if spec.adapter_id == manifest["adapter_id"] and spec.treatment_id == manifest["treatment_id"]
    ]
    if len(matches) != 1:
        raise ValueError("current semantic replay could not resolve one registered method identity")
    method = matches[0]
    subject_id = str(manifest["subject"]["subject_id"])
    configuration = manifest["configuration"]
    with tempfile.TemporaryDirectory(prefix=".semantic-replay-", dir=root.parent) as temporary:
        outcome = run_adapter(
            input_root=input_root.resolve(),
            output_root=Path(temporary),
            method=method,
            subject_id=subject_id,
            configuration=configuration,
            command=(),
            verify_semantics=True,
        )
        submitted = _semantic_member_digests(root)
        reconstructed = _semantic_member_digests(outcome.run_root)
        if submitted != reconstructed:
            missing = sorted(reconstructed.keys() - submitted.keys(), key=utf8_sort_key)
            unexpected = sorted(submitted.keys() - reconstructed.keys(), key=utf8_sort_key)
            altered = sorted(
                (submitted.keys() & reconstructed.keys())
                - {name for name in submitted.keys() & reconstructed.keys() if submitted[name] == reconstructed[name]},
                key=utf8_sort_key,
            )
            raise ValueError(
                "current semantic replay differs from the submitted scientific package; "
                f"missing={missing}, unexpected={unexpected}, altered={altered}"
            )


verify_run = verify_run_directory


def _assert_not_within(path: Path, forbidden_roots: Iterable[str | os.PathLike[str]]) -> None:
    resolved = path.resolve()
    for forbidden in forbidden_roots:
        forbidden_root = Path(forbidden).resolve()
        try:
            resolved.relative_to(forbidden_root)
        except ValueError:
            continue
        raise ValueError(f"publication target is inside a forbidden root: {forbidden_root}")


def _assert_no_tree_reparse_points(root: Path) -> None:
    for directory, directory_names, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(directory)
        if _is_reparse_point(current):
            raise RuntimeError(f"reparse point is prohibited in staging cleanup: {current}")
        for name in [*directory_names, *filenames]:
            child = current / name
            if _is_reparse_point(child):
                raise RuntimeError(f"reparse point is prohibited in staging cleanup: {child}")


def publish_staging_directory(
    staging_dir: str | os.PathLike[str],
    final_dir: str | os.PathLike[str],
    *,
    schema_dir: str | os.PathLike[str] | None = None,
    finalize: bool = True,
    forbidden_roots: Iterable[str | os.PathLike[str]] = (),
    input_root: str | os.PathLike[str] | None = None,
    verification_receipt: VerificationReceipt | None = None,
    _publication_scope: _PublicationScope | None = None,
) -> Path:
    """Atomically rename a complete prepared staging directory into place."""

    staging = Path(staging_dir)
    final = Path(final_dir)
    from .custody import assert_no_reparse_ancestors

    assert_no_reparse_ancestors(staging)
    assert_no_reparse_ancestors(final, allow_missing=True)
    if not staging.is_dir() or _is_reparse_point(staging):
        raise ValueError(f"staging path must be a real directory: {staging}")
    final.parent.mkdir(parents=True, exist_ok=True)
    _assert_not_within(final, forbidden_roots)
    if final.exists() or final.is_symlink():
        raise FileExistsError(f"refusing to overwrite an existing run directory: {final}")
    if staging.resolve() == final.resolve():
        raise ValueError("staging and final run directories must differ")
    try:
        final.resolve().relative_to(staging.resolve())
    except ValueError:
        pass
    else:
        raise ValueError("final run directory must not be nested inside staging")
    try:
        staging.resolve().relative_to(final.resolve())
    except ValueError:
        pass
    else:
        raise ValueError("staging directory must not be nested inside the final run directory")
    if staging.stat().st_dev != final.parent.stat().st_dev:
        raise ValueError("staging and final directories must be on the same filesystem for atomic publication")
    if _publication_scope is not None:
        if finalize or input_root is None:
            raise ValueError("local publication scope requires finalized bytes and Parser input")
        _consume_publication_scope(_publication_scope, staging, verification_receipt)
        _current_schema_override(schema_dir)
    elif finalize:
        finalize_run_directory(staging, schema_dir=schema_dir)
    else:
        verify_run_directory(staging, schema_dir=schema_dir)
    manifest = json.loads((staging / "run-manifest.json").read_text(encoding="utf8"))
    if manifest["schema_version"] == RUN_CONTRACT:
        if input_root is None:
            raise ValueError("current run publication requires independent verification against its Parser input root")
        if verification_receipt is None:
            _, verification_receipt = verify_run_with_receipt(staging, input_root=input_root, schema_dir=schema_dir)
        revalidate_verification_receipt(verification_receipt, run_root=staging, input_root=input_root)
    elif _publication_scope is not None:
        raise ValueError("local publication scope requires a current package")
    if _publication_scope is not None and _directory_identity(staging) != _publication_scope.root_identity:
        raise ValueError("publication staging root changed during final verification")
    assert_no_reparse_ancestors(staging)
    assert_no_reparse_ancestors(final, allow_missing=True)
    from .operational import phase

    phase("ATOMIC_PUBLICATION")
    os.replace(staging, final)
    phase("PUBLICATION_COMPLETE", stop_allowed=False)
    return final


publish_run = publish_staging_directory


class AtomicRunDirectory:
    """Context manager for native-first staging followed by atomic publication.

    The context yields an empty staging ``Path``.  Callers write native artifacts
    first, then hash-fill the transformation manifest and write the common
    governance files.  A clean exit validates/finalizes/renames the package; an
    exceptional exit removes only the private staging directory.
    """

    def __init__(
        self,
        output_root: str | os.PathLike[str],
        final_relative: str | os.PathLike[str],
        *,
        schema_dir: str | os.PathLike[str] | None = None,
        forbidden_roots: Iterable[str | os.PathLike[str]] = (),
        semantic_input_root: str | os.PathLike[str] | None = None,
    ) -> None:
        from .custody import assert_no_reparse_ancestors

        assert_no_reparse_ancestors(Path(output_root), allow_missing=True)
        self.output_root = Path(output_root).resolve()
        relative = relative_artifact_path(final_relative)
        self.final_path = self.output_root / Path(*PurePosixPath(relative).parts)
        self.schema_dir = schema_dir
        self.forbidden_roots = tuple(forbidden_roots)
        self.staging_path: Path | None = None
        self.published_path: Path | None = None
        self.semantic_input_root = semantic_input_root
        self.verification_receipt: VerificationReceipt | None = None

    def __enter__(self) -> Path:
        from .custody import assert_no_reparse_ancestors

        assert_no_reparse_ancestors(self.final_path, allow_missing=True)
        _assert_not_within(self.final_path, self.forbidden_roots)
        self.output_root.mkdir(parents=True, exist_ok=True)
        if self.final_path.exists() or self.final_path.is_symlink():
            raise FileExistsError(f"refusing to overwrite an existing run directory: {self.final_path}")
        self.final_path.parent.mkdir(parents=True, exist_ok=True)
        assert_no_reparse_ancestors(self.final_path, allow_missing=True)
        name = tempfile.mkdtemp(prefix=f".{self.final_path.name}.staging-", dir=self.final_path.parent)
        self.staging_path = Path(name)
        return self.staging_path

    def _discard(self) -> None:
        from .custody import assert_no_reparse_ancestors

        staging = self.staging_path
        if staging is None:
            return
        assert_no_reparse_ancestors(staging, allow_missing=True)
        assert_no_reparse_ancestors(self.final_path.parent, allow_missing=True)
        if not staging.exists():
            return
        try:
            staging.resolve().relative_to(self.final_path.parent.resolve())
        except ValueError as error:
            raise RuntimeError(f"refusing to remove staging path outside intended parent: {staging}") from error
        if not staging.name.startswith(f".{self.final_path.name}.staging-"):
            raise RuntimeError(f"refusing to remove staging path with unexpected name: {staging}")
        if _is_reparse_point(staging):
            raise RuntimeError(f"refusing recursive cleanup of a reparse-point staging path: {staging}")
        _assert_no_tree_reparse_points(staging)
        shutil.rmtree(staging)

    def _discard_preserving_error(self, error: BaseException) -> None:
        from .operational import OperationalStop

        if os.environ.get("M2M_R10_STOP_FILE") and isinstance(error, (OperationalStop, MemoryError)):
            # Preserve incomplete owned output as an explicitly unpublished
            # resource-limit quarantine. Never manufacture a failure package.
            staging = self.staging_path
            if staging is not None and staging.exists():
                from .custody import assert_no_reparse_ancestors

                assert_no_reparse_ancestors(staging)
                staging.resolve().relative_to(self.final_path.parent.resolve())
                if not staging.name.startswith(f".{self.final_path.name}.staging-"):
                    raise RuntimeError("unexpected owned staging name during quarantine") from error
                quarantine = staging.with_name(staging.name + ".quarantine")
                os.rename(staging, quarantine)
                error.add_note(f"Unpublished resource-limit staging quarantined at {quarantine}")
            return
        try:
            self._discard()
        except Exception as cleanup_error:
            error.add_note(f"Private run staging retained because cleanup custody failed: {cleanup_error}")

    def __exit__(self, exception_type: object, exception: object, traceback: object) -> Literal[False]:
        if self.staging_path is None:
            return False
        if exception_type is not None:
            if isinstance(exception, BaseException):
                self._discard_preserving_error(exception)
            else:
                self._discard()
            return False
        try:
            scope = None
            if self.semantic_input_root is not None:
                root = self.staging_path.resolve(strict=True)
                root_identity = _directory_identity(root)
                finalize_run_directory(self.staging_path, schema_dir=self.schema_dir)
                _, self.verification_receipt = verify_run_with_receipt(
                    self.staging_path, input_root=self.semantic_input_root, schema_dir=self.schema_dir
                )
                if _directory_identity(root) != root_identity:
                    raise ValueError("publication staging root changed during verification")
                scope = _PublicationScope(self.verification_receipt, root, root_identity, os.getpid(), object())
                _ISSUED_PUBLICATIONS[scope._issuer] = scope
            self.published_path = publish_staging_directory(
                self.staging_path,
                self.final_path,
                schema_dir=self.schema_dir,
                finalize=self.semantic_input_root is None,
                forbidden_roots=self.forbidden_roots,
                input_root=self.semantic_input_root,
                verification_receipt=self.verification_receipt,
                _publication_scope=scope,
            )
        except BaseException as error:
            self._discard_preserving_error(error)
            raise
        return False


atomic_run_directory = AtomicRunDirectory


__all__ = [
    "AtomicRunDirectory",
    "VerificationReceipt",
    "deterministic_run_id",
    "file_fingerprint",
    "finalize_run_directory",
    "package_set_digest",
    "publish_run",
    "publish_staging_directory",
    "revalidate_verification_receipt",
    "scientific_set_digest",
    "sha256_file",
    "verify_package_checksums",
    "verify_run",
    "verify_run_checksums",
    "verify_run_directory",
    "verify_run_with_receipt",
    "verify_scientific_checksums",
    "write_package_checksums",
    "write_scientific_checksums",
]
