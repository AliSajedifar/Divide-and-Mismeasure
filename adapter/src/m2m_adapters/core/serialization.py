"""Deterministic serializers for scientific Adapter artifacts.

The functions in this module deliberately expose a small, explicit surface.  In
particular, matrix formats do not accept a pandas ``DataFrame`` because pandas
metadata and implicit index handling are easy sources of both identity loss and
byte drift.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import os
import shutil
import tempfile
import zipfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
PathLike = str | os.PathLike[str]

PARQUET_INDEX_COLUMN = "__entity__"
PARQUET_ROW_GROUP_SIZE = 65_536
PARQUET_SERIALIZATION_PROFILE = "m2m-parquet-matrix-v1"
NPY_SERIALIZATION_PROFILE = "m2m-npy-float64-v1"
ADJACENCY_NPZ_MEMBER = "adjacency.npy"
ADJACENCY_NPZ_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
STREAM_CHUNK_BYTES = 1024 * 1024
NPZ_SPOOL_MEMORY_BYTES = 8 * STREAM_CHUNK_BYTES


def utf8_sort_key(value: str) -> bytes:
    """Return the bytewise ordering key required by the scientific contract."""

    return value.encode("utf-8")


@contextmanager
def _atomic_output_path(path: PathLike) -> Iterator[Path]:
    """Yield a same-directory temporary path and replace ``path`` on success."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        yield temporary
        os.replace(temporary, destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _atomic_write_bytes(path: PathLike, payload: bytes) -> None:
    with _atomic_output_path(path) as temporary, temporary.open("wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize JSON as sorted, compact UTF-8 with exactly one final LF.

    ``allow_nan=False`` makes a false numeric value impossible for NaN or
    infinity.  Array order is preserved because many arrays (matrix axes, source
    order, occurrence order) are scientifically meaningful.
    """

    text = json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return text.encode("utf-8") + b"\n"


def write_json(path: PathLike, value: Any) -> None:
    """Atomically write canonical JSON."""

    _atomic_write_bytes(path, canonical_json_bytes(value))


def ordered_json_bytes(value: Any) -> bytes:
    """Serialize deterministic JSON while preserving scientifically significant object order."""

    text = json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=False,
    )
    return text.encode("utf-8") + b"\n"


def write_ordered_json(path: PathLike, value: Any) -> None:
    """Write an order-sensitive native JSON artifact atomically."""

    _atomic_write_bytes(path, ordered_json_bytes(value))


def canonical_jsonl_bytes(records: Iterable[Any]) -> bytes:
    """Return canonical JSON Lines bytes.

    A zero-record stream is represented by a single LF so every textual
    artifact still satisfies the final-LF contract.  Readers in this package
    treat blank lines as record separators, not records.
    """

    lines = [canonical_json_bytes(record).removesuffix(b"\n") for record in records]
    return b"\n".join(lines) + b"\n"


def write_jsonl(path: PathLike, records: Iterable[Any]) -> None:
    """Atomically write canonical JSON Lines without holding all records."""

    with _atomic_output_path(path) as temporary:
        count = 0
        with temporary.open("wb") as stream:
            for record in records:
                stream.write(canonical_json_bytes(record))
                count += 1
            if count == 0:
                stream.write(b"\n")
            stream.flush()
            os.fsync(stream.fileno())


def read_jsonl(path: PathLike) -> Iterator[Any]:
    """Yield JSON values from UTF-8 JSONL, rejecting a BOM."""

    with Path(path).open("rb") as stream:
        for line_number, raw_line in enumerate(stream, start=1):
            if line_number == 1 and raw_line.startswith(b"\xef\xbb\xbf"):
                raise ValueError(f"JSONL must not contain a UTF-8 BOM: {path}")
            if not raw_line.strip():
                continue
            try:
                yield json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ValueError(f"invalid JSONL record at line {line_number}: {path}") from error


def _validate_csv_value(value: Any) -> None:
    if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
        raise ValueError("CSV scientific values must not contain NaN or infinity")


def write_csv(
    path: PathLike,
    rows: Iterable[Mapping[str, Any]],
    fieldnames: Sequence[str] | None = None,
) -> None:
    """Write deterministic RFC-4180-style CSV using LF record terminators.

    Callers should pass ``fieldnames`` when the native column order is part of
    the contract.  If omitted, the first record's keys are bytewise sorted.
    """

    row_iterator = iter(rows)
    try:
        first = next(row_iterator)
    except StopIteration:
        first = None

    if fieldnames is None:
        if first is None:
            raise ValueError("fieldnames are required when writing an empty CSV")
        names = sorted(first, key=utf8_sort_key)
    else:
        names = list(fieldnames)
    if not names or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("CSV fieldnames must be non-empty strings")
    if len(names) != len(set(names)):
        raise ValueError("CSV fieldnames must be unique")

    with _atomic_output_path(path) as temporary, temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=names,
            extrasaction="raise",
            lineterminator="\n",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()
        source: Iterable[Mapping[str, Any]] = () if first is None else _prepend(first, row_iterator)
        for row in source:
            missing = set(names).difference(row)
            if missing:
                missing_text = ", ".join(sorted(missing, key=utf8_sort_key))
                raise ValueError(f"CSV row is missing fields: {missing_text}")
            for value in row.values():
                _validate_csv_value(value)
            writer.writerow(row)
        stream.flush()
        os.fsync(stream.fileno())


def _prepend(first: Mapping[str, Any], rest: Iterator[Mapping[str, Any]]) -> Iterator[Mapping[str, Any]]:
    yield first
    yield from rest


def _float64_matrix(values: npt.ArrayLike, *, label: str = "matrix") -> npt.NDArray[np.float64]:
    array = np.asarray(values, dtype=np.dtype("<f8"))
    if array.ndim != 2:
        raise ValueError(f"{label} must be two-dimensional, got shape {array.shape}")
    array = np.ascontiguousarray(array, dtype=np.dtype("<f8"))
    if not np.isfinite(array).all():
        raise ValueError(f"{label} must not contain NaN or infinity")
    return array


def npy_bytes(values: npt.ArrayLike) -> bytes:
    """Return deterministic NPY v1.0 bytes for little-endian C-order float64."""

    array = _float64_matrix(values)
    buffer = io.BytesIO()
    np.lib.format.write_array(  # type: ignore[no-untyped-call]
        buffer,
        array,
        version=(1, 0),
        allow_pickle=False,
    )
    return buffer.getvalue()


def write_npy(path: PathLike, values: npt.ArrayLike) -> None:
    """Write deterministic little-endian, C-contiguous float64 NPY."""

    _atomic_write_bytes(path, npy_bytes(values))


def ndarray_logical_digest(values: npt.ArrayLike, *, profile: str = NPY_SERIALIZATION_PROFILE) -> str:
    """Hash matrix shape, dtype profile, and canonical C-order value bytes."""

    array = _float64_matrix(values)
    payload = {
        "profile": profile,
        "shape": [int(dimension) for dimension in array.shape],
        "values_sha256": ndarray_values_sha256(array),
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def update_digest_with_ndarray(
    digest: Any,
    values: npt.ArrayLike,
    *,
    chunk_bytes: int = STREAM_CHUNK_BYTES,
) -> None:
    """Feed canonical C-order array bytes to a digest without a full-size copy."""

    if chunk_bytes <= 0:
        raise ValueError("chunk_bytes must be positive")
    array = np.ascontiguousarray(values)
    if array.size == 0:
        return  # Empty N-by-0 populations contribute exactly zero value bytes.
    view = memoryview(array.data).cast("B")
    for offset in range(0, len(view), chunk_bytes):
        digest.update(view[offset : offset + chunk_bytes])


def ndarray_values_sha256(values: npt.ArrayLike) -> str:
    """Hash canonical C-order array bytes in bounded chunks."""

    digest = hashlib.sha256()
    update_digest_with_ndarray(digest, values)
    return digest.hexdigest()


def _validated_adjacency(values: npt.ArrayLike) -> npt.NDArray[np.float64]:
    adjacency = _float64_matrix(values, label="adjacency")
    if adjacency.shape[0] != adjacency.shape[1]:
        raise ValueError(f"adjacency must be square, got shape {adjacency.shape}")
    if not np.array_equal(adjacency, adjacency.T):
        raise ValueError("adjacency must be symmetric")
    if not np.logical_or(adjacency == 0.0, adjacency == 1.0).all():
        raise ValueError("adjacency must be binary (0.0 or 1.0)")
    return adjacency


def adjacency_npz_bytes(values: npt.ArrayLike) -> bytes:
    """Return an adjacency-only NPZ with fixed ZIP metadata and entry order."""

    adjacency = _validated_adjacency(values)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        member = zipfile.ZipInfo(ADJACENCY_NPZ_MEMBER, date_time=ADJACENCY_NPZ_TIMESTAMP)
        member.compress_type = zipfile.ZIP_STORED
        member.create_system = 3
        member.external_attr = 0o100644 << 16
        member.internal_attr = 0
        archive.writestr(member, npy_bytes(adjacency))
    return buffer.getvalue()


def write_adjacency_npz(path: PathLike, values: npt.ArrayLike) -> None:
    """Stream the deterministic MAGNET adjacency-only NPZ atomically.

    Unlike :func:`adjacency_npz_bytes`, this production write path does not
    materialize either the NPY member or the complete NPZ as another in-memory
    copy of the dense adjacency matrix.
    """

    adjacency = _validated_adjacency(values)
    with _atomic_output_path(path) as temporary, temporary.open("wb") as stream:
        with zipfile.ZipFile(stream, mode="w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            member = zipfile.ZipInfo(ADJACENCY_NPZ_MEMBER, date_time=ADJACENCY_NPZ_TIMESTAMP)
            member.compress_type = zipfile.ZIP_STORED
            member.create_system = 3
            member.external_attr = 0o100644 << 16
            member.internal_attr = 0
            with archive.open(member, mode="w") as member_stream:
                np.lib.format.write_array(  # type: ignore[no-untyped-call]
                    member_stream,
                    adjacency,
                    version=(1, 0),
                    allow_pickle=False,
                )
        stream.flush()
        os.fsync(stream.fileno())


def read_adjacency_npz(path: PathLike) -> npt.NDArray[np.float64]:
    """Read and validate the exact adjacency-only NPZ contract."""

    with zipfile.ZipFile(path, mode="r") as archive:
        if archive.namelist() != [ADJACENCY_NPZ_MEMBER]:
            raise ValueError(f"NPZ must contain exactly {ADJACENCY_NPZ_MEMBER}")
        info = archive.getinfo(ADJACENCY_NPZ_MEMBER)
        if info.date_time != ADJACENCY_NPZ_TIMESTAMP or info.compress_type != zipfile.ZIP_STORED:
            raise ValueError("NPZ member metadata does not match the deterministic profile")
        with (
            archive.open(info, mode="r") as stream,
            tempfile.SpooledTemporaryFile(max_size=NPZ_SPOOL_MEMORY_BYTES, mode="w+b") as spool,
        ):
            shutil.copyfileobj(stream, spool, length=STREAM_CHUNK_BYTES)
            spool.seek(0)
            array = np.load(spool, allow_pickle=False)
    return _validated_adjacency(array)


def adjacency_logical_digest(value: PathLike | npt.ArrayLike) -> str:
    """Return the logical digest of an adjacency array or adjacency-only NPZ."""

    adjacency = read_adjacency_npz(value) if isinstance(value, (str, os.PathLike)) else _validated_adjacency(value)
    return ndarray_logical_digest(adjacency, profile="m2m-adjacency-v1")


def _matrix_identity(
    values: npt.ArrayLike,
    row_labels: Sequence[str],
    column_labels: Sequence[str],
    index_name: str,
) -> tuple[npt.NDArray[np.float64], list[str], list[str]]:
    matrix = _float64_matrix(values)
    rows = list(row_labels)
    columns = list(column_labels)
    if not index_name:
        raise ValueError("Parquet index column name must not be empty")
    if any(not isinstance(label, str) or not label for label in rows):
        raise ValueError("Parquet row labels must be non-empty strings")
    if any(not isinstance(label, str) or not label for label in columns):
        raise ValueError("Parquet column labels must be non-empty strings")
    if len(rows) != matrix.shape[0] or len(columns) != matrix.shape[1]:
        raise ValueError(
            f"Parquet labels do not match matrix shape: rows={len(rows)}, columns={len(columns)}, shape={matrix.shape}"
        )
    if len(rows) != len(set(rows)):
        raise ValueError("Parquet row labels must be unique")
    if len(columns) != len(set(columns)):
        raise ValueError("Parquet column labels must be unique")
    if index_name in columns:
        raise ValueError(f"Parquet data columns must not reuse index name {index_name!r}")
    return matrix, rows, columns


def matrix_logical_digest(
    values: npt.ArrayLike,
    row_labels: Sequence[str],
    column_labels: Sequence[str],
    *,
    index_name: str = PARQUET_INDEX_COLUMN,
) -> str:
    """Hash matrix values and both labelled axes independently of Parquet bytes."""

    matrix, rows, columns = _matrix_identity(values, row_labels, column_labels, index_name)
    payload = {
        "column_labels": columns,
        "index_name": index_name,
        "profile": PARQUET_SERIALIZATION_PROFILE,
        "row_labels": rows,
        "shape": [int(dimension) for dimension in matrix.shape],
        "values_sha256": ndarray_values_sha256(matrix),
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _pandas_matrix_metadata(index_name: str, columns: Sequence[str]) -> str:
    """Return fixed pandas metadata that restores the explicit entity index.

    Pinned RLDec and MSExtractor loaders use ``pandas.read_parquet`` and then
    consume ``DataFrame.index`` and the numeric-only ``DataFrame.values``.
    The physical index column therefore needs explicit pandas metadata; its
    bytes are assembled here without importing pandas or host-dependent state.
    """

    column_records = [
        {
            "field_name": index_name,
            "metadata": None,
            "name": index_name,
            "numpy_type": "object",
            "pandas_type": "unicode",
        },
        *[
            {
                "field_name": column,
                "metadata": None,
                "name": column,
                "numpy_type": "float64",
                "pandas_type": "float64",
            }
            for column in columns
        ],
    ]
    document = {
        "attributes": {},
        "column_indexes": [
            {
                "field_name": None,
                "metadata": {"encoding": "UTF-8"},
                "name": None,
                "numpy_type": "object",
                "pandas_type": "unicode",
            }
        ],
        "columns": column_records,
        "creator": {"library": "m2m-adapters", "version": "1.0.0"},
        "index_columns": [index_name],
        "pandas_version": "2.2.0",
    }
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _encoded_metadata(
    metadata: Mapping[str, str] | None,
    *,
    index_name: str,
    columns: Sequence[str],
) -> dict[bytes, bytes]:
    values = {
        "m2m.serialization_profile": PARQUET_SERIALIZATION_PROFILE,
        "pandas": _pandas_matrix_metadata(index_name, columns),
    }
    if metadata is not None:
        for key, value in metadata.items():
            if not isinstance(key, str) or not key or not isinstance(value, str):
                raise ValueError("Parquet metadata keys and values must be non-empty strings")
            if key in {"pandas", "ARROW:schema"}:
                raise ValueError(f"reserved Parquet metadata key is not permitted: {key}")
            values[key] = value
    return {key.encode("utf-8"): values[key].encode("utf-8") for key in sorted(values, key=utf8_sort_key)}


def parquet_matrix_table(
    values: npt.ArrayLike,
    row_labels: Sequence[str],
    column_labels: Sequence[str],
    *,
    index_name: str = PARQUET_INDEX_COLUMN,
    metadata: Mapping[str, str] | None = None,
) -> pa.Table:
    """Build a stable Arrow table with an explicit leading identity column."""

    matrix, rows, columns = _matrix_identity(values, row_labels, column_labels, index_name)
    arrays: list[pa.Array] = [pa.array(rows, type=pa.string(), from_pandas=False)]
    arrays.extend(pa.array(matrix[:, index], type=pa.float64(), from_pandas=False) for index in range(matrix.shape[1]))
    table = pa.Table.from_arrays(arrays, names=[index_name, *columns])
    return table.replace_schema_metadata(_encoded_metadata(metadata, index_name=index_name, columns=columns))


def write_parquet(
    path: PathLike,
    values: npt.ArrayLike,
    row_labels: Sequence[str],
    column_labels: Sequence[str],
    *,
    index_name: str = PARQUET_INDEX_COLUMN,
    metadata: Mapping[str, str] | None = None,
) -> str:
    """Write deterministic PyArrow Parquet and return its logical digest."""

    table = parquet_matrix_table(
        values,
        row_labels,
        column_labels,
        index_name=index_name,
        metadata=metadata,
    )
    with _atomic_output_path(path) as temporary:
        pq.write_table(
            table,
            temporary,
            row_group_size=PARQUET_ROW_GROUP_SIZE,
            version="2.6",
            data_page_version="1.0",
            use_dictionary=False,
            compression="zstd",
            compression_level=3,
            write_statistics=True,
            write_page_index=False,
            write_page_checksum=False,
            store_schema=True,
        )
    return matrix_logical_digest(values, row_labels, column_labels, index_name=index_name)


write_parquet_matrix = write_parquet


def validate_parquet_index_contract(schema: pa.Schema, *, index_name: str = PARQUET_INDEX_COLUMN) -> None:
    """Check the consumer-visible index using only an Arrow schema/footer.

    Creator and pandas version labels are not scientific identity. The mapping
    from physical fields to the consumer index and numeric columns is.
    """
    names = schema.names
    if not names or names[0] != index_name or len(names) != len(set(names)):
        raise ValueError("Parquet consumer index contract: physical columns")
    if not pa.types.is_string(schema.field(0).type):
        raise ValueError("Parquet consumer index contract: string identity required")
    if any(not pa.types.is_float64(field.type) for field in list(schema)[1:]):
        raise ValueError("Parquet consumer index contract: numeric fields must be float64")
    try:
        meta = json.loads((schema.metadata or {})[b"pandas"])
        records = meta["columns"]
        valid = (
            meta["index_columns"] == [index_name]
            and len(records) == len(names)
            and [record["field_name"] for record in records] == names
            and [record["name"] for record in records] == names
            and records[0]["pandas_type"] == "unicode"
            and records[0]["numpy_type"] == "object"
            and all(r["pandas_type"] == r["numpy_type"] == "float64" for r in records[1:])
            and len(meta["column_indexes"]) == 1
            and meta["column_indexes"][0]["pandas_type"] == "unicode"
            and meta["column_indexes"][0]["numpy_type"] == "object"
        )
    except (KeyError, TypeError, ValueError, IndexError) as error:
        raise ValueError("Parquet consumer index contract: missing or invalid pandas metadata") from error
    if not valid:
        raise ValueError("Parquet consumer index contract: contradictory pandas index/column mapping")


def read_parquet_matrix(
    path: PathLike,
    *,
    index_name: str = PARQUET_INDEX_COLUMN,
) -> tuple[npt.NDArray[np.float64], list[str], list[str]]:
    """Read the deterministic matrix contract and return values and both axes."""

    table = pq.read_table(path)
    validate_parquet_index_contract(table.schema, index_name=index_name)
    names = table.column_names
    if not names or names[0] != index_name:
        raise ValueError(f"Parquet first column must be {index_name!r}, got {names[:1]}")
    if len(names) != len(set(names)):
        raise ValueError("Parquet columns must be unique")
    index_column = table.column(0)
    if index_column.null_count:
        raise ValueError("Parquet identity column must not contain null values")
    rows = index_column.to_pylist()
    if any(not isinstance(row, str) or not row for row in rows):
        raise ValueError("Parquet identity column must contain non-empty strings")
    if len(rows) != len(set(rows)):
        raise ValueError("Parquet identity labels must be unique")
    columns = names[1:]
    vectors: list[npt.NDArray[np.float64]] = []
    for position, name in enumerate(columns, start=1):
        column = table.column(position)
        if column.null_count:
            raise ValueError(f"Parquet matrix column contains null values: {name}")
        if not pa.types.is_float64(column.type):
            raise ValueError(f"Parquet matrix column must be float64: {name} ({column.type})")
        vectors.append(np.asarray(column.to_numpy(zero_copy_only=False), dtype=np.dtype("<f8")))
    if vectors:
        matrix = np.ascontiguousarray(np.column_stack(vectors), dtype=np.dtype("<f8"))
    else:
        matrix = np.empty((len(rows), 0), dtype=np.dtype("<f8"), order="C")
    if not np.isfinite(matrix).all():
        raise ValueError("Parquet matrix must contain only finite values")
    return matrix, list(rows), list(columns)


def parquet_logical_digest(path: PathLike, *, index_name: str = PARQUET_INDEX_COLUMN) -> str:
    """Compute the matrix logical digest from a written Parquet artifact."""

    matrix, rows, columns = read_parquet_matrix(path, index_name=index_name)
    return matrix_logical_digest(matrix, rows, columns, index_name=index_name)
