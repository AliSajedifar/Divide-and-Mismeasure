"""Read-only integration for the explicitly adapted Java R10 package."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

TREATMENT = "RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def is_r10(path):
    manifest = Path(path).parent / "run-manifest.json"
    return manifest.is_file() and read_json(manifest).get("treatment_id") == TREATMENT


def restore_axis(data, path):
    root = Path(path).parent
    entries = read_json(root / "entity-order-manifest.json")["entries"]
    names = [entry["native_alias"] for entry in entries]
    if [e["ordinal"] for e in entries] != list(range(len(entries))):
        raise ValueError("Entity manifest ordinals are not in stored order")
    if len(set(names)) != len(names) or len({e["canonical_id"] for e in entries}) != len(names):
        raise ValueError("Conflicting entity identities")
    if "__entity__" in data.columns:
        if list(data.columns[:1]) != ["__entity__"] or data["__entity__"].tolist() != names:
            raise ValueError("Conflicting explicit entity column")
        data = data.set_index("__entity__", verify_integrity=True)
    elif data.index.name != "__entity__" or data.index.tolist() != names or not data.index.is_unique:
        raise ValueError("Missing or conflicting restored entity index")
    expected = (read_json(root / "vocabulary-manifest.json")["vocabulary"]
                if Path(path).name == "class_tfidf.parquet" else names)
    if data.columns.tolist() != expected or not data.columns.is_unique:
        raise ValueError("Matrix column order conflicts with declared axis")
    if not all(dtype == np.dtype("float64") for dtype in data.dtypes):
        raise ValueError("Expected unmodified float64 numeric features")
    if not np.isfinite(data.to_numpy()).all():
        raise ValueError("Non-finite input features")
    return data


def verify_package(package, subject=None):
    root = Path(package).resolve(strict=True)
    manifest = read_json(root / "run-manifest.json")
    if (manifest["method"] != "rldec" or manifest["treatment_id"] != TREATMENT
            or manifest["treatment_version"] != "1.0.0"
            or manifest["terminal"] != "EMITTED_EXPLICIT_ADAPTED_INPUT"
            or (subject is not None and manifest["subject"]["subject_id"] != subject)):
        raise ValueError("Package identity/treatment conflict")
    ledgers = {}
    for ledger in ("checksums.sha256", "package-checksums.sha256"):
        checked = []
        for line in (root / ledger).read_text().splitlines():
            digest, relative = line.split(None, 1)
            member = (root / relative.lstrip("*")).resolve(strict=True)
            if not member.is_relative_to(root) or member.is_symlink():
                raise ValueError("Unsafe package member")
            if hashlib.sha256(member.read_bytes()).hexdigest() != digest:
                raise ValueError("Package checksum conflict: " + relative)
            checked.append(relative)
        ledgers[ledger] = checked
    shapes = {}
    for name in ("class_interactions.parquet", "class_tfidf.parquet", "class_word_count.parquet"):
        shapes[name] = list(restore_axis(pd.read_parquet(root / name), root / name).shape)
    inventory = [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size,
                  "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
                 for p in sorted(root.rglob("*")) if p.is_file()]
    return {"package": str(root), "manifest": manifest, "shapes": shapes,
            "ledger_scopes": ledgers, "inventory": inventory}
