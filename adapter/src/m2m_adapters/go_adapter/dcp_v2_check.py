"""Independent source reconstruction for the four V2 packages.

Never imports the V2 assembler or SQL transition writer. Neutral native records,
Go ASTs, string decoding and SQL lexing may be shared; schema state is rebuilt.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, cast

from .dcp_check import ADMITTED_FILES, GORM_MODELS, native_tags, need, nodes
from .dcp_interpret import Project, sym
from .dcp_sqlcheck import alter_changes, create_tables, tokenize, verify_sql
from .dcp_v2_policy import MODE, endpoint_index
from .intake import binding, read

HAMMOND_ROOTS = [
    "Attachment",
    "QuickEntry",
    "User",
    "Vehicle",
    "UserVehicle",
    "VehicleAttachment",
    "Fillup",
    "Expense",
    "Setting",
    "JobLock",
    "Migration",
]
SUB_MIGRATIONS = [
    "migrateCategoriesToDynamic",
    "migrateCurrencyFields",
    "migrateDateCalculationVersioning",
    "migrateSubscriptionIcons",
    "migrateReminderTracking",
    "migrateCancellationReminderTracking",
    "migrateScheduleInterval",
    "migrateReminderEnabled",
    "migrateAutopay",
    "migrateSubscriptionLabel",
    "migrateShareCount",
    "migrateReminderWindows",
    "migrateCancellationNoticeDays",
]
SEAT_FACTORIES = [
    "GetAuthProviderRepository",
    "GetAuthStateRepository",
    "GetAuthAttemptRepository",
    "GetBookingRepository",
    "GetBuddyRepository",
    "GetGroupRepository",
    "GetLocationRepository",
    "GetOrganizationRepository",
    "GetSpaceRepository",
    "GetUserRepository",
    "GetUserPreferencesRepository",
    "GetSettingsRepository",
    "GetRecurringBookingRepository",
    "GetRefreshTokenRepository",
    "GetSpaceAttributeRepository",
    "GetSpaceAttributeValueRepository",
    "GetMailLogRepository",
    "GetSessionRepository",
    "GetPasskeyRepository",
    "GetLocationFloorPlanRepository",
    "GetAuthProviderMappingRepository",
    "GetUserRoleRepository",
    "GetRoleRepository",
]


class SourceExpectation(dict[str, Any]):
    """Source-derived schema plus mode-specific ordered evidence obligations."""

    def __init__(self, tables: dict[str, Any], transitions: list[dict[str, Any]] | None = None):
        super().__init__(tables)
        self.transitions = transitions


def signature(p: Project) -> list[dict[str, Any]]:
    return [
        {
            "fid": fid,
            "path": p.files[fid]["data"]["path"],
            "name": d["Name"]["Name"],
            "recv": sym(d["Recv"]["List"][0]["Type"]) if d.get("Recv") else "",
            "ast": d,
        }
        for fid, tree in p.trees.items()
        for d in tree["Decls"]
        if d["kind"] == "FuncDecl"
    ]


def anchor(w):
    return (w["file_id"], w["start"], w["end"])


def expected_orm(p: Project) -> dict[str, Any]:
    decls = {d["id"]: d for d in p.catalog["declarations"]}
    tags = native_tags(p.catalog)
    children = defaultdict(list)
    for d in decls.values():
        if d["data"]["kind"] == "FIELD":
            children[d["data"]["owner"]["id"]].append(d)
    for key in children:
        children[key].sort(key=lambda d: d["data"]["span"]["start"])
    base = next(
        (
            d
            for d in decls.values()
            if d["data"]["kind"] == "DEFINED_TYPE"
            and d["data"].get("name") == "Base"
            and d["data"]["type_text"].startswith("struct")
        ),
        None,
    )
    out = {}
    for model, table in GORM_MODELS[p.subject].items():
        candidates = [
            d
            for d in decls.values()
            if d["data"]["kind"] == "DEFINED_TYPE"
            and d["data"].get("name") == model
            and d["data"]["type_text"].startswith("struct")
        ]
        need(len(candidates) == 1, "native ORM root uniqueness")
        owner = candidates[0]
        fields = []
        for f in children[owner["id"]]:
            fields.extend(children[base["id"]] if base and f["data"].get("name") == "Base" else [f])
        columns = []
        pks = []
        relations = []
        for f in fields:
            d = f["data"]
            n = d.get("name", "")
            tag = tags.get(f["id"], {}).get("gorm", "")
            if not n[:1].isupper() or tag == "-":
                continue
            target = d["type_text"].lstrip("[]*").split(".")[-1]
            if target in GORM_MODELS[p.subject]:
                relations.append({"field": n, "target": target, "type": d["type_text"], "tag": tag, "native": f})
                continue
            col = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", n)
            col = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", col).lower()
            custom = re.search(r"(?:^|;)column:([^;]+)", tag)
            if custom:
                col = custom[1]
            columns.append(
                {
                    "name": col,
                    "origin": "EXPLICIT_SOURCE" if custom else "FRAMEWORK_DERIVED",
                    "source_field": n,
                    "tag": tag,
                    "native": f,
                    "declaration": d["type_text"],
                }
            )
            if re.search(r"(?:^|;)(?:primaryKey|primary_key)(?:;|$)", tag):
                pks.append(col)
        out[table] = {
            "name": table,
            "name_origin": "FRAMEWORK_DERIVED",
            "model": model,
            "columns": columns,
            "pk": pks or ["id"],
            "pk_origin": "EXPLICIT_SOURCE" if pks else "FRAMEWORK_DERIVED",
            "owners": [owner["data"]["file"]["id"]],
            "owner_state": "RESOLVED_DIRECT_OWNERS",
            "owner_native_ids": [owner["id"]],
            "fks": [],
            "relations": relations,
        }
    return out


def sql_actions(tokens: list[str]) -> dict[str, Any]:
    result = {}
    up = [t.upper() for t in tokens]
    for which in ["DELETE", "UPDATE"]:
        found = None
        for i in range(len(up) - 2):
            if up[i : i + 2] == ["ON", which]:
                found = " ".join(up[i + 2 : i + 4]) if up[i + 2] in {"NO", "SET"} else up[i + 2]
        result["on_" + which.lower()] = {
            "value": found,
            "state": "EXPLICIT_SOURCE" if found else "NOT_SPECIFIED_IN_DECLARATION",
        }
    return result


def clauses(tokens: list[str]) -> list[list[str]]:
    rows = []
    row = []
    depth = 0
    for tok in [*tokens, ","]:
        if tok == "(":
            depth += 1
        if tok == ")":
            depth -= 1
        if tok == "," and depth == 0:
            rows.append(row)
            row = []
        else:
            row.append(tok)
    return rows


def independent_create(sql: str, event: dict[str, Any]) -> dict[str, Any] | None:
    parsed = create_tables(sql)
    if not parsed:
        return None
    need(len(parsed) == 1, "selected SQL has one CREATE")
    t = parsed[0]
    tokens = tokenize(sql)
    a = tokens.index("(")
    depth = 0
    end = None
    for i in range(a, len(tokens)):
        depth += int(tokens[i] == "(") - int(tokens[i] == ")")
        if depth == 0:
            end = i
            break
    columns = []
    relationships = []
    variant = {
        "name": t["name"],
        "columns": [],
        "primary_key": t["primary_key"],
        "foreign_keys": [],
        "other_constraints": [],
    }
    for clause in clauses(tokens[a + 1 : end]):
        original_clause = clause
        up = [v.upper() for v in clause]
        if up[:1] == ["CONSTRAINT"]:
            clause = clause[2:]
            up = up[2:]
        if up[0] not in {"PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "EXCLUDE"}:
            variant["columns"].append({"name": clause[0].strip('"`'), "declaration": clause[1:]})
            columns.append(
                {
                    "name": clause[0].strip('"`'),
                    "origin": "EXPLICIT_SOURCE",
                    "declaration_tokens": clause[1:],
                    "evidence_anchor": anchor(event["evidence"]),
                    "mutations": [],
                }
            )
        if "REFERENCES" in up:
            r = up.index("REFERENCES")
            target = clause[r + 1].strip('"`')
            if up[:2] == ["FOREIGN", "KEY"]:
                stop = clause.index(")")
                local = [v.strip('"`') for v in clause[3:stop] if v != ","]
            else:
                local = [clause[0].strip('"`')]
            need(r + 2 < len(clause) and clause[r + 2] == "(", "required SQL target columns omitted")
            stop = clause.index(")", r + 2)
            remote = [v.strip('"`') for v in clause[r + 3 : stop] if v != ","]
            relationships.append(
                {
                    "local_columns": local,
                    "target_table": target,
                    "target_columns": remote,
                    "actions": sql_actions(clause),
                    "origin": "EXPLICIT_SOURCE",
                    "symbol": None,
                    "occurrences": 1,
                    "occurrence_evidence": [
                        {"evidence": event["evidence"], "disposition": "EFFECTIVE_CREATE_CONSTRAINT"}
                    ],
                    "evidence": [event["evidence"]],
                }
            )
            variant["foreign_keys"].append(
                {
                    "columns": local,
                    "ref_table": target,
                    "ref_columns": remote,
                    "target_column_state": "EXPLICIT_SOURCE",
                    "clause": original_clause,
                }
            )
        if up[0] in {"UNIQUE", "CHECK", "EXCLUDE"}:
            variant["other_constraints"].append(original_clause)
    need([c["name"] for c in columns] == t["columns"], "independent CREATE column census")
    need(
        [(f["local_columns"], f["target_table"], f["target_columns"]) for f in relationships] == t["foreign_keys"],
        "independent CREATE FK census",
    )
    return {
        "name": t["name"],
        "name_origin": "EXPLICIT_SOURCE",
        "columns": columns,
        "pk": t["primary_key"],
        "pk_origin": "EXPLICIT_SOURCE" if t["primary_key"] else "KNOWN_ABSENT_IN_DECLARATION",
        "owners": [event["evidence"]["file_id"]],
        "owner_state": "RESOLVED_DIRECT_OWNERS",
        "fks": relationships,
        "indexes": {},
        "declared_variant": variant,
    }


def independent_apply(
    tables: dict[str, Any], event: dict[str, Any], missing_allowed: bool = False
) -> list[dict[str, Any]]:
    sql = event["sql"]
    created = independent_create(sql, event)
    out = []
    if created:
        name = created["name"]
        if name not in tables:
            tables[name] = created
            return [{"operation": "CREATE_TABLE", "table": name, "outcome": "APPLIED"}]
        need("IF NOT EXISTS" in sql.upper(), "unconditional duplicate CREATE")
        for f in created["fks"]:
            for existing in tables[name]["fks"]:
                if all(f[k] == existing[k] for k in ["local_columns", "target_table", "target_columns", "actions"]):
                    existing["occurrences"] += 1
                    existing["occurrence_evidence"].append(
                        {"evidence": event["evidence"], "disposition": "NOOP_ALREADY_EXISTS_SAME_DECLARATION"}
                    )
        return [
            {
                "operation": "CREATE_TABLE",
                "table": name,
                "outcome": "NOOP_ALREADY_EXISTS",
                "declared_variant": created["declared_variant"],
            }
        ]
    alterations = alter_changes(sql)
    if alterations:
        tokens = tokenize(sql)
        start = 2
        if tokens[start : start + 2] == ["IF", "EXISTS"]:
            start += 2
        tail = clauses([t for t in tokens[start + 1 :] if t != ";"])
        need(len(tail) == len(alterations), "ALTER clause count")
        for (table, op, kind, name), fragment in zip(alterations, tail, strict=True):
            j = next(i for i, v in enumerate(fragment) if v.strip('"`') == name)
            change = {
                "table": table,
                "operation": op,
                "object_kind": kind,
                "name": name,
                "details": fragment[j + 1 :],
                "declaration": fragment,
            }
            outcome = "APPLIED"
            if table not in tables:
                need(missing_allowed, "independent ALTER missing table")
                out.append({"operation": "ALTER", "change": change, "outcome": "TABLE_ABSENT_ERROR_CAUGHT_BY_SOURCE"})
                continue
            t = tables[table]
            cols = {c["name"]: c for c in t["columns"]}
            up = [v.upper() for v in fragment]
            if op == "ADD" and kind in {"COLUMN", "UNSPECIFIED"}:
                if name not in cols:
                    j = next(i for i, v in enumerate(fragment) if v.strip('"`') == name)
                    t["columns"].append(
                        {
                            "name": name,
                            "origin": "EXPLICIT_SOURCE_TRANSITION",
                            "declaration_tokens": fragment[j + 1 :],
                            "evidence_anchor": anchor(event["evidence"]),
                            "mutations": [],
                        }
                    )
                else:
                    need(up[2:5] == ["IF", "NOT", "EXISTS"], "independent duplicate column without guard")
                    outcome = "NOOP_COLUMN_ALREADY_EXISTS"
            elif op == "DROP" and kind == "COLUMN":
                need(name not in t["pk"], "unexpected PK column drop")
                if name not in cols:
                    need(up[2:4] == ["IF", "EXISTS"], "independent DROP missing column without guard")
                    outcome = "NOOP_COLUMN_ABSENT"
                t["columns"] = [c for c in t["columns"] if c["name"] != name]
            elif op == "DROP" and kind == "CONSTRAINT":
                need(
                    (table, name) == ("organizations_domains", "organizations_domains_pkey"),
                    "unexpected named key transition",
                )
                t["pk"] = []
                t["pk_origin"] = "KNOWN_ABSENT_AFTER_SOURCE_TRANSITION"
            elif op == "ALTER" and kind == "COLUMN":
                need(name in cols, "independent ALTER unknown column")
                j = next(i for i, v in enumerate(fragment) if v.strip('"`') == name)
                cols[name].setdefault("mutations", []).append(
                    {"tokens": fragment[j + 1 :], "anchor": anchor(event["evidence"])}
                )
            else:
                raise ValueError("unsupported independent transition")
            out.append({"operation": "ALTER", "change": change, "outcome": outcome})
        return out
    tokens = tokenize(sql)
    up = [v.upper() for v in tokens]
    if up[:2] == ["DROP", "TABLE"]:
        name = tokens[4] if up[2:4] == ["IF", "EXISTS"] else tokens[2]
        exists = name in tables
        need(exists or up[2:4] == ["IF", "EXISTS"], "independent DROP missing table without guard")
        tables.pop(name, None)
        return [{"operation": "DROP_TABLE", "table": name, "outcome": "APPLIED" if exists else "NOOP_TABLE_ABSENT"}]
    if up[:2] in (["CREATE", "INDEX"], ["CREATE", "UNIQUE"]):
        i = up.index("INDEX") + 1
        if up[i : i + 3] == ["IF", "NOT", "EXISTS"]:
            i += 3
        index = tokens[i]
        j = up.index("ON")
        table = tokens[j + 1]
        need(table in tables, "independent index table")
        exists = index in tables[table].get("indexes", {})
        tables[table].setdefault("indexes", {}).setdefault(
            index, {"tokens": tokens, "unique": up[1] == "UNIQUE", "anchor": anchor(event["evidence"])}
        )
        return [
            {
                "operation": "CREATE_INDEX",
                "table": table,
                "index": index,
                "outcome": "NOOP_ALREADY_EXISTS" if exists else "APPLIED",
            }
        ]
    if up[:2] == ["DROP", "INDEX"]:
        name = tokens[4] if up[2:4] == ["IF", "EXISTS"] else tokens[2]
        exists = any(name in t.get("indexes", {}) for t in tables.values())
        need(exists or up[2:4] == ["IF", "EXISTS"], "independent DROP missing index without guard")
        for t in tables.values():
            t.setdefault("indexes", {}).pop(name, None)
        return [{"operation": "DROP_INDEX", "index": name, "outcome": "APPLIED" if exists else "NOOP_INDEX_ABSENT"}]
    raise ValueError("unrecognized independent selected DDL")


def statement_owners(p: Project, sql: list[dict[str, Any]]) -> list[dict[str, Any]]:
    funcs = signature(p)
    out = []
    for event in sql:
        w = event["evidence"]
        matches = [
            f
            for f in funcs
            if f["fid"] == w["file_id"] and f["ast"]["start"] <= w["start"] <= w["end"] <= f["ast"]["end"]
        ]
        need(len(matches) == 1, "independent statement named owner")
        f = matches[0]
        need(event["function"] == f["name"] and event["receiver"] == f["recv"], "claimed SQL function owner changed")
        guards = []
        for n in nodes(f["ast"]):
            if n.get("kind") == "IfStmt" and n["Body"]["start"] <= w["start"] <= w["end"] <= n["Body"]["end"]:
                guards.append(p.text(f["fid"], n["Cond"]))
        need(event["guards"] == guards, "SQL branch guards changed")
        # The SQL census/decoder checks source expressions, not submitted trace
        # rows. Rebuild the precise native owner and all hash/identity fields.
        witness = p.witness(w["file_id"], {"start": w["start"], "end": w["end"]})
        need(event["evidence"] == witness, "SQL declaration witness identity/owner differs")
        out.append({**event, "evidence": witness, "func": f})
    return out


def normalized_transition(value: Any, key: str = "") -> Any:
    """Compare lexical declaration semantics while preserving literal contents."""
    if key in {"declaration", "details", "clause"} and isinstance(value, str):
        return tokenize(value)
    if key == "other_constraints":
        return [tokenize(v) if isinstance(v, str) else v for v in value]
    if isinstance(value, dict):
        return {k: normalized_transition(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [normalized_transition(v) for v in value]
    return value


def check_transition_trace(actual: list[dict[str, Any]], expected: list[dict[str, Any]]) -> None:
    need(
        normalized_transition(actual) == normalized_transition(expected),
        "ordered transition evidence/phase/outcome/variant differs from source reconstruction",
    )


def check_fk_provenance(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    need(
        actual["declaration_occurrences"] == expected["occurrence_evidence"],
        "FK occurrence provenance/disposition differs from source reconstruction",
    )
    need(
        actual["evidence"] == expected["evidence"],
        "FK declaration/target evidence association differs from source reconstruction",
    )


def field_witness(p: Project, native: dict[str, Any]) -> dict[str, Any]:
    fid = native["data"]["file"]["id"]
    span = native["data"]["span"]
    candidates = [
        n
        for n in nodes(p.trees[fid])
        if n.get("kind") == "Field"
        and n["start"] <= span["start"] <= span["end"] <= n["end"]
        and any(a["Name"] == native["data"]["name"] for a in n.get("Names", []))
    ]
    need(len(candidates) == 1, "association field syntax identity is not unique")
    return cast(dict[str, Any], p.witness(fid, candidates[0]))


def independent_orm(p: Project, observations: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    allmodels = expected_orm(p)
    funcs = signature(p)
    registrations = []
    for f in funcs:
        for n in nodes(f["ast"]):
            if n.get("kind") == "CallExpr" and sym(n["Fun"]).endswith(".AutoMigrate"):
                registrations.append((f, [sym(a).split(".")[-1] for a in n["Args"]], n))
    sql = observations["sql_statements"]
    verify_sql(p.directory, p.catalog, {"sql_statements": sql})
    structs = [
        (fid, n["Name"]["Name"], n["start"], n["end"])
        for fid, tree in p.trees.items()
        for n in nodes(tree)
        if n.get("kind") == "TypeSpec" and n["Type"]["kind"] == "StructType"
    ]
    need(
        set(structs)
        == {
            (r["evidence"]["file_id"], r["name"], r["evidence"]["start"], r["evidence"]["end"])
            for r in observations["named_struct_census"]
        },
        "named source declaration omitted",
    )
    if p.subject == "hammond":
        need(len(registrations) == 1 and registrations[0][1] == HAMMOND_ROOTS, "independent Hammond root enumeration")
        selected = {n: t for n, t in allmodels.items() if t["model"] in HAMMOND_ROOTS}
        need(
            {r["model"] for r in observations["orm_candidates"]} == {t["model"] for t in allmodels.values()},
            "ORM observation candidate omitted",
        )
        need(
            {(r["model"], r["selected"]) for r in observations["candidate_accounting"]}
            == {(t["model"], t["model"] in HAMMOND_ROOTS) for t in allmodels.values()},
            "registration candidate accounting differs",
        )
        need(not sql, "Hammond undeclared schema literal")
        initializer = next(f for f in funcs if f["path"] == "server/db/db.go" and f["name"] == "Init")
        configs = [
            n for n in nodes(initializer["ast"]) if n.get("kind") == "CompositeLit" and sym(n["Type"]) == "gorm.Config"
        ]
        need(
            len(configs) == 1
            and len(configs[0]["Elts"]) == 1
            and sym(configs[0]["Elts"][0]["Key"]) == "DisableForeignKeyConstraintWhenMigrating"
            and sym(configs[0]["Elts"][0]["Value"]) == "true",
            "independent default FK-disabled config",
        )
        need("sqlite.Open(dbPath)" in p.text(initializer["fid"], initializer["ast"]), "default dialect")
        for t in selected.values():
            need(all(r["target"] in HAMMOND_ROOTS for r in t["relations"]), "unclosed transitive model")
        migration_file = next(f for f in p.files.values() if f["data"]["path"] == "server/db/migrations.go")
        text = p.sources[migration_file["id"]].decode()
        need(
            re.findall(r'Query:\s*"([^"\n]*)"', text)
            == ["update users set is_disabled=0", "update users set email=lower(email)"],
            "Hammond post migration schema effect",
        )
        return selected, {
            "registration_models": HAMMOND_ROOTS,
            "named_structs": len(structs),
            "effective_fk_state": "KNOWN_EMPTY_FROM_EXPLICIT_MIGRATION_FLAG",
        }
    need(
        [r[1] for r in registrations if r[0]["path"] == "internal/database/migrations.go"]
        == [["Category", "Settings", "APIKey", "ExchangeRate", "Tag"], ["Subscription"]],
        "shared Subtrackr registration sequence",
    )
    need(
        [r[1] for r in registrations if r[0]["path"] == "cmd/migrate-dates/main.go"] == [["DateMigrationLog"]],
        "audit registration evidence",
    )
    tool = next(f for f in funcs if f["path"] == "cmd/migrate-dates/main.go" and f["name"] == "main")
    tooltext = p.text(tool["fid"], tool["ast"])
    need(
        "gorm.Open(sqlite.Open(*dbPath), &gorm.Config{})" in tooltext
        and 'flag.String("db", "subtrackr.db"' in tooltext
        and 'flag.String("action", "compare"' in tooltext,
        "selected source-default configuration differs",
    )
    need(
        tooltext.index("database.RunMigrations(db)")
        < tooltext.index("db.AutoMigrate(&models.DateMigrationLog{})")
        < tooltext.index("switch *action"),
        "selected schema prefix reordered",
    )
    need(not p.admitted(tool["fid"]), "tool incorrectly admitted as decomposition unit")
    migration = next(
        f for f in funcs if f["path"] == "internal/database/migrations.go" and f["name"] == "RunMigrations"
    )
    arrays = [
        n
        for n in nodes(migration["ast"])
        if n.get("kind") == "CompositeLit"
        and n.get("Elts")
        and all(e["kind"] == "Ident" and e["Name"].startswith("migrate") for e in n["Elts"])
    ]
    need(
        len(arrays) == 1 and [e["Name"] for e in arrays[0]["Elts"]] == SUB_MIGRATIONS,
        "omitted or reordered required Subtrackr migration",
    )
    events = statement_owners(p, sql)
    selected = {n: t for n, t in allmodels.items() if t["model"] not in {"Subscription", "DateMigrationLog"}}
    used = []
    trace = []
    for name in [n["Name"] for n in arrays[0]["Elts"]]:
        for event in sorted((s for s in events if s["func"]["name"] == name), key=lambda s: s["evidence"]["start"]):
            outcomes = independent_apply(selected, event, missing_allowed=True)
            trace.append(
                {
                    "phase": "PRE_SUBSCRIPTION_MIGRATION",
                    "function": name,
                    "evidence": event["evidence"],
                    "sql": event["sql"],
                    "outcomes": outcomes,
                    "error_policy": "Source catches/logs ALTER failure; subscriptions does not yet exist in the selected fresh path.",
                }
            )
            used.append(anchor(event["evidence"]))
    selected["subscriptions"] = allmodels["subscriptions"]
    rels = {r["field"]: r for r in allmodels["subscriptions"]["relations"]}
    need(
        rels["Category"]["tag"] == "foreignKey:CategoryID" and rels["Tags"]["tag"] == "many2many:subscription_tags;",
        "required association tags",
    )
    none = {k: {"value": None, "state": "NOT_SPECIFIED_IN_DECLARATION"} for k in ["on_delete", "on_update"]}

    category_witness = field_witness(p, rels["Category"]["native"])
    tags_witness = field_witness(p, rels["Tags"]["native"])

    def fk(local, target, symbol):
        witness = category_witness if local == "category_id" else tags_witness
        evidence = [witness]
        if local != "category_id":
            owner = allmodels[target]
            fid = owner["owners"][0]
            specs = [n for tfid, n in p.types if tfid == fid and n["Name"]["Name"] == owner["model"]]
            need(len(specs) == 1, "framework FK target model provenance")
            evidence.append(p.witness(fid, specs[0]))
        return {
            "local_columns": [local],
            "target_table": target,
            "target_columns": ["id"],
            "origin": "FRAMEWORK_DERIVED",
            "actions": none,
            "symbol": symbol,
            "occurrences": 1,
            "occurrence_evidence": [{"evidence": witness, "disposition": "EFFECTIVE_FRAMEWORK_CONSTRAINT"}],
            "evidence": evidence,
        }

    selected["subscriptions"]["fks"] = [fk("category_id", "categories", "fk_subscriptions_category")]
    selected["subscription_tags"] = {
        "name": "subscription_tags",
        "name_origin": "EXPLICIT_ASSOCIATION_TAG",
        "columns": [{"name": n, "origin": "FRAMEWORK_DERIVED"} for n in ["subscription_id", "tag_id"]],
        "pk": ["subscription_id", "tag_id"],
        "pk_origin": "FRAMEWORK_DERIVED",
        "owners": [],
        "owner_state": "NO_EXCLUSIVE_AUTHORED_OWNER",
        "fks": [
            fk("subscription_id", "subscriptions", "fk_subscription_tags_subscription"),
            fk("tag_id", "tags", "fk_subscription_tags_tag"),
        ],
    }
    trace.append(
        {
            "phase": "AUTO_MIGRATE_SUBSCRIPTION_AND_JOIN",
            "rule": "Bound GORM ParseConstraint and buildMany2ManyRelation; default migration flags false. The fresh join exists before the explicit IF NOT EXISTS statement. No constraint tag specifies actions.",
            "association_evidence": [category_witness, tags_witness],
        }
    )
    post = [s for s in events if s["func"]["name"] == "RunMigrations"]
    need(len(post) == 1, "explicit join statement")
    shared_registrations = [r for r in registrations if r[0]["path"] == "internal/database/migrations.go"]
    need(
        shared_registrations[0][2]["start"]
        < arrays[0]["start"]
        < shared_registrations[1][2]["start"]
        < post[0]["evidence"]["start"],
        "source registration/transition ordering changed",
    )
    for event in post:
        outcomes = independent_apply(selected, event)
        trace.append(
            {
                "phase": "POST_AUTO_MIGRATE_JOIN_CREATE",
                "evidence": event["evidence"],
                "sql": event["sql"],
                "outcomes": outcomes,
                "rule": "Explicit CASCADE variant retained but its IF NOT EXISTS CREATE is a no-op on the freshly synthesized GORM join.",
            }
        )
        used.append(anchor(event["evidence"]))
    need(len(used) == len(sql) == 16, "Subtrackr schema-statement boundary census")
    selected["date_migration_logs"] = allmodels["date_migration_logs"]
    audit_registrations = [p.witness(f["fid"], n) for f, models, n in registrations if "DateMigrationLog" in models]
    trace.append(
        {
            "phase": "DATE_AUDIT_TOOL_SCHEMA_PREFIX",
            "evidence": audit_registrations,
            "rule": "The selected cmd/migrate-dates prefix invokes shared migrations before the explicit DateMigrationLog registration. Its file remains non-admitted.",
        }
    )
    need(
        {r["model"] for r in observations["orm_candidates"]} == {t["model"] for t in allmodels.values()},
        "ORM candidate payload pruned",
    )
    need(
        {(r["model"], r["selected"]) for r in observations["candidate_accounting"]}
        == {(t["model"], True) for t in allmodels.values()},
        "Subtrackr model accounting differs",
    )
    return SourceExpectation(selected, trace), {
        "registration_models": sorted(t["model"] for t in allmodels.values()),
        "named_structs": len(structs),
        "schema_statements_accounted": len(used),
        "required_alter_clauses": 15,
        "join_effective_actions": "No action clauses in GORM association; later explicit CASCADE CREATE is a guarded no-op.",
        "ordered_transition_rows_checked": len(trace),
        "registration_sites": [
            {"models": models, "evidence": p.witness(f["fid"], node)} for f, models, node in registrations
        ],
        "source_transition_applicability": [
            {
                "evidence": e["evidence"],
                "guards": e["guards"],
                "selected_boundary": "FRESH_SOURCE_SCHEMA_INITIALIZATION",
            }
            for e in events
        ],
        "transition_sequence_sha256": hashlib.sha256(
            json.dumps(normalized_transition(trace), sort_keys=True).encode()
        ).hexdigest(),
    }


def independent_ent(p: Project, observations: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    f = next(f for f in p.files.values() if f["data"]["path"].endswith("/ent/migrate/schema.go"))
    tree = p.trees[f["id"]]
    expressions = {}
    cache = {}
    object_nodes = {}
    assignments = {}
    for d in tree["Decls"]:
        if d["kind"] == "GenDecl":
            for spec in d["Specs"]:
                for k, v in zip(spec.get("Names", []), spec.get("Values", []), strict=False):
                    expressions[k["Name"]] = v

    def value(n):
        if n is None:
            return None
        k = n["kind"]
        if k == "BasicLit":
            return n.get("decoded", int(n["Value"]) if n["Value"].isdigit() else n["Value"])
        if k in {"UnaryExpr", "ParenExpr"}:
            result = value(n["X"])
            if isinstance(result, (dict, list)):
                object_nodes[id(result)] = n
            return result
        if k == "Ident":
            name = n["Name"]
            if name in expressions and name not in cache:
                cache[name] = value(expressions[name])
            return cache.get(name, name)
        if k == "SelectorExpr":
            return n["Sel"]["Name"]
        if k == "IndexExpr":
            return value(n["X"])[value(n["Index"])]
        if k == "CompositeLit":
            elements = n["Elts"]
            if elements and elements[0]["kind"] == "KeyValueExpr":
                result = {e["Key"]["Name"]: value(e["Value"]) for e in elements}
                object_nodes[id(result)] = n
                return result
            return [value(e) for e in elements]
        raise ValueError("unsupported generated schema expression " + k)

    registry = value({"kind": "Ident", "Name": "Tables"})
    need(
        {r["table_name"]["value"] for r in observations["generated_candidates"]} == {t["Name"] for t in registry},
        "generated observation omitted",
    )
    need(p.sources[f["id"]].decode().startswith("// Code generated by ent"), "registry generated-source binding")
    generate = [
        p.sources[fid].decode() for fid in p.sources if p.files[fid]["data"]["path"].endswith("/ent/generate.go")
    ]
    need(
        len(generate) == 1
        and "sql/versioned-migration" in generate[0]
        and "--template=./schema/templates/has_id.tmpl" in generate[0],
        "current registry generator configuration",
    )
    for n in nodes(tree):
        if n.get("kind") != "AssignStmt":
            continue
        for left, right in zip(n["Lhs"], n["Rhs"], strict=False):
            if left.get("kind") == "SelectorExpr" and left["Sel"]["Name"] == "RefTable":
                index = left["X"]
                selector = index["X"]
                base = value(selector["X"])
                base[selector["Sel"]["Name"]][value(index["Index"])]["RefTable"] = value(right)
                assignments[id(base[selector["Sel"]["Name"]][value(index["Index"])])] = n
    decls = {d["id"]: d for d in p.catalog["declarations"]}
    owners = {
        d["data"]["owner"]["id"]
        for d in decls.values()
        if d["data"]["kind"] == "FIELD"
        and d["data"].get("type_text") == "ent.Schema"
        and "/ent/schema/" in p.files[d["data"]["file"]["id"]]["data"]["path"]
    }
    mapping = {}
    for oid in owners:
        owner = decls[oid]
        model = owner["data"]["name"]
        package = model.lower()
        gf = next(f for f in p.files.values() if f["data"]["path"].endswith(f"/ent/{package}/{package}.go"))
        literals = [
            s["Values"][0]
            for d in p.trees[gf["id"]]["Decls"]
            if d["kind"] == "GenDecl"
            for s in d["Specs"]
            if s["kind"] == "ValueSpec" and len(s["Names"]) == 1 and s["Names"][0]["Name"] == "Table"
        ]
        need(len(literals) == 1 and literals[0]["kind"] == "BasicLit", "generated model Table constant")
        name = json.loads(literals[0]["Value"])
        need(name not in mapping, "duplicate named Ent table owner")
        mapping[name] = owner
    need(len(mapping) == 18 and len(registry) == 19, "independent generated/authored owner census")
    tag = next(f for f in p.files.values() if f["data"]["path"].endswith("/ent/schema/tag.go"))
    need('edge.To("entities", Entity.Type)' in p.sources[tag["id"]].decode(), "tag_entities construction provenance")
    out = {}
    for table in registry:
        name = table["Name"]
        owner = mapping.get(name)
        need(owner is not None or name == "tag_entities", "unknown unnamed generated owner")
        out[name] = {
            "name": name,
            "name_origin": "EXPLICIT_GENERATED_SOURCE",
            "columns": [{"name": c["Name"], "origin": "EXPLICIT_GENERATED_SOURCE"} for c in table["Columns"]],
            "pk": [c["Name"] for c in table["PrimaryKey"]],
            "pk_origin": "EXPLICIT_GENERATED_SOURCE",
            "owners": [owner["data"]["file"]["id"]] if owner else [],
            "owner_native_ids": [owner["id"]] if owner else [],
            "owner_state": "RESOLVED_DIRECT_OWNERS" if owner else "NO_EXCLUSIVE_AUTHORED_OWNER",
            "fks": [],
        }
        for fk in table.get("ForeignKeys", []):
            declaration_witness = p.witness(f["id"], object_nodes[id(fk)])
            assignment_witness = p.witness(f["id"], assignments[id(fk)])
            acts = {
                key: {
                    "value": fk.get(field),
                    "state": "EXPLICIT_GENERATED_SOURCE" if field in fk else "NOT_SPECIFIED_IN_DECLARATION",
                }
                for field, key in [("OnDelete", "on_delete"), ("OnUpdate", "on_update")]
            }
            out[name]["fks"].append(
                {
                    "local_columns": [c["Name"] for c in fk["Columns"]],
                    "target_table": fk["RefTable"]["Name"],
                    "target_columns": [c["Name"] for c in fk["RefColumns"]],
                    "actions": acts,
                    "origin": "EXPLICIT_GENERATED_SOURCE",
                    "symbol": fk["Symbol"],
                    "occurrences": 1,
                    "occurrence_evidence": [
                        {"evidence": declaration_witness, "disposition": "EFFECTIVE_GENERATED_REGISTRY_CONSTRAINT"}
                    ],
                    "evidence": [declaration_witness, assignment_witness],
                }
            )
    return out, {
        "registry_tables": len(registry),
        "named_authored_owners": len(mapping),
        "source_file": f["data"]["path"],
        "ownerless_join": "tag_entities",
        "migration_reconstruction_required": False,
    }


def independent_seatsurfing(p: Project, observations: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    sql = observations["sql_statements"]
    sql_checks = verify_sql(p.directory, p.catalog, {"sql_statements": sql})
    events = statement_owners(p, sql)
    funcs = signature(p)
    main = next(
        f for f in funcs if f["path"] == "server/repository/db-updates.go" and f["name"] == "RunDBSchemaUpdates"
    )
    arrays = [n for n in nodes(main["ast"]) if n.get("kind") == "CompositeLit" and sym(n["Type"]) == "[]Repository"]
    need(
        len(arrays) == 1 and [sym(n["Fun"]) for n in arrays[0]["Elts"]] == SEAT_FACTORIES,
        "independent repository list/ordering",
    )
    versions = [
        n
        for n in nodes(main["ast"])
        if n.get("kind") == "AssignStmt" and any(sym(a) == "targetVersion" for a in n["Lhs"])
    ]
    need(len(versions) == 1 and versions[0]["Rhs"][0].get("Value") == "56", "source target version")
    text = p.text(main["fid"], main["ast"])
    need(
        "GetSettingsRepository().GetGlobalInt(SettingDatabaseVersion.Name)" in text
        and re.search(r"if err != nil\s*\{\s*curVersion = 0", text),
        "fresh schema version fallback",
    )
    stages = []
    for name in dict.fromkeys(["GetSettingsRepository", *SEAT_FACTORIES]):
        stages.append(
            {
                **next(
                    f
                    for f in funcs
                    if f["name"] == name and not f["recv"] and f["path"].startswith("server/repository/")
                ),
                "phase": "FACTORY",
            }
        )
    for name in SEAT_FACTORIES:
        factory = next(
            f for f in funcs if f["name"] == name and not f["recv"] and f["path"].startswith("server/repository/")
        )
        receiver = sym(factory["ast"]["Type"]["Results"]["List"][0]["Type"])
        stages.append(
            {
                **next(
                    f
                    for f in funcs
                    if f["recv"] == receiver
                    and f["name"] == "RunSchemaUpgrade"
                    and f["path"].startswith("server/repository/")
                ),
                "phase": "VERSION0_UPGRADE",
            }
        )
    stages.append({**main, "phase": "GLOBAL_POST_UPGRADE"})
    tables = {}
    used = []
    trace = []
    for stage in stages:
        for event in sorted(
            (
                e
                for e in events
                if e["func"]["fid"] == stage["fid"]
                and e["func"]["name"] == stage["name"]
                and e["func"]["recv"] == stage["recv"]
            ),
            key=lambda e: e["evidence"]["start"],
        ):
            need(event["sql"] is not None, "unknown SQL entered selected boundary")
            for g in event["guards"]:
                match = re.fullmatch(r"curVersion < (\d+)", g)
                need(match and 0 < int(match[1]) <= 56, "selected schema guard")
            outcome = independent_apply(tables, event)
            used.append(anchor(event["evidence"]))
            trace.append(
                {
                    "phase": stage["phase"],
                    "function": stage["name"],
                    "receiver": stage["recv"],
                    "evidence": event["evidence"],
                    "guards": event["guards"],
                    "sql": event["sql"],
                    "outcomes": outcome,
                }
            )
    excluded = [e for e in events if anchor(e["evidence"]) not in used]
    need(
        len(excluded) == 1
        and excluded[0]["func"]["name"] == "DropTestDB"
        and excluded[0]["func"]["path"] == "server/testutil/testutil.go",
        "unaccounted host DDL",
    )
    actualtrace = [anchor(e["evidence"]) for e in observations["transition_trace"]]
    need(actualtrace == used and len(set(used)) == len(used), "missing/reordered selected schema event")
    need(len(sql) == 121 and len(used) == 120, "all encountered SQL candidate accounting")
    return SourceExpectation(tables, trace), {
        **sql_checks,
        "selected_schema_expressions": len(used),
        "excluded_test_helper_expressions": 1,
        "factory_count": len(SEAT_FACTORIES),
        "target_version": 56,
        "ordered_transition_rows_checked": len(trace),
        "transition_sequence_sha256": hashlib.sha256(json.dumps(trace, sort_keys=True).encode()).hexdigest(),
    }


def validate_semantics(actual: dict[str, Any], expected: dict[str, Any], p: Project) -> None:
    if p.subject in {"subtrackr", "seatsurfing"}:
        if not isinstance(expected, SourceExpectation) or expected.transitions is None:
            raise ValueError("source-derived transition expectation required for selected mode")
        check_transition_trace(actual["observations"]["transition_trace"], expected.transitions)
    tables = {t["name"]: t for t in actual["tables"]}
    need(len(tables) == len(actual["tables"]) and set(tables) == set(expected), "effective table universe differs")
    need([t["name"] for t in actual["tables"]] == sorted(expected), "table order changed")
    for name, e in expected.items():
        t = tables[name]
        need(t["name_origin"] == e["name_origin"], "table source/default status upgraded")
        need(
            [(c["name"], c["origin"]) for c in t["columns"]] == [(c["name"], c["origin"]) for c in e["columns"]],
            "independent effective column values/order/origins differ",
        )
        need(
            t["primary_key"]["names"] == e["pk"] and t["primary_key"]["origin"] == e["pk_origin"],
            "independent ordered PK/source status differs",
        )
        need(
            t["ownership"]["state"] == e["owner_state"]
            and [w["file_id"] for w in t["ownership"]["owners"]] == e["owners"],
            "independent table ownership differs",
        )
        if "owner_native_ids" in e:
            need(
                [w["native_entity_id"] for w in t["ownership"]["owners"]] == e["owner_native_ids"],
                "native model ownership identity",
            )
        need(bool(t["ownership"]["contributors"]), "ownership needs positive construction/registration evidence")
        for c, ec in zip(t["columns"], e["columns"], strict=True):
            if "source_field" in ec:
                need(
                    c["source_field"] == ec["source_field"]
                    and c["tag"] == ec["tag"]
                    and c["evidence"][0]["native_entity_id"] == ec["native"]["id"],
                    "native field/tag provenance mismatch",
                )
            if p.subject == "homebox":
                w = c["evidence"][0]
                need(
                    c["declaration"] == p.sources[w["file_id"]][w["start"] : w["end"]].decode(),
                    "generated column declaration source differs",
                )
            if "declaration_tokens" in ec:
                need(
                    tokenize(c["declaration"]) == ec["declaration_tokens"]
                    and anchor(c["evidence"][0]) == ec["evidence_anchor"],
                    "SQL column/default source differs",
                )
                need(
                    [(tokenize(m["declaration"]), anchor(m["evidence"])) for m in c["mutations"]]
                    == [(m["tokens"], m["anchor"]) for m in ec.get("mutations", [])],
                    "SQL final default transitions differ",
                )
        if p.subject == "seatsurfing":
            indexes = {i["name"]: i for i in t["indexes"]}
            need(set(indexes) == set(e["indexes"]), "effective index universe differs")
            for key, idx in e["indexes"].items():
                need(
                    tokenize(indexes[key]["declaration"]) == idx["tokens"] and indexes[key]["unique"] == idx["unique"],
                    "index declaration differs",
                )
        outgoing = [r for r in actual["relationships"] if r["source_table_id"] == t["table_id"]]
        keys = ["local_columns", "target_table", "target_columns", "actions", "origin", "symbol"]
        need(
            [{k: r[k] for k in keys} for r in outgoing] == [{k: r[k] for k in keys} for r in e["fks"]],
            "independent FK endpoints/actions/origins differ",
        )
        need(
            [len(r["declaration_occurrences"]) for r in outgoing] == [r["occurrences"] for r in e["fks"]],
            "effective/declaration FK multiplicity differs",
        )
        for relation, source_fk in zip(outgoing, e["fks"], strict=True):
            check_fk_provenance(relation, source_fk)
    graph = endpoint_index(actual["tables"], actual["relationships"])
    need(sum(len(v) for v in graph["outgoing"].values()) == len(actual["relationships"]), "lost edge")

    def ident(kind, *parts):
        return (
            "go-dcp-v2-"
            + kind
            + ":"
            + hashlib.sha256("\n".join([MODE, p.subject, actual["scope"]["scope_id"], *parts]).encode()).hexdigest()
        )

    for t in actual["tables"]:
        need(t["table_id"] == ident("table", t["name"]), "table stable ID differs")
        for c in t["columns"]:
            need(c["column_id"] == ident("column", t["name"], c["name"]), "column stable ID differs")
        need(
            t["primary_key"]["column_ids"]
            == [next(c["column_id"] for c in t["columns"] if c["name"] == n) for n in t["primary_key"]["names"]],
            "PK ID/order mapping differs",
        )
        need(
            t["primary_key"]["key_id"]
            == (
                ident("key", t["name"], "PRIMARY_KEY", *t["primary_key"]["names"])
                if t["primary_key"]["names"]
                else None
            ),
            "stable key identity differs",
        )
        need(t["scope"] == actual["scope"]["scope_id"], "table scope changed")
    for r in actual["relationships"]:
        src = next(t for t in actual["tables"] if t["table_id"] == r["source_table_id"])
        dst = tables[r["target_table"]]
        need(
            r["target_table_id"] == dst["table_id"] and r["target_key"]["key_id"] == dst["primary_key"]["key_id"],
            "endpoint target identity/key differs",
        )
        need(
            r["source_column_ids"]
            == [next(c["column_id"] for c in src["columns"] if c["name"] == n) for n in r["local_columns"]],
            "local column identity/order",
        )
        need(
            r["target_column_ids"]
            == [next(c["column_id"] for c in dst["columns"] if c["name"] == n) for n in r["target_columns"]],
            "target column identity/order",
        )
        identity = json.dumps(
            {
                k: r[k]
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
        need(
            r["relationship_id"] == ident("relationship", identity) and r["scope"] == actual["scope"]["scope_id"],
            "stable relationship scope/identity differs",
        )
    eligible = {fid for fid in p.files if p.admitted(fid)}
    need(
        len(eligible) == ADMITTED_FILES[p.subject]
        and {r["unit_id"] for r in actual["ownership"]} == eligible
        and len(actual["ownership"]) == len(eligible),
        "file population conservation",
    )
    for row in actual["ownership"]:
        owned = sorted(tables[name]["table_id"] for name, e in expected.items() if row["unit_id"] in e["owners"])
        need(
            sorted(row["table_ids"]) == owned
            and row["state"] == ("RESOLVED_DIRECT_OWNERS" if owned else "NO_DIRECT_OWNER"),
            "file complete co-ownership/unknown state differs",
        )
    pops = actual["populations"]
    need(
        pops["tables"] == len(expected)
        and pops["columns"] == sum(len(t["columns"]) for t in expected.values())
        and pops["pk_components"] == sum(len(t["pk"]) for t in expected.values())
        and pops["effective_fks"] == sum(len(t["fks"]) for t in expected.values()),
        "schema denominators differ",
    )
    need(
        pops["file_units"] == len(eligible)
        and pops["zero_owner_files"] == sum(not r["table_ids"] for r in actual["ownership"])
        and pops["single_owner_files"] == sum(len(r["table_ids"]) == 1 for r in actual["ownership"])
        and pops["multiple_owner_files"] == sum(len(r["table_ids"]) > 1 for r in actual["ownership"]),
        "ownership denominators differ",
    )
    need(
        pops["actual_label_conflicts"] is None and pops["label_conflict_state"] == "NOT_EXECUTED",
        "synthetic labels claimed as experiment",
    )
    need(
        pops["ownerless_tables"] == sum(not t["owners"] for t in expected.values())
        and pops["effective_fk_declaration_occurrences"]
        == sum(f["occurrences"] for t in expected.values() for f in t["fks"]),
        "ownerless or declaration denominator differs",
    )
    need(
        actual["deployed_database_authority"] == "UNKNOWN"
        and actual["native_equivalence"] == "NOT_ESTABLISHED"
        and actual["mandatory_schema_unknowns"] == []
        and actual["method_execution"] == "NOT_RUN"
        and actual["consumer_bridge"] == "NOT_IMPLEMENTED",
        "authority/terminal claims changed",
    )
    need(actual["source_authority"] == "CLOSED_SELECTED_SOURCE_DECLARATIONS_ONLY", "source evidence authority upgraded")


def check_source_schema(
    directory: Path, decisions: Path, actual: dict[str, Any], *, project: Project | None = None
) -> tuple[dict[str, Any], dict[str, Any]]:
    from .dcp_v2_dependencies import framework_bindings

    p = project if project is not None else Project(directory)
    need(p.directory.resolve() == directory.resolve(), "authenticated source context redirected")
    need(actual["format"] == MODE and actual["subject"] == p.subject, "new mode/subject identity")
    need(actual["scope"] == read(decisions)["subjects"][p.subject], "selected source configuration changed")
    for name in ["catalog", "syntax", "decisions", "original_observations"]:
        ref = actual["dependencies"][name]
        need(
            binding(Path(ref["path"])) == {k: ref[k] for k in ["bytes", "sha256"]}, "source dependency binding changed"
        )
    need(
        actual["dependencies"]["native_members"] == p.catalog["native_members"],
        "original context/native identity changed",
    )
    need(actual["dependencies"]["framework"] == framework_bindings(directory), "bound framework rules/files changed")
    for key, path in [
        ("catalog", directory / "catalog-compact.json"),
        ("syntax", directory / "syntax.jsonl"),
        ("decisions", decisions),
        ("original_observations", directory / "candidates/source-evidence.json"),
    ]:
        need(Path(actual["dependencies"][key]["path"]).resolve() == path.resolve(), "source dependency redirected")
    for fid, source in p.sources.items():
        need(hashlib.sha256(source).hexdigest() == p.files[fid]["data"]["sha256"], "authenticated source bytes changed")
    declarations = {d["id"]: d for d in p.catalog["declarations"]}
    witnesses = 0
    for w in nodes(actual):
        if not {"file_id", "source_sha256", "span_sha256", "start", "end", "file_pointer"} <= w.keys():
            continue
        f = p.files[w["file_id"]]
        source = p.sources[w["file_id"]]
        need(
            w["file_pointer"] == f["pointer"]
            and w["source_path"] == f["data"]["path"]
            and w["source_sha256"] == f["data"]["sha256"],
            "source witness identity differs",
        )
        need(
            0 <= w["start"] <= w["end"] <= len(source)
            and hashlib.sha256(source[w["start"] : w["end"]]).hexdigest() == w["span_sha256"],
            "source witness span differs",
        )
        if w["native_entity_id"]:
            d = declarations[w["native_entity_id"]]
            need(
                d["pointer"] == w["native_entity_pointer"]
                and d["data"]["file"]["id"] == w["file_id"]
                and d["data"]["span"]["start"] <= w["start"] <= w["end"] <= d["data"]["span"]["end"],
                "native witness ownership differs",
            )
        witnesses += 1
    if p.subject in {"hammond", "subtrackr"}:
        expected, detail = independent_orm(p, actual["observations"])
    elif p.subject == "homebox":
        expected, detail = independent_ent(p, actual["observations"])
    elif p.subject == "seatsurfing":
        expected, detail = independent_seatsurfing(p, actual["observations"])
    else:
        raise ValueError("new checker limited to four subjects")
    validate_semantics(actual, expected, p)
    return {
        "status": "PASS",
        "subject": p.subject,
        "scope": "Fresh independent schema reconstruction from native FIELD/TAG/owner joins, generated AST object graph or independently decoded/tokenized source DDL and source-first initialization ordering; all witnesses/uncertainty/co-ownership checked. No method or database execution.",
        "detail": detail,
        "witnesses_checked": witnesses,
        "source_files": len(p.sources),
        "populations": actual["populations"],
    }, expected
