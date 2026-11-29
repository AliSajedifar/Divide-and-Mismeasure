"""Conditional publication of the closed ezBookkeeping XORM declaration boundary.

This is a distinct source-derived input mode. It never satisfies the old
deployed-database authority obligation and does not execute a DCP consumer.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

from .dcp_check import XORM_MODELS, check_orm, need, nodes
from .dcp_source import read_catalog, save
from .intake import binding, read
from .publication import members, seal

MODE = "DCP_GO_FILE_XORM_DECLARED_LOGICAL_SCHEMA_V1"
XORM_DIGEST = "a62d5832422a10a3b32c749c3727a124b32c0bb40cf8392b3fda534700bfc7d1"


def table_id(table: dict[str, Any]) -> str:
    return (
        "go-dcp-table:"
        + hashlib.sha256(
            (MODE + "\n" + table["owner"]["native_entity_id"] + "\n" + table["table_name"]["value"]).encode()
        ).hexdigest()
    )


def retained_calls(index: Path, ordered: list[str]) -> dict[str, Any]:
    cell = next(c for c in read(index)["cells"] if c["subject"] == "ezbookkeeping" and c["method"] == "mo2om")
    contract = read(Path(cell["consumer_contract"]["path"]))
    need(contract["data"]["ordered_unit_ids"] == ordered, "retained call file axis differs")
    names = ["file_calls.parquet", "call-contributions.jsonl"]
    refs = {name: cell["method_inputs"][name] for name in names}
    for ref in refs.values():
        need(
            binding(Path(ref["path"])) == {k: ref[k] for k in ("bytes", "sha256")},
            "retained structural reference changed",
        )
    return {
        "status": "EXACT_EXTERNAL_DEPENDENCY_NOT_RECOMPUTED",
        "inputs": refs,
        "original_producer": cell["implementation_sha256"],
        "scientific_validation": (
            "Retains the referenced successor's independent receiving validation under the new native inputs; this DCP operation checks byte bindings and the identical file axis."
            if cell.get("successor_adoption") == "FRESH_NEW_NATIVE_RECEIVING_VERIFICATION"
            else "Retains original v1 validation only; current task verifies byte bindings and identical file axis, not fresh numeric correctness."
        ),
        "downstream": "A future Go loader must translate direct/local call evidence to the existing DCP source-stage call-pair interface without changing weighting, clustering or constraints.",
    }


def name(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    if node.get("kind") == "Ident":
        return node["Name"]
    if node.get("kind") == "SelectorExpr":
        return name(node["X"]) + "." + node["Sel"]["Name"]
    return ""


def census(directory: Path, evidence: dict[str, Any]) -> dict[str, Any]:
    catalog = read_catalog(directory)
    need(catalog["subject"] == "ezbookkeeping", "source-specific boundary only")
    check_orm(catalog, evidence)
    deps = read(directory / "DEPENDENCY_BINDINGS.json")
    need(
        len(deps) == 1 and deps[0]["matches_native"] and deps[0]["observed_digest"] == XORM_DIGEST,
        "pinned XORM implementation required",
    )
    need(
        not evidence["missing_evidence"] and not evidence["sql_statements"],
        "unresolved SQL/schema evidence blocks closed declaration scope",
    )
    need(all(not t["unresolved_fields"] for t in evidence["tables"]), "unknown fields")
    files = {f["id"]: f for f in catalog["files"]}
    roots = []
    exec_calls = []
    sync_calls = []
    for line in (directory / "syntax.jsonl").open(encoding="utf-8"):
        tree = json.loads(line)
        path = files[tree["id"]]["data"]["path"]
        for n in nodes(tree["syntax"]):
            if n.get("kind") == "FuncDecl":
                need(n["Name"]["Name"] not in {"TableName", "TableIndices"}, "custom table behavior unsupported")
            if n.get("kind") != "CallExpr":
                continue
            fun = name(n["Fun"])
            leaf = fun.split(".")[-1]
            need(
                leaf
                not in {"SetMapper", "SetTableMapper", "SetColumnMapper", "SetSchema", "CreateTables", "CreateTable"},
                "unaccounted schema/naming path",
            )
            if leaf == "SyncStructs":
                need(path == "cmd/database.go" and len(n["Args"]) == 1, "unrecognized registration site")
                arg = n["Args"][0]
                need(
                    arg["kind"] == "CallExpr" and name(arg["Fun"]) == "new" and len(arg["Args"]) == 1,
                    "nonliteral registry argument",
                )
                model = name(arg["Args"][0])
                need(model.startswith("models."), "registry model namespace")
                roots.append(
                    {
                        "model": model[7:],
                        "datastore": fun.rsplit(".", 1)[0],
                        "source_path": path,
                        "file_id": tree["id"],
                        "start": n["start"],
                        "end": n["end"],
                    }
                )
            if leaf in {"Sync", "Sync2"}:
                sync_calls.append((path, fun, n["Args"]))
            if leaf in {"Exec", "ExecContext"}:
                exec_calls.append((path, n))
    need(len(roots) == 17 and {r["model"] for r in roots} == set(XORM_MODELS), "closed SyncStructs model census")
    need(len(sync_calls) == 1 and sync_calls[0][0] == "pkg/datastore/datastore.go", "unexpected Sync2 fan-out")
    need(len(sync_calls[0][2]) == 1 and name(sync_calls[0][2][0]) == "beans", "Sync2 must forward the registered beans")
    # In the bound source, only these two raw SQL calls exist; their prefixes are
    # transaction savepoint operations. No unknown executable DDL is zero-filled.
    need(
        len(exec_calls) == 2 and all(path == "pkg/datastore/database.go" for path, _ in exec_calls),
        "unknown raw SQL path",
    )
    for _, n in exec_calls:
        literal = [v.get("decoded") for v in nodes(n["Args"][0]) if v.get("kind") == "BasicLit"]
        need(literal in [["SAVEPOINT "], ["ROLLBACK TO SAVEPOINT "]], "raw SQL is not a known transaction control")
    model_files = {t["owner"]["file_id"] for t in evidence["tables"]}
    need(
        len(model_files) == 17 and all(m["cardinality"] <= 1 for m in evidence["file_mapping"]),
        "one model/table per file required",
    )
    need(len(evidence["file_mapping"]) == 367, "all file units retained")
    return {
        "status": "CLOSED_DECLARED_MODEL_CENSUS",
        "registered_models": roots,
        "model_count": 17,
        "column_count": 201,
        "model_owner_files": 17,
        "other_file_units": 350,
        "direct_sync2_wrappers": len(sync_calls),
        "raw_sql_transaction_controls": len(exec_calls),
        "foreign_key_state": "KNOWN_EMPTY_IN_DECLARED_XORM_MODEL_BOUNDARY",
        "foreign_key_count": 0,
        "foreign_key_basis": "Bound xorm v1.4.1 tag parser and schemas.Table represent columns, primary keys and indexes; selected Base/MySQL/Postgres CreateTableSQL and Sync2 path generate no FK declarations from these scalar fields. Explicit application ID references are not promoted to declared FK constraints. This says nothing about pre-existing/deployed database FKs.",
        "physical_database_instances": None,
        "physical_database_instances_reason": "Configurable UserStore/TokenStore/UserDataStore and shard deployment are not selected. The carrier represents the 17 distinct logical model definitions, not a census of deployed table instances.",
        "mapping_interpretation": "A file owns a table exactly when it declares a registered model. Other files are CONFIRMED_NO_TABLE for this closed schema-owner relation; they may access persistent data and remain code documents.",
    }


def build(directory: Path, staging: Path, old_index: Path, identity: dict[str, Any]) -> None:
    evidence = read(directory / "candidates/source-evidence.json")
    closure = census(directory, evidence)
    need(not staging.exists(), "refuse staging overwrite")
    staging.mkdir(parents=True)
    tables = sorted(evidence["tables"], key=lambda t: t["table_name"]["value"].encode())
    for table in tables:
        table["table_id"] = table_id(table)
        table["candidate_foreign_key_universe"] = table["foreign_key_universe"]
        table["foreign_key_universe"] = {
            "state": "KNOWN_EMPTY_IN_DECLARED_XORM_MODEL_BOUNDARY",
            "count": 0,
            "basis": "Closed source census and exact framework code in coverage-summary.json; deployed FK universe remains UNKNOWN",
        }
        table["foreign_keys"] = []
    data = {
        t["table_name"]["value"]: {
            "columns": [c["column_name"]["value"] for c in t["columns"]],
            "primaryKey": t["primary_key"]["columns"][0]
            if len(t["primary_key"]["columns"]) == 1
            else t["primary_key"]["columns"],
            "foreignKeys": [],
        }
        for t in tables
    }
    save(staging / "data.json", data)
    save(
        staging / "database-evidence.json",
        {
            "format": MODE,
            "scope": closure,
            "deployed_database_authority": "NOT_ESTABLISHED",
            "tables": tables,
            "native_members": evidence["native_members"],
            "dependency_bindings": read(directory / "DEPENDENCY_BINDINGS.json"),
        },
    )
    save(
        staging / "table-order.json",
        {"format": MODE, "ordered_tables": list(data), "ordered_table_ids": [t["table_id"] for t in tables]},
    )
    cell = next(c for c in read(old_index)["cells"] if c["subject"] == "ezbookkeeping" and c["method"] == "monoembed")
    docs = cell["method_inputs"]["unit-documents.jsonl"]
    source = Path(docs["path"])
    need(binding(source) == {k: docs[k] for k in ("bytes", "sha256")}, "retained document dependency changed")
    shutil.copyfile(source, staging / "unit-documents.jsonl")
    documents = [json.loads(line) for line in (staging / "unit-documents.jsonl").open(encoding="utf-8")]
    ordered = [d["unit_id"] for d in documents]
    mapping = {m["file_id"]: m for m in evidence["file_mapping"]}
    need(set(ordered) == set(mapping) and len(ordered) == 367, "document/file-axis bijection")
    rows = [
        {
            "unit_id": fid,
            "path": mapping[fid]["path"],
            "state": "MAPPED" if mapping[fid]["candidate_tables"] else "CONFIRMED_NO_TABLE",
            "table_names": mapping[fid]["candidate_tables"],
            "basis": "CLOSED_REGISTERED_MODEL_DECLARATION_OWNERSHIP",
            "access_relationship": "NOT_USED_FOR_LABEL_TRANSFER",
        }
        for fid in ordered
    ]
    byname = {t["table_name"]["value"]: t for t in tables}
    for row in rows:
        row["table_ids"] = [byname[n]["table_id"] for n in row["table_names"]]
        row["native_model_contributors"] = [byname[n]["owner"] for n in row["table_names"]]
    save(staging / "retained-source-structure-reference.json", retained_calls(old_index, ordered))
    (staging / "table-to-unit.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in rows), encoding="utf-8"
    )
    save(
        staging / "units.json",
        {"format": MODE, "unit_kind": "GO_SOURCE_FILE", "ordered_unit_ids": ordered, "units": rows},
    )
    save(
        staging / "entity-order-manifest.json",
        {
            "format": MODE,
            "ordered_unit_ids": ordered,
            "ordered_tables": list(data),
            "rule": "Retained v1 file order; UTF8 byte-sorted exact logical table names",
        },
    )
    gaps = [
        "DEPLOYED_DATABASE_AUTHORITY_NOT_ESTABLISHED",
        "NATIVE_DATABASE_SNAPSHOT_PARITY_NOT_ESTABLISHED",
        "GO_FILE_FRONTEND_REQUIRED",
        "APPLICATION_RELATIONSHIPS_NOT_DATABASE_FK_FACTS",
        "PHYSICAL_DATABASE_INSTANCE_UNIVERSE_UNKNOWN",
    ]
    save(
        staging / "consumer-input-contract.json",
        {
            "format": MODE,
            "method": "data-centric",
            "subject": "ezbookkeeping",
            "input_mode": MODE,
            "unit_kind": "GO_SOURCE_FILE",
            "method_inputs": ["data.json", "table-order.json", "unit-documents.jsonl", "table-to-unit.jsonl"],
            "ordered_unit_ids": ordered,
            "transformations_already_applied": [
                "Interpret the 17 registered XORM logical model declarations using the bound v1.4.1 default SnakeMapper; retain 201 ordered column names and all explicit primary-key components.",
                "Establish a known-empty declared FK set from the selected XORM schema-generation path; retain deployed FK and application-relationship uncertainty separately.",
                "Join registered model native entities to their unchanged owning file units; preserve all 367 exact file documents and file order.",
            ],
            "transformations_not_applied": [
                "Native name preprocessing and table enrichment",
                "TF-IDF/BERT features",
                "Numerical normalization",
                "Database/source clustering and constraint algorithms",
                "Table cluster label transfer",
                "Go consumer bridge",
            ],
            "consumer_readiness": "NOT_IMPLEMENTED",
            "method_execution": "NOT_RUN",
            "model_execution": "NOT_RUN",
            "native_equivalence": "NOT_ESTABLISHED",
            "native_condition_gaps": gaps,
            "loader_rule": "Load source-derived data.json only with its MODE sidecar and exact file-ID mappings; bypass ParseJava. Preserve existing DCP numerical/constraint behavior. No generated source units or fake Java classes.",
            "foreignKeys_semantics": "Known empty only within the closed declared XORM model schema; never an assertion of deployed absence.",
        },
    )
    save(
        staging / "requirement-status.json",
        {
            "format": MODE,
            "adapted_obligations": [
                {"id": i, "state": "SATISFIED"}
                for i in [
                    "SD-CUSTODY",
                    "SD-CLOSED-LOGICAL-MODEL-UNIVERSE",
                    "SD-DEPENDENCY-CONFIG-BINDING",
                    "SD-COLUMNS-AND-KEYS",
                    "SD-DECLARED-FK-UNIVERSE",
                    "SD-FILE-OWNERSHIP",
                    "SD-CARRIER-EXPRESSIVITY",
                    "SD-EXACT-DOCUMENTS",
                ]
            ],
            "native_obligations": [
                {
                    "id": "G-D02_DATABASE_AUTHORITY",
                    "state": "UNKNOWN",
                    "reason": "Source declarations cannot establish deployed state",
                }
            ],
            "runner_obligations": [{"id": "GO_DCP_CONSUMER", "state": "NOT_RUN"}],
        },
    )
    save(
        staging / "adapter-loss-ledger.json",
        {
            "format": MODE,
            "losses": [
                {
                    "id": "SOURCE_NOT_DEPLOYED",
                    "severity": "S4_CRITICAL",
                    "numerator": None,
                    "denominator": None,
                    "reason": "Actual schema instances and deployed columns/constraints unobservable",
                },
                {
                    "id": "FILE_UNITS",
                    "severity": "S3_HIGH",
                    "numerator": 367,
                    "denominator": 367,
                    "reason": "Retained authorized file units; no class equivalence",
                },
                {
                    "id": "DECLARED_MODEL_CENSUS",
                    "severity": "S0_EXACT",
                    "numerator": 17,
                    "denominator": 17,
                    "reason": "All registered logical models retained",
                },
                {
                    "id": "DECLARED_FK",
                    "severity": "S0_EXACT_WITHIN_SOURCE_MODE",
                    "numerator": 0,
                    "denominator": 0,
                    "reason": "Known empty within this declaration contract; deployed universe null",
                },
            ],
        },
    )
    save(staging / "coverage-summary.json", closure)
    save(
        staging / "dcp-evidence-inventory.json",
        {
            "format": MODE,
            "status": "COMPLETE_FOR_DECLARED_LOGICAL_MODEL_BOUNDARY",
            "source_evidence": {
                "path": str((directory / "candidates/source-evidence.json").resolve()),
                **binding(directory / "candidates/source-evidence.json"),
            },
            "source_integrity": {
                "path": str((directory / "SOURCE_INTEGRITY.json").resolve()),
                **binding(directory / "SOURCE_INTEGRITY.json"),
            },
            "derivation_rules": {
                "path": str((directory / "DERIVATION_RULES.json").resolve()),
                **binding(directory / "DERIVATION_RULES.json"),
            },
            "database_evidence": "database-evidence.json",
            "coverage": "coverage-summary.json",
            "physical_deployed_universe": None,
        },
    )
    save(
        staging / "dcp-input.json",
        {
            "format": MODE,
            "method": "data-centric",
            "subject": "ezbookkeeping",
            "input_mode": MODE,
            "data": "data.json",
            "table_order": "table-order.json",
            "documents": "unit-documents.jsonl",
            "mapping": "table-to-unit.jsonl",
            "structural_reference": "retained-source-structure-reference.json",
            "consumer_contract": "consumer-input-contract.json",
            "ordered_unit_ids": ordered,
            "consumer_readiness": "NOT_IMPLEMENTED",
            "method_execution": "NOT_RUN",
        },
    )
    save(
        staging / "transformation-manifest.json",
        {
            "format": MODE,
            "producer": identity,
            "rules": "Bound XORM default naming, FIELD/TAG native joins, closed explicit registration census, source-model FK emptiness; no numerical transformations",
            "retained_documents": docs,
            "original_index": {"path": str(old_index), **binding(old_index)},
            "source_evidence": {
                "path": str((directory / "candidates/source-evidence.json").resolve()),
                **binding(directory / "candidates/source-evidence.json"),
            },
        },
    )
    save(
        staging / "contract-differences.json",
        {
            "previous_mode": "DCP_GO_FILE_EXPLICIT_DATABASE_V1; NATIVE_ONLY",
            "new_mode": MODE,
            "previous_outcome_preserved": "UNSUPPORTED_MANDATORY_EVIDENCE",
            "changes": [
                "New adapted obligation for declared logical model completeness; deployed-authority atom remains UNKNOWN.",
                "Declared source-model FK set known empty from bound framework and source controls; never native DB authority.",
                "Complete registered-model ownership census qualifies 17 owner files and 350 nonowners for this relation.",
            ],
            "unchanged": [
                "File granularity and admission",
                "DCP numerical/constraint algorithms",
                "All original Go and Java outcomes",
            ],
            "consumer_execution": "NOT_RUN",
        },
    )
    save(
        staging / "execution-record.json",
        {
            "format": MODE,
            "operation": "Adapter input publication only",
            "method_execution": "NOT_RUN",
            "model_execution": "NOT_RUN",
        },
    )
    save(
        staging / "run-manifest.json",
        {
            "format": MODE,
            "subject": "ezbookkeeping",
            "method": "data-centric",
            "terminal": "EMITTED_EXPLICIT_SOURCE_DERIVED_INPUT",
            "producer": identity,
            "native_members": evidence["native_members"],
            "scope": "17 logical XORM model definitions; physical deployment instance/namespace census excluded and unknown",
            "members": sorted(
                [p.name for p in staging.iterdir()]
                + ["run-manifest.json", "checksums.sha256", "package-checksums.sha256"]
            ),
        },
    )
    seal(staging)


def verify(directory: Path, package: Path) -> dict[str, Any]:
    evidence = read(directory / "candidates/source-evidence.json")
    closure = census(directory, evidence)
    before = members(package)
    manifest = read(package / "run-manifest.json")
    need(sorted(before) == manifest["members"], "successor exact membership")
    for filename, exclude in [
        ("checksums.sha256", {"checksums.sha256", "package-checksums.sha256", "execution-record.json"}),
        ("package-checksums.sha256", {"package-checksums.sha256"}),
    ]:
        expected = "".join(f"{r['sha256']}  {n}\n" for n, r in before.items() if n not in exclude)
        need((package / filename).read_text(encoding="utf-8") == expected, "successor seal mismatch")
    catalog = read_catalog(directory)
    decls = {d["id"]: d for d in catalog["declarations"]}
    tags = {}
    for tag in catalog["tags"]:
        m = re_search_xorm(tag["data"]["source_text"])
        if m is not None:
            tags[tag["data"]["target"]["id"]] = m
    expected_tables = {}
    for t in evidence["tables"]:
        owner = t["owner"]["native_entity_id"]
        fs = sorted(
            (d for d in decls.values() if d["data"]["kind"] == "FIELD" and d["data"]["owner"]["id"] == owner),
            key=lambda d: d["data"]["span"]["start"],
        )
        cols = []
        for f in fs:
            n = f["data"]["name"]
            need(n[0].isupper() and tags.get(f["id"]) != "-", "unexpected ignored field in pinned model")
            cols.append("".join(("_" + c.lower()) if c.isupper() and i else c.lower() for i, c in enumerate(n)))
        table, keys = XORM_MODELS[t["model"]]
        expected_tables[table] = {"columns": cols, "primaryKey": keys[0] if len(keys) == 1 else keys, "foreignKeys": []}
    data = read(package / "data.json")
    need(data == dict(sorted(expected_tables.items())), "independently reconstructed successor data mismatch")
    need(read(package / "table-order.json")["ordered_tables"] == sorted(expected_tables), "table order")
    expected_ids = [table_id(t) for t in sorted(evidence["tables"], key=lambda t: t["table_name"]["value"])]
    need(read(package / "table-order.json")["ordered_table_ids"] == expected_ids, "stable table IDs")
    files = {f["id"]: f for f in catalog["files"]}
    documents = []
    with (package / "unit-documents.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            doc = json.loads(line)
            fid = doc["unit_id"]
            source = (directory / files[fid]["source_snapshot"]).read_bytes()
            need(doc["content"].encode("utf-8") == source, "exact document changed")
            documents.append(fid)
    need(len(documents) == 367 and len(set(documents)) == 367, "document conservation")
    need(read(package / "units.json")["ordered_unit_ids"] == documents, "document order")
    mapping = [json.loads(line) for line in (package / "table-to-unit.jsonl").open(encoding="utf-8")]
    need([m["unit_id"] for m in mapping] == documents, "mapping file order")
    byfile = {t["owner"]["file_id"]: [XORM_MODELS[t["model"]][0]] for t in evidence["tables"]}
    for row in mapping:
        need(row["table_names"] == byfile.get(row["unit_id"], []), "table/file ownership mismatch")
        need(row["state"] == ("MAPPED" if row["unit_id"] in byfile else "CONFIRMED_NO_TABLE"), "mapping-state mismatch")
        owners = [t for t in evidence["tables"] if t["owner"]["file_id"] == row["unit_id"]]
        need(
            row["table_ids"] == [table_id(t) for t in owners]
            and row["native_model_contributors"] == [t["owner"] for t in owners],
            "mapping native contributor mismatch",
        )
    need(read(package / "coverage-summary.json") == closure, "successor scope/denominators")
    contract = read(package / "consumer-input-contract.json")
    need(
        contract["input_mode"] == MODE
        and contract["method_execution"] == "NOT_RUN"
        and contract["consumer_readiness"] == "NOT_IMPLEMENTED",
        "successor claim escalation",
    )
    need(
        "DEPLOYED_DATABASE_AUTHORITY_NOT_ESTABLISHED" in contract["native_condition_gaps"],
        "source promoted to database authority",
    )
    need(
        contract["model_execution"] == "NOT_RUN" and contract["native_equivalence"] == "NOT_ESTABLISHED",
        "unexecuted consumer claim",
    )
    requirements = read(package / "requirement-status.json")
    need(
        requirements["native_obligations"]
        == [
            {
                "id": "G-D02_DATABASE_AUTHORITY",
                "state": "UNKNOWN",
                "reason": "Source declarations cannot establish deployed state",
            }
        ],
        "native requirement claim escalation",
    )
    need(
        {r["id"]: r["state"] for r in requirements["adapted_obligations"]}
        == {
            i: "SATISFIED"
            for i in [
                "SD-CUSTODY",
                "SD-CLOSED-LOGICAL-MODEL-UNIVERSE",
                "SD-DEPENDENCY-CONFIG-BINDING",
                "SD-COLUMNS-AND-KEYS",
                "SD-DECLARED-FK-UNIVERSE",
                "SD-FILE-OWNERSHIP",
                "SD-CARRIER-EXPRESSIVITY",
                "SD-EXACT-DOCUMENTS",
            ]
        },
        "adapted obligation loss",
    )
    losses = {r["id"]: r for r in read(package / "adapter-loss-ledger.json")["losses"]}
    need(
        [
            (losses[k]["numerator"], losses[k]["denominator"])
            for k in ["SOURCE_NOT_DEPLOYED", "FILE_UNITS", "DECLARED_MODEL_CENSUS", "DECLARED_FK"]
        ]
        == [(None, None), (367, 367), (17, 17), (0, 0)],
        "loss accounting changed",
    )
    source_ref = read(package / "transformation-manifest.json")["original_index"]
    need(binding(Path(source_ref["path"])) == {k: source_ref[k] for k in ("bytes", "sha256")}, "original index changed")
    need(
        read(package / "retained-source-structure-reference.json")
        == retained_calls(Path(source_ref["path"]), documents),
        "retained source interface mismatch",
    )
    descriptor = read(package / "dcp-input.json")
    need(
        descriptor["input_mode"] == MODE
        and descriptor["ordered_unit_ids"] == documents
        and descriptor["consumer_readiness"] == "NOT_IMPLEMENTED",
        "DCP descriptor mismatch",
    )
    inventory = read(package / "dcp-evidence-inventory.json")
    need(inventory["physical_deployed_universe"] is None, "unknown deployment universe lost")
    for key in ["source_evidence", "source_integrity", "derivation_rules"]:
        ref = inventory[key]
        need(
            binding(Path(ref["path"])) == {k: ref[k] for k in ("bytes", "sha256")}, "evidence inventory binding changed"
        )
    database = read(package / "database-evidence.json")
    need(database["scope"] == closure, "database sidecar scope")
    need(
        database["deployed_database_authority"] == "NOT_ESTABLISHED"
        and database["native_members"] == evidence["native_members"],
        "database source authority/binding",
    )
    need(database["dependency_bindings"] == read(directory / "DEPENDENCY_BINDINGS.json"), "database dependency binding")
    expected_by_id = {t["candidate_id"]: t for t in evidence["tables"]}
    need(len(database["tables"]) == len(expected_by_id), "database model sidecar membership")
    for t in database["tables"]:
        original = expected_by_id[t["candidate_id"]]
        need(t["table_id"] == table_id(original), "database table identity")
        need(t["candidate_foreign_key_universe"] == original["foreign_key_universe"], "candidate uncertainty lost")
        need(
            t["foreign_key_universe"]["state"] == "KNOWN_EMPTY_IN_DECLARED_XORM_MODEL_BOUNDARY"
            and t["foreign_keys"] == [],
            "incorrect declared-FK refinement",
        )
        need(
            {
                k: v
                for k, v in t.items()
                if k not in {"table_id", "candidate_foreign_key_universe", "foreign_key_universe", "foreign_keys"}
            }
            == {k: v for k, v in original.items() if k != "foreign_key_universe"},
            "database evidence facts altered",
        )
    need(members(package) == before, "package changed during validation")
    return {
        "status": "PASS",
        "input_mode": MODE,
        "tables": 17,
        "columns": 201,
        "explicit_pk_components": 23,
        "composite_pk_tables": 4,
        "declared_fk_count": 0,
        "file_units": 367,
        "model_owner_files": 17,
        "nonowner_files": 350,
        "consumer_readiness": "NOT_IMPLEMENTED",
        "method_execution": "NOT_RUN",
        "members": before,
    }


def re_search_xorm(source: str) -> str | None:
    import re

    m = re.search(r'xorm:("(?:[^"\\]|\\.)*")', source)
    return json.loads(m[1]) if m else None


def publish(directory: Path, staging: Path, destination: Path, receipt_path: Path) -> dict[str, Any]:
    need(not destination.exists(), "refuse overwrite of published output")
    validation = verify(directory, staging)
    need(members(staging) == validation["members"], "publication byte race")
    destination.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staging, destination)
    receipt = {
        "format": "GO_DCP_SOURCE_SUCCESSOR_RECEIPT_V1",
        "published_path": str(destination.resolve()),
        "validation": validation,
    }
    receipt["receipt_id"] = hashlib.sha256(
        json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    save(receipt_path, receipt)
    return receipt
