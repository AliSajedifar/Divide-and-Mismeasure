"""Authenticate the small, actually used source/framework dependency closure."""

from pathlib import Path

from .dcp_check import need
from .intake import binding, read


def framework_bindings(directory: Path) -> dict:
    rulepath = directory / "DERIVATION_RULES.json"
    if not rulepath.exists():
        need(directory.name == "seatsurfing", "missing required framework rules")
        return {"mode": "SOURCE_SQL_NO_ORM_FRAMEWORK_DERIVATION", "files": []}
    rules = read(rulepath)
    depath = directory / "DEPENDENCY_BINDINGS.json"
    deps = read(depath)
    rows = []
    for row in rules["files"]:
        retained = directory.parent.parent / row["retained_copy"]
        need(binding(retained) == {k: row[k] for k in ["bytes", "sha256"]}, "framework witness changed")
        dep = next(
            d
            for d in deps
            if d["dependency"]["module_path"] == row["module"] and d["dependency"]["version"] == row["version"]
        )
        entry = next(e for e in dep["entries"] if e["path"] == row["relative_path"])
        need(
            dep["matches_native"]
            and dep["observed_digest"] == row["native_dependency_digest"] == dep["dependency"]["input_sha256"],
            "framework native identity differs",
        )
        need(
            entry["sha256"] == row["sha256"] and entry["byte_length"] == row["bytes"],
            "framework file not bound to native dependency",
        )
        rows.append({**row, "path": str(retained.resolve())})
    return {
        "mode": "BOUND_PINNED_FRAMEWORK_SOURCE",
        "rules": {"path": str(rulepath.resolve()), **binding(rulepath)},
        "dependency_inventory": {"path": str(depath.resolve()), **binding(depath)},
        "files": rows,
    }
