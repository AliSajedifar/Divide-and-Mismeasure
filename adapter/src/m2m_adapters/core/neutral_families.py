from __future__ import annotations

import hashlib
import json
import pickle
import sys
import tempfile
from array import array
from collections.abc import Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, BinaryIO, cast, overload

import ijson  # type: ignore[import-untyped]

from .contracts import ParserPackageError, SubjectContract
from .profile import _data_path
from .streaming import iter_selected_families


def _raw_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def _temporary_stream() -> Iterator[BinaryIO]:
    with tempfile.TemporaryFile(mode="w+b") as stream:
        # Windows typeshed exposes a wrapper; both platforms provide binary IO.
        yield cast(BinaryIO, stream)


def _binding(contract: SubjectContract, families: frozenset[str], role: str, configuration: Mapping[str, Any]) -> str:
    """Actual bytes and complete operation dependencies; never a path/mtime key."""
    paths = {
        path.resolve()
        for path in (
            contract.canonical_path,
            contract.extension_path,
            contract.package_manifest_path,
            contract.package_integrity_path,
            contract.base_schema_path,
            contract.extension_schema_path,
            _data_path("configs", "scientific-profile-v3.json"),
            _data_path("schemas", "scientific-profile-v3.schema.json"),
            Path(__file__),
            Path(__file__).with_name("streaming.py"),
            Path(__file__).with_name("contracts.py"),
            Path(__file__).with_name("indexes.py"),
        )
    }
    value = {
        "root": str(contract.root.resolve()),
        "subject": contract.subject_id,
        "catalog": contract.catalog,
        "entry": contract.catalog_entry,
        "manifest": contract.manifest,
        "export_integrity": contract.export_integrity,
        "raw_members": {str(path): _raw_hash(path) for path in sorted(paths)},
        "membership": sorted(str(path.relative_to(contract.root)) for path in contract.root.rglob("*")),
        "families": sorted(families),
        "selection": "strict-top-level-original-order-v1",
        "role": role,
        "configuration": configuration,
        "decoder": [sys.version, ijson.__version__, ijson.backend, "pickle-5", "ijson-default-numeric"],
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()


class _NeutralFamilyCatalog:
    """Private, single-operation spool of lossless records, without semantic authority.

    Each family has one anonymous temporary stream. No record-offset index or
    complete decoded document is retained. Pickle is only an internal encoding
    of values just produced by the strict JSON reader, in owned open handles;
    no path, serialized catalog, external pickle or verdict can be supplied.
    Replay produces fresh records, including exact Decimal values and ordinals.
    """

    def __init__(
        self,
        contract: SubjectContract,
        families: frozenset[str],
        role: str,
        configuration: Mapping[str, Any],
        *,
        document: str = "canonical",
        indexed: bool = False,
    ) -> None:
        self.families = families
        self._contract = contract
        self._role = role
        self._configuration = configuration
        self._stack = ExitStack()
        self._streams: dict[str, BinaryIO] = {}
        self._counts: dict[str, int] = {}
        self._closed = False
        if document not in {"canonical", "extension"}:
            raise ValueError("unknown neutral document")
        self._offsets: dict[str, array[int]] = {}
        self.binding = _binding(contract, families, role, configuration)
        try:
            for family in sorted(families):
                self._streams[family] = self._stack.enter_context(_temporary_stream())
                self._counts[family] = 0
                if indexed:
                    self._offsets[family] = array("Q")
            source = contract.canonical_path if document == "canonical" else contract.extension_path
            for family, value in iter_selected_families(source, families):
                if not isinstance(value, Mapping):
                    raise ParserPackageError(f"canonical family {family} contains a non-object value")
                if indexed:
                    self._offsets[family].append(self._streams[family].tell())
                pickle.dump(dict(value), self._streams[family], protocol=5)
                self._counts[family] += 1
            self.check_current()
        except BaseException:
            self.close()
            raise

    def check_current(self) -> None:
        if self._closed:
            raise ParserPackageError("neutral family operation is closed")
        if self.binding != _binding(self._contract, self.families, self._role, self._configuration):
            raise ParserPackageError("neutral family operation dependencies changed")

    def records(self, family: str) -> Iterator[dict[str, Any]]:
        if self._closed:
            raise ParserPackageError("neutral family operation is closed")
        stream = self._streams[family]
        # A local cursor also permits interleaved readers of the same family.
        position = 0
        for _ in range(self._counts[family]):
            if self._closed:
                raise ParserPackageError("neutral family operation is closed")
            stream.seek(position)
            value = pickle.load(stream)
            position = stream.tell()
            yield value

    def close(self) -> None:
        self._closed = True
        self._stack.close()
        self._streams.clear()
        self._offsets.clear()

    def sequence(self, family: str) -> Sequence[dict[str, Any]]:
        if family not in self._offsets:
            raise ValueError("indexed local stream required")
        return _RecordSequence(self, family)


class _RecordSequence(Sequence[dict[str, Any]]):
    """Read-only positions into the existing private spool, eight bytes per row.

    Records are freshly decoded on access; no source text or complete wrapper
    family is retained. This is operation-local storage, never an input format.
    """

    def __init__(self, catalog: _NeutralFamilyCatalog, family: str) -> None:
        self.catalog = catalog
        self.family = family

    def __len__(self) -> int:
        return self.catalog._counts[self.family]

    def __iter__(self) -> Iterator[dict[str, Any]]:
        yield from self.catalog.records(self.family)

    @overload
    def __getitem__(self, index: int) -> dict[str, Any]: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[dict[str, Any]]: ...

    def __getitem__(self, index: int | slice) -> dict[str, Any] | Sequence[dict[str, Any]]:
        if self.catalog._closed:
            raise ParserPackageError("neutral family operation is closed")
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        stream = self.catalog._streams[self.family]
        stream.seek(self.catalog._offsets[self.family][index])
        value: dict[str, Any] = pickle.load(stream)
        return value
