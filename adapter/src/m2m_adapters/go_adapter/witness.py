"""Bounded, source-first expectations, never a general source analyzer."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ..core.serialization import write_json
from .contracts import require
from .intake import RawIndex, binding, read


def compare_witness(raw: RawIndex, plan_path: Path, destination: Path) -> dict[str, Any]:
    plan = read(plan_path)
    results = []
    files = {r["data"]["path"]: r for r in raw.rows("file")}
    for case in plan["cases"]:
        f = files[case["native_path"]]
        source = raw.source(f["id"])
        require(hashlib.sha256(source).hexdigest() == case["source_sha256"], "source-first witness bytes changed")
        records = [r for r in raw.rows() if r["data"].get("file", {}).get("id") == f["id"]]
        matches: dict[str, dict[str, Any]] = {}
        checks = []
        for item in case["expectations"]:
            a, b = item["start"], item["end"]
            require(source[a:b].decode("utf-8") == item["source_text"], "witness source span mismatch")
            selected = [
                r
                for r in records
                if r["family"] == item["family"]
                and r["data"].get("kind") == item["kind"]
                and r["data"].get(item["span_field"], {}).get("start") == a
                and (item.get("start_only", False) or r["data"][item["span_field"]]["end"] == b)
            ]
            ok = len(selected) == item.get("expected_count", 1)
            detail = {"expected": item, "native_records": selected, "match": ok}
            if ok and selected:
                record = selected[0]
                matches[item["label"]] = record
                if "owner_label" in item:
                    ok = record["data"]["owner"]["id"] == matches[item["owner_label"]]["id"]
                if "target_label" in item:
                    ok = ok and record["data"]["target"]["id"] == matches[item["target_label"]]["id"]
                if "owner_name" in item:
                    owner = raw.get(record["data"]["owner"]["id"])
                    ok = ok and owner["data"].get("name") == item["owner_name"]
                    detail["owner_record"] = owner
                    if "owner_file" in item:
                        owner_file = raw.get(owner["data"]["file"]["id"])
                        ok = ok and owner_file["data"]["path"] == item["owner_file"]
                        detail["owner_physical_file"] = owner_file["data"]["path"]
            detail["match"] = ok
            checks.append(detail)
        if "no_initializer_region" in case:
            a, b = case["no_initializer_region"]
            unexpected = [
                r for r in records if r["data"].get("kind") == "INITIALIZER" and a <= r["data"]["span"]["start"] < b
            ]
            checks.append(
                {
                    "expected": "NO_INITIALIZER_WITHOUT_RHS",
                    "region": [a, b],
                    "native_records": unexpected,
                    "match": not unexpected,
                }
            )
        results.append(
            {
                "native_file_id": f["id"],
                "path": case["native_path"],
                "source_sha256": case["source_sha256"],
                "region": case["region"],
                "source_text": source[slice(*case["region"])].decode("utf-8"),
                "scope": {k: f["data"][k] for k in ("origin", "role", "membership", "semantic_inclusion")},
                "comparisons": checks,
            }
        )
    output = {
        "subject": plan["subject"],
        "status": "MATCHED"
        if all(c["match"] for r in results for c in r["comparisons"])
        else "MISMATCH_REQUIRES_CLASSIFICATION",
        "scope": "SAMPLED_SOURCE_CONFORMANCE_NOT_EXHAUSTIVE_EXTRACTION_COMPLETENESS",
        "source_first_plan": {"path": str(plan_path.resolve()), **binding(plan_path)},
        "input_bindings": raw.inputs,
        "comparisons": results,
    }
    write_json(destination, output)
    return output
