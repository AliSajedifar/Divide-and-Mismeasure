"""Source-specific V2 logical-schema assembly. Never executes target Go or SQL."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .dcp_check import need
from .dcp_interpret import Project, constant, sql_inventory, sym, walk
from .dcp_v2_policy import MODE, endpoint_index
from .dcp_v2_sql import transition
from .intake import binding, read


def functions(p: Project) -> list[dict[str, Any]]:
    return [
        {
            "file_id": fid,
            "path": p.files[fid]["data"]["path"],
            "name": d["Name"]["Name"],
            "receiver": sym(d["Recv"]["List"][0]["Type"]) if d.get("Recv") else "",
            "node": d,
        }
        for fid, tree in p.trees.items()
        for d in tree["Decls"]
        if d["kind"] == "FuncDecl"
    ]


def locate_sql(p: Project, inventory: list[dict[str, Any]]) -> list[dict[str, Any]]:
    funcs = functions(p)
    result = []
    for s in inventory:
        w = s["evidence"]
        hits = [
            f
            for f in funcs
            if f["file_id"] == w["file_id"] and f["node"]["start"] <= w["start"] <= w["end"] <= f["node"]["end"]
        ]
        need(len(hits) == 1, "DDL outside one named function")
        f = hits[0]
        guards = []
        for node in walk(f["node"], "IfStmt"):
            body = node["Body"]
            if body["start"] <= w["start"] <= w["end"] <= body["end"]:
                cond = p.text(f["file_id"], node["Cond"])
                guards.append(cond)
        result.append(
            {
                **s,
                "function": f["name"],
                "receiver": f["receiver"],
                "function_evidence": p.witness(f["file_id"], f["node"]),
                "guards": guards,
            }
        )
    return result


def convert_orm(t: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": t["table_name"]["value"],
        "name_origin": t["table_name"]["state"],
        "model": t["model"],
        "columns": [
            {
                "name": c["column_name"]["value"],
                "origin": c["column_name"]["state"],
                "source_field": c["field"],
                "tag": c["tag"],
                "declaration": c["type_source"],
                "evidence": [c["evidence"]],
                "embedded_via": c["embedded_via"],
                "mutations": [],
            }
            for c in t["columns"]
        ],
        "primary_key": {
            "names": t["primary_key"]["columns"],
            "origin": t["primary_key"]["state"],
            "evidence": t["primary_key"]["evidence"],
        },
        "foreign_keys": [],
        "ownership": {
            "state": "RESOLVED_DIRECT_OWNERS",
            "owners": [t["owner"]],
            "contributors": t["migration_registrations"],
            "relation": "REGISTERED_AUTHORED_MODEL_DECLARATION",
        },
        "declarations": [t["owner"]],
        "indexes": [],
    }


def declaration_census(p: Project) -> list[dict[str, Any]]:
    return [
        {"name": n["Name"]["Name"], "type": sym(n["Type"]), "evidence": p.witness(fid, n), "package": p.package(fid)}
        for fid, tree in p.trees.items()
        for n in walk(tree, "TypeSpec")
        if n["Type"]["kind"] == "StructType"
    ]


def orm_schema(p: Project) -> tuple[dict[str, Any], dict[str, Any]]:
    raw = p.orm("gorm")
    by_model = {t["model"]: t for t in raw}
    sql = locate_sql(p, sql_inventory(p))
    funcs = functions(p)
    trace = []
    registration = [c for c in p.controls if c["kind"] == "AutoMigrate"]
    if p.subject == "hammond":
        need(
            len(registration) == 1 and registration[0]["evidence"]["source_path"] == "server/db/db.go",
            "Hammond registration boundary changed",
        )
        selected = [t for t in raw if t["migration_registrations"]]
        need(len(selected) == 11, "Hammond explicit root census")
        configs = [
            c for c in p.controls if c["kind"] == "ORM_CONFIG" and c["evidence"]["source_path"] == "server/db/db.go"
        ]
        need(
            len(configs) == 1 and configs[0]["fields"] == {"DisableForeignKeyConstraintWhenMigrating": True},
            "Hammond default initializer config",
        )
        need(not sql, "Unaccounted Hammond schema SQL")
        closure = {t["model"] for t in selected}
        joins = {r["join_table"] for t in selected for r in t["relationships"] if r["kind"] == "MANY_TO_MANY"}
        need(joins <= {t["table_name"]["value"] for t in selected}, "Implicit join outside model roots")
        need(
            all(r["target_model"] in closure for t in selected for r in t["relationships"]),
            "Unaccounted transitive GORM model",
        )
        tables = {t["table_name"]["value"]: convert_orm(t) for t in selected}
        trace = [
            {
                "phase": "DEFAULT_MAIN_INIT",
                "witness": configs[0]["evidence"],
                "rule": "Main uses Init SQLite; both GORM CreateTable/AutoMigrate constraint branches honor DisableForeignKeyConstraintWhenMigrating.",
            },
            {
                "phase": "REGISTERED_MODEL_CLOSURE",
                "models": sorted(closure),
                "join_tables": sorted(joins),
                "rule": "All association targets and synthesized joins resolve within explicit root model names. Later explicit join model registrations replace earlier anonymous join entries in ReorderModels valuesMap; SetupJoinTable follows AutoMigrate and does not issue DDL.",
            },
            {
                "phase": "POST_MODEL_MIGRATIONS",
                "rule": "RunMigrations has only two UPDATE data statements; no schema DDL.",
            },
        ]
    else:
        need(len(registration) == 3, "Subtrackr registration sites changed")
        need(
            {t["model"] for t in raw}
            == {"Tag", "Category", "Settings", "APIKey", "Subscription", "ExchangeRate", "DateMigrationLog"},
            "Subtrackr models changed",
        )
        tables = {
            t["table_name"]["value"]: convert_orm(t)
            for t in raw
            if t["model"] not in {"Subscription", "DateMigrationLog"}
        }
        migration = next(
            f for f in funcs if f["path"] == "internal/database/migrations.go" and f["name"] == "RunMigrations"
        )
        arrays = [
            n
            for n in walk(migration["node"], "CompositeLit")
            if n.get("Elts") and all(e["kind"] == "Ident" and e["Name"].startswith("migrate") for e in n["Elts"])
        ]
        need(len(arrays) == 1, "Subtrackr ordered migration array")
        order = [e["Name"] for e in arrays[0]["Elts"]]
        selected_sql = []
        for name in order:
            events = sorted([s for s in sql if s["function"] == name], key=lambda s: s["evidence"]["start"])
            for event in events:
                need(
                    event["sql"] is not None and event["interpretation"] != "UNSUPPORTED_SQL_FORM",
                    "Subtrackr unresolved selected DDL",
                )
                selected_sql.append(event)
                trace.append(
                    {
                        "phase": "PRE_SUBSCRIPTION_MIGRATION",
                        "function": name,
                        "evidence": event["evidence"],
                        "sql": event["sql"],
                        "outcomes": transition(tables, event, tolerate_absent=True),
                        "error_policy": "Source catches/logs ALTER failure; subscriptions does not yet exist in the selected fresh path.",
                    }
                )
        t = convert_orm(by_model["Subscription"])
        tables[t["name"]] = t
        association = next(r for r in by_model["Subscription"]["relationships"] if r["field"] == "Category")
        need(association["explicit_foreign_key_fields"] == "CategoryID", "Subtrackr category relation tag")
        default_actions = {
            k: {"value": None, "state": "NOT_SPECIFIED_IN_DECLARATION"} for k in ["on_delete", "on_update"]
        }
        t["foreign_keys"].append(
            {
                "local_columns": ["category_id"],
                "target_table": "categories",
                "target_columns": ["id"],
                "origin": "FRAMEWORK_DERIVED",
                "actions": copy.deepcopy(default_actions),
                "symbol": "fk_subscriptions_category",
                "evidence": [association["evidence"]],
                "declaration_occurrences": [
                    {"evidence": association["evidence"], "disposition": "EFFECTIVE_FRAMEWORK_CONSTRAINT"}
                ],
            }
        )
        rel = next(r for r in by_model["Subscription"]["relationships"] if r["field"] == "Tags")
        need(rel["join_table"] == "subscription_tags", "Subtrackr join tag")
        join = {
            "name": "subscription_tags",
            "name_origin": "EXPLICIT_ASSOCIATION_TAG",
            "columns": [
                {
                    "name": n,
                    "origin": "FRAMEWORK_DERIVED",
                    "declaration": "GORM many2many owner/target primary field projection",
                    "evidence": [rel["evidence"]],
                    "mutations": [],
                }
                for n in ["subscription_id", "tag_id"]
            ],
            "primary_key": {
                "names": ["subscription_id", "tag_id"],
                "origin": "FRAMEWORK_DERIVED",
                "evidence": [rel["evidence"]],
            },
            "foreign_keys": [],
            "ownership": {
                "state": "NO_EXCLUSIVE_AUTHORED_OWNER",
                "owners": [],
                "contributors": [
                    rel["evidence"],
                    by_model["Tag"]["owner"],
                    p.witness(migration["file_id"], migration["node"]),
                ],
                "relation": "SYNTHESIZED_MANY_TO_MANY_WITH_NO_NAMED_MODEL",
            },
            "declarations": [rel["evidence"]],
            "indexes": [],
        }
        for column, target, model in [("subscription_id", "subscriptions", "Subscription"), ("tag_id", "tags", "Tag")]:
            join["foreign_keys"].append(
                {
                    "local_columns": [column],
                    "target_table": target,
                    "target_columns": ["id"],
                    "origin": "FRAMEWORK_DERIVED",
                    "actions": copy.deepcopy(default_actions),
                    "symbol": "fk_subscription_tags_" + ("subscription" if model == "Subscription" else "tag"),
                    "evidence": [rel["evidence"], by_model[model]["owner"]],
                    "declaration_occurrences": [
                        {"evidence": rel["evidence"], "disposition": "EFFECTIVE_FRAMEWORK_CONSTRAINT"}
                    ],
                }
            )
        tables[join["name"]] = join
        trace.append(
            {
                "phase": "AUTO_MIGRATE_SUBSCRIPTION_AND_JOIN",
                "rule": "Bound GORM ParseConstraint and buildMany2ManyRelation; default migration flags false. The fresh join exists before the explicit IF NOT EXISTS statement. No constraint tag specifies actions.",
                "association_evidence": [association["evidence"], rel["evidence"]],
            }
        )
        post = [s for s in sql if s["function"] == "RunMigrations"]
        need(len(post) == 1 and len(selected_sql) + len(post) == len(sql), "Subtrackr SQL boundary census")
        for event in post:
            trace.append(
                {
                    "phase": "POST_AUTO_MIGRATE_JOIN_CREATE",
                    "evidence": event["evidence"],
                    "sql": event["sql"],
                    "outcomes": transition(tables, event),
                    "rule": "Explicit CASCADE variant retained but its IF NOT EXISTS CREATE is a no-op on the freshly synthesized GORM join.",
                }
            )
        audit = convert_orm(by_model["DateMigrationLog"])
        tables[audit["name"]] = audit
        trace.append(
            {
                "phase": "DATE_AUDIT_TOOL_SCHEMA_PREFIX",
                "evidence": by_model["DateMigrationLog"]["migration_registrations"],
                "rule": "The selected cmd/migrate-dates prefix invokes shared migrations before the explicit DateMigrationLog registration. Its file remains non-admitted.",
            }
        )
    return tables, {
        "orm_candidates": raw,
        "named_struct_census": declaration_census(p),
        "controls": p.controls,
        "sql_statements": sql,
        "transition_trace": trace,
        "candidate_accounting": [
            {
                "model": t["model"],
                "table": t["table_name"]["value"],
                "selected": t["table_name"]["value"] in tables,
                "reason": "IN_SELECTED_REGISTRATION_CLOSURE"
                if t["table_name"]["value"] in tables
                else "UNREGISTERED_AND_NOT_TRANSITIVELY_REACHED",
                "evidence": t["owner"],
            }
            for t in raw
        ],
    }


def ent_schema(p: Project) -> tuple[dict[str, Any], dict[str, Any]]:
    raw, authored = p.ent()
    tables = {}
    owners = []
    for fid, spec in p.types:
        if "/ent/schema/" not in p.files[fid]["data"]["path"] or not any(
            not f["Names"] and sym(f["Type"]) == "ent.Schema" for f in spec["Type"]["Fields"]["List"]
        ):
            continue
        model = spec["Name"]["Name"]
        package = model.lower()
        gf = next(f for f in p.files.values() if f["data"]["path"].endswith(f"/ent/{package}/{package}.go"))
        literal = p.constants[p.package(gf["id"])]["Table"]
        name = constant(literal)
        owners.append(
            {
                "model": model,
                "table": name,
                "owner": p.witness(fid, spec),
                "table_constant": p.witness(gf["id"], literal),
            }
        )
    need(len(owners) == 18 and len(raw) == 19, "Ent registry/owner boundary changed")
    for t in raw:
        name = t["table_name"]["value"]
        matches = [o for o in owners if o["table"] == name]
        contributor = [
            a["evidence"]
            for a in authored
            if a["role"] == "Edges"
            and (
                (a["receiver"] == "Tag" and 'edge.To("entities"' in a["source"])
                or (a["receiver"] == "Entity" and '"tags"' in a["source"])
            )
        ]
        need(
            len(matches) == 1 or (name == "tag_entities" and not matches and contributor),
            "Ent ownerless construction proof",
        )
        table = {
            "name": name,
            "name_origin": "EXPLICIT_GENERATED_SOURCE",
            "columns": [
                {
                    "name": c["name"],
                    "origin": "EXPLICIT_GENERATED_SOURCE",
                    "declaration": c["declaration"],
                    "evidence": [c["evidence"]],
                    "mutations": [],
                }
                for c in t["columns"]
            ],
            "primary_key": {
                "names": t["primary_key"]["columns"],
                "origin": "EXPLICIT_GENERATED_SOURCE",
                "evidence": [t["owner"]],
            },
            "foreign_keys": [],
            "ownership": {
                "state": "RESOLVED_DIRECT_OWNERS" if matches else "NO_EXCLUSIVE_AUTHORED_OWNER",
                "owners": [m["owner"] for m in matches],
                "contributors": [m["table_constant"] for m in matches] if matches else contributor,
                "relation": "AUTHORED_ENT_SCHEMA_TYPE"
                if matches
                else "SYNTHESIZED_ENT_EDGE_JOIN_WITH_COMPLETE_NAMED_SCHEMA_CENSUS",
            },
            "declarations": [t["owner"]],
            "indexes": [],
        }
        for f in t["foreign_keys"]:
            w = f["evidence"]
            text = p.sources[w["file_id"]][w["start"] : w["end"]].decode()
            act = {}
            for field in ["OnDelete", "OnUpdate"]:
                m = re.search(r"\b" + field + r":\s*schema\.(\w+)", text)
                act["on_" + field[2:].lower()] = {
                    "value": m[1] if m else None,
                    "state": "EXPLICIT_GENERATED_SOURCE" if m else "NOT_SPECIFIED_IN_DECLARATION",
                }
            table["foreign_keys"].append(
                {
                    "local_columns": [c["name"] for c in f["columns"]],
                    "target_table": f["ref_table"],
                    "target_columns": [c["name"] for c in f["ref_columns"]],
                    "origin": "EXPLICIT_GENERATED_SOURCE",
                    "actions": act,
                    "symbol": f["symbol"],
                    "evidence": [w, f["ref_assignment"]],
                    "declaration_occurrences": [
                        {"evidence": w, "disposition": "EFFECTIVE_GENERATED_REGISTRY_CONSTRAINT"}
                    ],
                }
            )
        tables[name] = table
    return tables, {
        "generated_candidates": raw,
        "authored_ent_declarations": authored,
        "named_owner_census": owners,
        "named_struct_census": declaration_census(p),
        "controls": p.controls,
        "sql_statements": [],
        "transition_trace": [],
        "candidate_accounting": [
            {
                "table": t["name"],
                "selected": True,
                "reason": "CURRENT_ENT_TABLES_REGISTRY_ENTRY",
                "evidence": t["declarations"][0],
            }
            for t in tables.values()
        ],
        "migration_scope": "All historical migration declarations and inventory-only SQL/template bytes are outside CURRENT_ENT_LOGICAL_REGISTRY_V1. No template regeneration is claimed.",
    }


def seatsurfing_schema(p: Project) -> tuple[dict[str, Any], dict[str, Any]]:
    funcs = functions(p)
    sql = locate_sql(p, sql_inventory(p))
    run = next(f for f in funcs if f["path"] == "server/repository/db-updates.go" and f["name"] == "RunDBSchemaUpdates")
    arrays = [n for n in walk(run["node"], "CompositeLit") if sym(n["Type"]) == "[]Repository"]
    need(len(arrays) == 1, "Repository initializer list")
    roots = [sym(n["Fun"]) for n in arrays[0]["Elts"]]
    need(len(roots) == 23 and len(set(roots)) == 23, "repository factory census")
    targets = [n for n in walk(run["node"], "AssignStmt") if any(sym(a) == "targetVersion" for a in n["Lhs"])]
    need(len(targets) == 1 and constant(targets[0]["Rhs"][0]) == 56, "target version changed")
    factory_order = list(dict.fromkeys(["GetSettingsRepository", *roots]))
    stages = []
    for name in factory_order:
        f = next(
            f for f in funcs if f["path"].startswith("server/repository/") and f["name"] == name and not f["receiver"]
        )
        results = f["node"]["Type"]["Results"]["List"]
        need(len(results) == 1, "factory result type")
        stages.append(("FACTORY", f))
    for name in roots:
        f = next(
            f for f in funcs if f["path"].startswith("server/repository/") and f["name"] == name and not f["receiver"]
        )
        receiver = sym(f["node"]["Type"]["Results"]["List"][0]["Type"])
        upgrade = next(
            f
            for f in funcs
            if f["path"].startswith("server/repository/")
            and f["receiver"] == receiver
            and f["name"] == "RunSchemaUpgrade"
        )
        stages.append(("VERSION0_UPGRADE", upgrade))
    stages.append(("GLOBAL_POST_UPGRADE", run))
    tables = {}
    trace = []
    used = set()
    for phase, func in stages:
        events = sorted(
            [
                s
                for s in sql
                if s["evidence"]["file_id"] == func["file_id"]
                and s["function"] == func["name"]
                and s["receiver"] == func["receiver"]
            ],
            key=lambda s: s["evidence"]["start"],
        )
        for event in events:
            for guard in event["guards"]:
                match = re.fullmatch(r"curVersion\s*<\s*(\d+)", guard)
                need(match is not None and 0 < int(match[1]) <= 56, "non-static selected DDL guard: " + guard)
            need(
                event["sql"] is not None and event["interpretation"] != "UNSUPPORTED_SQL_FORM",
                "unresolved required host DDL",
            )
            used.add((event["evidence"]["file_id"], event["evidence"]["start"], event["evidence"]["end"]))
            trace.append(
                {
                    "phase": phase,
                    "function": func["name"],
                    "receiver": func["receiver"],
                    "evidence": event["evidence"],
                    "guards": event["guards"],
                    "sql": event["sql"],
                    "outcomes": transition(tables, event),
                }
            )
    excluded = [s for s in sql if (s["evidence"]["file_id"], s["evidence"]["start"], s["evidence"]["end"]) not in used]
    need(
        len(excluded) == 1
        and excluded[0]["evidence"]["source_path"] == "server/testutil/testutil.go"
        and excluded[0]["function"] == "DropTestDB",
        "unaccounted schema declaration",
    )
    calls = [
        {"path": f["path"], "function": f["name"], "evidence": p.witness(f["file_id"], call)}
        for f in funcs
        for call in walk(f["node"], "CallExpr")
        if sym(call["Fun"]).split(".")[-1] == "DropTestDB"
    ]
    need(
        all(
            p.files[c["evidence"]["file_id"]]["data"]["role"] == "TEST" or c["path"].startswith("server/testutil/")
            for c in calls
        ),
        "test drop reachable outside test helper census",
    )
    return tables, {
        "sql_statements": sql,
        "named_struct_census": declaration_census(p),
        "transition_trace": trace,
        "repository_factory_order": roots,
        "repository_registry_evidence": p.witness(run["file_id"], arrays[0]),
        "target_version_evidence": p.witness(run["file_id"], targets[0]),
        "literal_method_bindings": p.literal_method_bindings,
        "excluded_sql": [
            {"statement": s, "reason": "DYNAMIC_TEST_HELPER_OUTSIDE_HOST_INITIALIZATION", "call_sites": calls}
            for s in excluded
        ],
        "candidate_accounting": [
            {
                "expression": i,
                "selected": (s["evidence"]["file_id"], s["evidence"]["start"], s["evidence"]["end"]) in used,
                "source_path": s["evidence"]["source_path"],
                "function": s["function"],
                "evidence": s["evidence"],
            }
            for i, s in enumerate(sql)
        ],
    }


def finalize(
    subject: str, scope: dict[str, Any], tables: dict[str, Any], observations: dict[str, Any], p: Project
) -> dict[str, Any]:
    def ident(kind, *parts):
        return (
            "go-dcp-v2-"
            + kind
            + ":"
            + hashlib.sha256("\n".join([MODE, subject, scope["scope_id"], *parts]).encode()).hexdigest()
        )

    ordered = sorted(tables)
    for name in ordered:
        t = tables[name]
        t["table_id"] = ident("table", name)
        t["scope"] = scope["scope_id"]
        for c in t["columns"]:
            c["column_id"] = ident("column", name, c["name"])
        cols = {c["name"]: c for c in t["columns"]}
        need(len(cols) == len(t["columns"]), "duplicate effective column")
        need(t["primary_key"]["names"] is not None, "unknown required primary key")
        t["primary_key"]["column_ids"] = [cols[n]["column_id"] for n in t["primary_key"]["names"]]
        t["primary_key"]["key_id"] = (
            ident("key", name, "PRIMARY_KEY", *t["primary_key"]["names"]) if t["primary_key"]["names"] else None
        )
    relationships = []
    for name in ordered:
        t = tables[name]
        for f in t.pop("foreign_keys"):
            need(f["target_table"] in tables and f["target_columns"] is not None, "unresolved FK endpoint")
            target = tables[f["target_table"]]
            src = {c["name"]: c["column_id"] for c in t["columns"]}
            dst = {c["name"]: c["column_id"] for c in target["columns"]}
            relation = {
                **f,
                "source_table_id": t["table_id"],
                "source_column_ids": [src[n] for n in f["local_columns"]],
                "target_table_id": target["table_id"],
                "target_column_ids": [dst[n] for n in f["target_columns"]],
                "target_key": {"kind": "PRIMARY_KEY", "key_id": target["primary_key"]["key_id"]},
                "scope": scope["scope_id"],
            }
            identity = json.dumps(
                {
                    k: relation[k]
                    for k in [
                        "source_table_id",
                        "source_column_ids",
                        "target_table_id",
                        "target_column_ids",
                        "actions",
                        "scope",
                    ]
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            relation["relationship_id"] = ident("relationship", identity)
            relationships.append(relation)
    table_list = [tables[n] for n in ordered]
    endpoint_index(table_list, relationships)
    units = []
    for fid, f in p.files.items():
        if not p.admitted(fid):
            continue
        owned = [t["table_id"] for t in table_list if any(w["file_id"] == fid for w in t["ownership"]["owners"])]
        units.append(
            {
                "unit_id": fid,
                "path": f["data"]["path"],
                "state": "RESOLVED_DIRECT_OWNERS" if owned else "NO_DIRECT_OWNER",
                "table_ids": owned,
                "relation": "COMPLETE_SELECTED_SCHEMA_DIRECT_OWNERSHIP",
                "persistence_use": "NOT_INFERRED_FROM_OWNERSHIP_ABSENCE",
            }
        )
    admitted = {u["unit_id"] for u in units}
    need(
        all(w["file_id"] in admitted for t in table_list for w in t["ownership"]["owners"]),
        "generated or excluded owner admitted",
    )
    return {
        "format": MODE,
        "subject": subject,
        "scope": scope,
        "tables": table_list,
        "relationships": relationships,
        "ownership": units,
        "observations": observations,
        "populations": {
            "tables": len(table_list),
            "columns": sum(len(t["columns"]) for t in table_list),
            "pk_components": sum(len(t["primary_key"]["names"]) for t in table_list),
            "effective_fks": len(relationships),
            "effective_fk_declaration_occurrences": sum(len(r["declaration_occurrences"]) for r in relationships),
            "file_units": len(units),
            "zero_owner_files": sum(not u["table_ids"] for u in units),
            "single_owner_files": sum(len(u["table_ids"]) == 1 for u in units),
            "multiple_owner_files": sum(len(u["table_ids"]) > 1 for u in units),
            "ownerless_tables": sum(not t["ownership"]["owners"] for t in table_list),
            "actual_label_conflicts": None,
            "label_conflict_state": "NOT_EXECUTED",
        },
        "source_authority": "CLOSED_SELECTED_SOURCE_DECLARATIONS_ONLY",
        "deployed_database_authority": "UNKNOWN",
        "native_equivalence": "NOT_ESTABLISHED",
        "mandatory_schema_unknowns": [],
        "method_execution": "NOT_RUN",
        "consumer_bridge": "NOT_IMPLEMENTED",
    }


def assemble(directory: Path, decisions: Path) -> dict[str, Any]:
    from .dcp_v2_dependencies import framework_bindings

    p = Project(directory)
    scope = read(decisions)["subjects"][p.subject]
    if p.subject in {"hammond", "subtrackr"}:
        tables, observations = orm_schema(p)
    elif p.subject == "homebox":
        tables, observations = ent_schema(p)
    elif p.subject == "seatsurfing":
        tables, observations = seatsurfing_schema(p)
    else:
        raise ValueError("Only the four missing subjects are authorized here")
    result = finalize(p.subject, scope, tables, observations, p)
    result["dependencies"] = {
        "decisions": {"path": str(decisions.resolve()), **binding(decisions)},
        "catalog": {
            "path": str((directory / "catalog-compact.json").resolve()),
            **binding(directory / "catalog-compact.json"),
        },
        "syntax": {"path": str((directory / "syntax.jsonl").resolve()), **binding(directory / "syntax.jsonl")},
        "native_members": p.catalog["native_members"],
        "native_directory": p.catalog["native_directory"],
    }
    result["dependencies"]["framework"] = framework_bindings(directory)
    result["dependencies"]["original_observations"] = {
        "path": str((directory / "candidates/source-evidence.json").resolve()),
        **binding(directory / "candidates/source-evidence.json"),
    }
    return result
