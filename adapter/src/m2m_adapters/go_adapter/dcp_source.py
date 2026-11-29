"""Bounded custody for source interpretation, without any scientific projections."""

from __future__ import annotations

import base64
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import ijson

from .intake import UniqueMap, binding, read


def compact_catalog(directory: Path) -> None:
    """Lossless projection of the fields used here, streamed from authenticated records."""
    source = directory / "catalog.json"
    result = {}
    for key in ("format", "subject", "native_directory", "native_members", "context", "files"):
        with source.open("rb") as stream:
            result[key] = next(ijson.items(stream, key))
    retained = {
        "kind",
        "name",
        "type_text",
        "span",
        "name_span",
        "file",
        "owner",
        "origin",
        "source_text",
        "target",
        "import_path",
    }
    for key in ("declarations", "tags", "imports"):
        rows = []
        with source.open("rb") as stream:
            for row in ijson.items(stream, key + ".item"):
                rows.append(
                    {
                        "id": row["id"],
                        "family": row["family"],
                        "pointer": row["pointer"],
                        "data": {k: v for k, v in row["data"].items() if k in retained},
                    }
                )
        result[key] = rows
    result["projection"] = {
        "parent": binding(source),
        "retained_record_data_fields": sorted(retained),
        "semantics": "Neutral record field projection only; original ordinals/IDs/spans preserved. No scientific acceptance.",
    }
    target = directory / "catalog-compact.json"
    target.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    save(
        directory / "CATALOG_PROJECTION.json",
        {
            "parent": binding(source),
            "projection": binding(target),
            "record_counts": {k: len(result[k]) for k in ("files", "declarations", "tags", "imports")},
        },
    )


def read_catalog(directory: Path) -> dict[str, Any]:
    receipt = read(directory / "CATALOG_PROJECTION.json")
    if binding(directory / "catalog-compact.json") != receipt["projection"]:
        raise ValueError("Neutral catalog projection changed")
    result = read(directory / "catalog-compact.json")
    if result["projection"]["parent"] != receipt["parent"]:
        raise ValueError("Neutral projection parent binding changed")
    return result


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def snapshot(entry: dict[str, Any], destination: Path) -> dict[str, Any]:
    """Authenticate exact input bytes and every exported source; no extraction rerun."""
    directory = Path(entry["native_directory_absolute"])
    actual = {n: binding(directory / n) for n in ("input.json", "native.json", "validation.json", "complete.json")}
    if actual != entry["files"]:
        raise ValueError("Native locator byte bindings disagree")
    context = read(directory / "input.json")
    complete = read(directory / "complete.json")
    validation = read(directory / "validation.json")
    for n in ("input", "native", "validation"):
        assert complete[n + "_sha256"] == actual[n + ".json"]["sha256"]
    assert validation["status"] == "VALID" and validation["native_sha256"] == actual["native.json"]["sha256"]
    destination.mkdir(parents=True, exist_ok=False)
    files, declarations, tags, imports = [], [], [], []
    counts: Counter[str] = Counter()
    input_files = {f["path"]: f for f in context["files"]}
    with (directory / "native.json").open("rb") as stream:
        for ordinal, row in enumerate(ijson.items(stream, "records.item", map_type=UniqueMap)):
            counts[row["family"]] += 1
            data = row["data"]
            if row["family"] not in {"file", "declaration"} and not (
                row["family"] == "occurrence" and data["kind"] in {"TAG", "IMPORT"}
            ):
                continue
            assert (
                row["id"]
                == row["key"]["kind"]
                + ":"
                + hashlib.sha256(("identity-scheme=go-id-v1\n" + row["semantic_key"]).encode()).hexdigest()
            )
            row["pointer"] = f"/records/{ordinal}"
            if row["family"] == "file":
                inv = input_files[data["path"]]
                assert (inv["sha256"], inv["byte_length"]) == (data["sha256"], data["byte_length"])
                if "content_base64" in data:
                    source = base64.b64decode(data.pop("content_base64"), validate=True)
                    assert len(source) == data["byte_length"] and hashlib.sha256(source).hexdigest() == data["sha256"]
                    source.decode("utf-8")
                    rel = "sources/" + str(ordinal) + ".go"
                    (destination / "sources").mkdir(exist_ok=True)
                    (destination / rel).write_bytes(source)
                    row["source_snapshot"] = rel
                files.append(row)
            elif row["family"] == "declaration":
                declarations.append(row)
            elif data["kind"] == "TAG":
                tags.append(row)
            else:
                imports.append(row)
    assert dict(counts) == {k: v for k, v in complete["record_counts"].items() if v}
    assert set(input_files) == {f["data"]["path"] for f in files}
    fdict = {r["id"]: r for r in files}
    for row in declarations + tags + imports:
        d = row["data"]
        f = fdict[d["file"]["id"]]
        assert (
            d["span"]["file"] == d["file"] and 0 <= d["span"]["start"] <= d["span"]["end"] <= f["data"]["byte_length"]
        )
    payload = {
        "format": "GO_DCP_SOURCE_SNAPSHOT_V1",
        "subject": entry["subject"],
        "native_directory": str(directory),
        "native_members": actual,
        "context": context,
        "files": files,
        "declarations": declarations,
        "tags": tags,
        "imports": imports,
    }
    save(destination / "catalog.json", payload)
    save(
        destination / "SOURCE_INTEGRITY.json",
        {
            "status": "PASS",
            "scope": "Four-member byte custody, completion/validation bindings, full record-family counts; all supplied source hashes/lengths/UTF8; selected record identity hashes and file spans. Does not re-execute Parser or reassert exhaustive Parser conformance.",
            "native_members": actual,
            "family_counts": dict(counts),
            "file_count": len(files),
            "source_file_count": sum("source_snapshot" in f for f in files),
            "source_bytes": sum(f["data"]["byte_length"] for f in files if "source_snapshot" in f),
            "catalog": binding(destination / "catalog.json"),
        },
    )
    return payload
