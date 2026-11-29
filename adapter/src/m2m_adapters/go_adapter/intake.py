"""Authenticated native snapshot and disk-backed mechanical record access.

No writer policy is used in exported-universe accounting. The pinned producer
validator remains the conditional-shape oracle; this independent enumeration
also checks every exported record, reference, span and per-file emission count.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

import ijson  # type: ignore[import-untyped]

from ..core.serialization import write_json
from .contracts import MEMBERS, InputError, require


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def binding(path: Path) -> dict[str, Any]:
    return {"bytes": path.stat().st_size, "sha256": sha(path)}


def read(path: Path) -> Any:
    return json.loads(path.read_bytes(), object_pairs_hook=unique_pairs, parse_constant=reject_constant)


def reject_constant(value: str) -> Any:
    raise InputError(f"nonfinite JSON constant: {value}")


def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON key: {key}")
        result[key] = value
    return result


class UniqueMap(dict[str, Any]):
    def __setitem__(self, key: str, value: Any) -> None:
        require(key not in self, f"duplicate JSON key: {key}")
        super().__setitem__(key, value)


def validator_identity(identity: dict[str, Any]) -> None:
    receipt = Path(identity["receipt_path"])
    require(sha(receipt) == identity["receipt_sha256"], "validator receipt changed")
    recorded = read(receipt)
    parts = [Path(p) for p in identity["classpath"].split(os.pathsep)]
    actual = {p.relative_to(parts[0]).as_posix(): sha(p) for p in parts[0].rglob("*.class")}
    require(actual and actual == recorded["classes"] == identity["classes"], "validator classes changed")
    require({p.name: sha(p) for p in parts[1:]} == recorded["binding"]["dependencies"], "validator jars changed")
    require(recorded["binding"] == identity["binding"], "validator identity mismatch")
    if "java_sha256" in identity:
        require(sha(Path(identity["java"])) == identity["java_sha256"], "Java executable changed")


def configured_validator(config: dict[str, Any]) -> dict[str, Any]:
    """Admit either the original identity file or an explicitly selected verified_java build."""
    allowed = {"native_validator_identity", "native_validator_build", "java_executable", "database_mode"}
    require(set(config) <= allowed, "unknown native configuration")
    require(config.get("database_mode", "native-only") == "native-only", "database supplement NOT_IMPLEMENTED")
    if "native_validator_build" not in config:
        require("java_executable" not in config, "historical validator identity already selects Java")
        require(
            "native_validator_identity" in config, "native_validator_identity or native_validator_build is required"
        )
        original = read(Path(config["native_validator_identity"]))
        if not isinstance(original, dict):
            raise InputError("validator identity must be a JSON object")
        return original
    require("native_validator_identity" not in config, "select exactly one validator binding")
    report = read(Path(config["native_validator_build"]))
    receipt = Path(report["receipt"])
    require(receipt.is_absolute() and receipt.is_file(), "verified_java build receipt is missing")
    require(sha(receipt) == report["receipt_sha256"], "validator receipt changed")
    record = read(receipt)
    require(record["binding"]["source_sha256"] == report["source_sha256"], "validator source binding mismatch")
    paths = [Path(p) for p in report["classpath"].split(os.pathsep)]
    require(all(p.is_absolute() for p in paths) and paths[0] == receipt.parent / "classes", "validator build classpath")
    require(len(paths) == 1 + len(record["binding"]["dependencies"]), "validator dependency count")
    java = config.get("java_executable", shutil.which("java"))
    if not isinstance(java, str) or not Path(java).is_file():
        raise InputError("select a Java 21 executable with java_executable or PATH")
    java_path = Path(java).resolve(strict=True)
    version = subprocess.run([str(java_path), "-version"], capture_output=True, text=True, check=True)
    require(re.search(r'version "21(?:[.+"-])', version.stderr + version.stdout), "Java 21 runtime required")
    identity = {
        "receipt_path": str(receipt),
        "receipt_sha256": report["receipt_sha256"],
        "classpath": report["classpath"],
        "binding": record["binding"],
        "classes": record["classes"],
        "java": str(java_path),
        "java_sha256": sha(java_path),
    }
    validator_identity(identity)
    return identity


def snapshot(
    entry: dict[str, Any], work: Path, validator: dict[str, Any], *, accepted_early_execution: str | None = None
) -> Path:
    """Validate once per subject; the early execution requires an explicit pinned digest.

    The optional digest is caller-supplied authority for the command actually
    observed in this implementation session, never auto-discovered PASS reuse.
    Public CLI does not expose it. All native/snapshot/validator bytes are rebound.
    """
    source = Path(entry["native_directory_absolute"])
    require(set(p.name for p in source.iterdir()) == set(MEMBERS), "native member set")
    target = work / "native-snapshot"
    target.mkdir(parents=True, exist_ok=True)
    for name in MEMBERS:
        p = source / name
        require(
            p.is_file()
            and not p.is_symlink()
            and not (getattr(p.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
            f"linked member: {name}",
        )
        if not (target / name).exists():
            shutil.copyfile(p, target / name)
        require(binding(target / name) == entry["files"][name] == binding(p), f"input byte binding: {name}")
    require(set(p.name for p in target.iterdir()) == set(MEMBERS), "snapshot member set")
    validator_identity(validator)
    log = work / "native-validation-execution.json"
    command = [
        validator["java"],
        "-cp",
        validator["classpath"],
        "org.mono2micro.goparser.Main",
        "validate",
        str(target.resolve()),
    ]
    if accepted_early_execution is not None:
        require(sha(log) == accepted_early_execution, "early native execution changed")
        prior = read(log)
        require(
            prior["exit_code"] == 0
            and prior["input_members"] == entry["files"]
            and prior["command"] == command
            and prior["validator_receipt_sha256"] == validator["receipt_sha256"],
            "early validation binding",
        )
    else:
        start = time.perf_counter()
        process = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
        write_json(
            log,
            {
                "command": command,
                "exit_code": process.returncode,
                "stdout": process.stdout,
                "stderr": process.stderr,
                "seconds": time.perf_counter() - start,
                "input_members": entry["files"],
                "validator_receipt_sha256": validator["receipt_sha256"],
            },
        )
        require(process.returncode == 0, f"native validator rejected bundle: {process.stderr[-3000:]}")
    return target


class RawIndex:
    """One subject's neutral SQL record index; raw pointer ordinals never change."""

    def __init__(self, directory: Path, database: Path):
        self.directory = directory
        self.database = database
        self.inputs = {name: binding(directory / name) for name in MEMBERS}
        self.input = read(directory / "input.json")
        self.complete = read(directory / "complete.json")
        self.validation = read(directory / "validation.json")
        require(self.input["format_version"] == "go-facts-v1", "input format")
        for name, key in (
            ("input.json", "input_sha256"),
            ("native.json", "native_sha256"),
            ("validation.json", "validation_sha256"),
        ):
            require(self.complete[key] == self.inputs[name]["sha256"], f"completion binding: {key}")
        require(
            self.validation["status"] == "VALID"
            and self.validation["native_sha256"] == self.inputs["native.json"]["sha256"],
            "validation receipt",
        )
        with (directory / "native.json").open("rb") as stream:
            self.analysis = next(ijson.items(stream, "analysis"))
        require(self.analysis["input_sha256"] == self.inputs["input.json"]["sha256"], "context mismatch")
        require(self.analysis["facts_sha256"] == self.complete["facts_sha256"], "facts provenance mismatch")
        require(not database.exists(), "index exists; reuse requires a new live verification session")
        self.db = sqlite3.connect(database)
        self.db.executescript("""
            CREATE TABLE records(id TEXT PRIMARY KEY, ordinal INTEGER UNIQUE, family TEXT, kind TEXT,
              file TEXT, owner TEXT, raw TEXT);
            CREATE TABLE sources(id TEXT PRIMARY KEY, bytes BLOB);
        """)
        try:
            with (directory / "native.json").open("rb") as stream:
                for ordinal, row in enumerate(ijson.items(stream, "records.item", map_type=UniqueMap)):
                    data = row["data"]
                    if row["family"] == "file" and "content_base64" in data:
                        raw = base64.b64decode(data.pop("content_base64"), validate=True)
                        require(
                            len(raw) == data["byte_length"] and hashlib.sha256(raw).hexdigest() == data["sha256"],
                            f"source hash: {data['path']}",
                        )
                        raw.decode("utf-8")
                        self.db.execute("INSERT INTO sources VALUES(?,?)", (row["id"], raw))
                    self.db.execute(
                        "INSERT INTO records VALUES(?,?,?,?,?,?,?)",
                        (
                            row["id"],
                            ordinal,
                            row["family"],
                            data.get("kind", ""),
                            data.get("file", {}).get("id"),
                            data.get("owner", {}).get("id"),
                            json.dumps(row, ensure_ascii=False, separators=(",", ":")),
                        ),
                    )
            self.db.executescript(
                "CREATE INDEX family_order ON records(family,ordinal); CREATE INDEX file_order ON records(file,ordinal);"
            )
            self.db.commit()
        except sqlite3.IntegrityError as error:
            raise InputError(f"duplicate native identity: {error}") from error
        try:
            self.universe = self.audit_universe()
        except Exception:
            self.close()
            raise

    def rows(self, family: str | None = None) -> Iterator[dict[str, Any]]:
        sql = "SELECT ordinal,raw FROM records"
        args: tuple[Any, ...] = ()
        if family:
            sql += " WHERE family=?"
            args = (family,)
        for ordinal, raw in self.db.execute(sql + " ORDER BY ordinal", args):
            row = json.loads(raw)
            row["pointer"] = f"/records/{ordinal}"
            yield row

    @lru_cache(maxsize=8192)  # noqa: B019 - bounded; close() always clears this subject cache.
    def get(self, identifier: str) -> dict[str, Any]:
        result = self.db.execute("SELECT ordinal,raw FROM records WHERE id=?", (identifier,)).fetchone()
        require(result is not None, f"dangling LOCAL: {identifier}")
        row: dict[str, Any] = json.loads(result[1])
        row["pointer"] = f"/records/{result[0]}"
        return row

    def source(self, identifier: str) -> bytes:
        result = self.db.execute("SELECT bytes FROM sources WHERE id=?", (identifier,)).fetchone()
        require(result is not None, f"missing promised source: {identifier}")
        return bytes(result[0])

    def assert_bound(self) -> None:
        require({n: binding(self.directory / n) for n in MEMBERS} == self.inputs, "stale input binding")

    def close(self) -> None:
        self.get.cache_clear()
        self.db.close()

    def audit_universe(self) -> dict[str, Any]:
        metadata = {
            r[0]: (r[1], r[2], r[3], r[4]) for r in self.db.execute("SELECT id,family,kind,file,owner FROM records")
        }
        files = {r["id"]: r["data"] for r in self.rows("file")}
        families: Counter[str] = Counter()
        kinds: Counter[str] = Counter()
        refs: Counter[str] = Counter()
        inventory: dict[str, Counter[str]] = defaultdict(Counter)
        call_states: Counter[str] = Counter()
        spans = 0
        local_refs = 0

        def walk(value: Any, path: str, row: dict[str, Any]) -> None:
            nonlocal spans, local_refs
            if isinstance(value, dict):
                if value.get("scope") == "LOCAL":
                    target = value["id"]
                    require(target in metadata, f"dangling LOCAL {row['pointer']}{path}")
                    family, kind, _, _ = metadata[target]
                    leaf = path.rsplit("/", 1)[-1]
                    expected = {
                        "file": {"file"},
                        "package": {"package"},
                        "owner": {"package", "declaration"},
                        "declared_method": {"declaration"},
                        "parameter": {"declaration"},
                    }.get(leaf)
                    if "/diagnostic_refs/" in path:
                        expected = {"diagnostic"}
                    if expected:
                        require(family in expected, f"wrong LOCAL family {row['pointer']}{path}")
                    if path == "/binding/target" and row["data"].get("kind") == "CALL":
                        require(
                            family == "declaration"
                            and kind in {"FUNCTION", "METHOD", "INTERFACE_METHOD", "INIT_FUNCTION", "CLOSURE"},
                            "wrong call target kind",
                        )
                    refs[f"{row['family']}/{row['data'].get('kind', '')}/{path.split('/')[1]}->{family}/{kind}"] += 1
                    local_refs += 1
                if set(value) == {"file", "start", "end"}:
                    file = files.get(value["file"].get("id"))
                    require(
                        file is not None and 0 <= value["start"] <= value["end"] <= file["byte_length"],
                        f"span bounds: {row['pointer']}{path}",
                    )
                    spans += 1
                for key, child in value.items():
                    walk(child, f"{path}/{key}", row)
            elif isinstance(value, list):
                for number, child in enumerate(value):
                    walk(child, f"{path}/{number}", row)

        for row in self.rows():
            d, family = row["data"], row["family"]
            families[family] += 1
            kinds[f"{family}/{d.get('kind', '')}"] += 1
            ingredients = {k: str(v["id"] if isinstance(v, dict) else v) for k, v in row["key"]["ingredients"].items()}
            key_kind = row["key"]["kind"]
            semantic = f"go-id-v1|kind={len(key_kind.encode())}:{key_kind}" + "".join(
                f"|{key}={len(val.encode())}:{val}" for key, val in sorted(ingredients.items())
            )
            require(
                semantic == row["semantic_key"] and ingredients["context"] == self.inputs["input.json"]["sha256"],
                "native semantic/context identity",
            )
            expected = key_kind + ":" + hashlib.sha256(("identity-scheme=go-id-v1\n" + semantic).encode()).hexdigest()
            require(expected == row["id"], "native ID hash")
            walk(d, "", row)
            if family in {"declaration", "occurrence"}:
                require(d["span"]["file"] == d["file"], "physical file/span mismatch")
                cat = "DECLARATION" if family == "declaration" else d["kind"]
                if cat in {"CALL", "CONVERSION", "UNCLASSIFIED_APPLICATION"}:
                    cat = "CALL_EXPR"
                inventory[d["file"]["id"]][cat] += 1
            if family == "occurrence" and d["kind"] == "CALL":
                call_states[
                    "/".join(
                        (
                            d["binding"]["status"],
                            d["binding"]["target"]["scope"],
                            d["dispatch"]["kind"],
                            d["dispatch"]["status"],
                            d["call_mode"],
                        )
                    )
                ] += 1
        require(
            dict(families) == {k: v for k, v in self.complete["record_counts"].items() if v},
            "family inventory mismatch",
        )
        source_inventory = {f["path"]: f for f in self.input["files"]}
        require(set(source_inventory) == {d["path"] for d in files.values()}, "file inventory membership")
        category_rows = []
        for fid, d in files.items():
            source = source_inventory[d["path"]]
            require(
                source["sha256"] == d["sha256"] and source["byte_length"] == d["byte_length"], "file inventory binding"
            )
            if d["semantic_inclusion"] == "SELECTED":
                self.source(fid)
            for item in d["inventory"]["categories"]:
                if d["inventory"]["status"] != "UNOBSERVABLE":
                    require(
                        item["observed"] == item["emitted"] + item["excluded"] + item["unavailable"],
                        "inventory arithmetic",
                    )
                    require(
                        item["emitted"] == inventory[fid][item["category"]],
                        f"inventory actual emission {d['path']} {item['category']}",
                    )
                category_rows.append(
                    {
                        "file_id": fid,
                        "path": d["path"],
                        "inventory_status": d["inventory"]["status"],
                        **item,
                        "independently_counted_emitted": inventory[fid][item["category"]],
                    }
                )
        done: set[str] = set()
        for identifier, (family, _, _, _) in metadata.items():
            if family not in {"declaration", "occurrence"}:
                continue
            trail: set[str] = set()
            current: str | None = identifier
            while current and current not in done:
                require(current not in trail, f"owner cycle: {identifier}")
                trail.add(current)
                current = metadata[current][3]
            done.update(trail)
        return {
            "scope": "FULL_EXPORTED_UNIVERSE_NOT_EXHAUSTIVE_SOURCE_EXTRACTION",
            "families": dict(families),
            "variants": dict(kinds),
            "local_reference_occurrences": local_refs,
            "reference_target_kinds": dict(refs),
            "source_span_count": spans,
            "owner_graph_nodes_checked": len(done),
            "call_states": dict(call_states),
            "files": len(files),
            "source_files_with_bytes": self.db.execute("SELECT count(*) FROM sources").fetchone()[0],
            "inventory_categories": category_rows,
            "discrepancies": [],
        }
