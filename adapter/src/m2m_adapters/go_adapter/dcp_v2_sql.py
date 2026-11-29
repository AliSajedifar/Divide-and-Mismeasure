"""Only the encountered fresh-initialization DDL transitions; no SQL execution."""

from __future__ import annotations

import re
from typing import Any

from .dcp_check import need
from .dcp_interpret import parse_changes, parse_create, split_sql


def actions(clause: str) -> dict[str, Any]:
    result = {}
    for kind in ["DELETE", "UPDATE"]:
        m = re.search(r"\bON\s+" + kind + r"\s+(NO\s+ACTION|SET\s+NULL|SET\s+DEFAULT|CASCADE|RESTRICT)\b", clause, re.I)
        result["on_" + kind.lower()] = {
            "value": re.sub(r"\s+", " ", m[1].upper()) if m else None,
            "state": "EXPLICIT_SOURCE" if m else "NOT_SPECIFIED_IN_DECLARATION",
        }
    return result


def sql_table(parsed: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    witness = event["evidence"]
    return {
        "name": parsed["name"],
        "name_origin": "EXPLICIT_SOURCE",
        "columns": [
            {
                "name": c["name"],
                "origin": "EXPLICIT_SOURCE",
                "declaration": c["declaration"],
                "evidence": [witness],
                "mutations": [],
            }
            for c in parsed["columns"]
        ],
        "primary_key": {
            "names": parsed["primary_key"],
            "origin": "EXPLICIT_SOURCE" if parsed["primary_key"] else "KNOWN_ABSENT_IN_DECLARATION",
            "evidence": [witness],
        },
        "foreign_keys": [
            {
                "local_columns": f["columns"],
                "target_table": f["ref_table"],
                "target_columns": f["ref_columns"],
                "origin": "EXPLICIT_SOURCE",
                "actions": actions(f["clause"]),
                "symbol": None,
                "evidence": [witness],
                "declaration_occurrences": [{"evidence": witness, "disposition": "EFFECTIVE_CREATE_CONSTRAINT"}],
            }
            for f in parsed["foreign_keys"]
        ],
        "ownership": {
            "state": "RESOLVED_DIRECT_OWNERS",
            "owners": [witness],
            "contributors": [witness],
            "relation": "AUTHORED_REPOSITORY_SCHEMA_CREATOR",
        },
        "declarations": [witness],
        "indexes": [],
    }


def transition(tables: dict[str, Any], event: dict[str, Any], *, tolerate_absent: bool = False) -> list[dict[str, Any]]:
    outcomes = []
    for sql in split_sql(event["sql"], ";"):
        parsed = parse_create(sql)
        witness = event["evidence"]
        if parsed:
            name = parsed["name"]
            if name in tables:
                need(
                    bool(re.match(r"\s*CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS", sql, re.I)),
                    "duplicate unconditional CREATE",
                )
                tables[name]["declarations"].append(witness)
                for fk in parsed["foreign_keys"]:
                    same = [
                        f
                        for f in tables[name]["foreign_keys"]
                        if (f["local_columns"], f["target_table"], f["target_columns"], f["actions"])
                        == (fk["columns"], fk["ref_table"], fk["ref_columns"], actions(fk["clause"]))
                    ]
                    if same:
                        same[0]["declaration_occurrences"].append(
                            {"evidence": witness, "disposition": "NOOP_ALREADY_EXISTS_SAME_DECLARATION"}
                        )
                outcomes.append(
                    {
                        "operation": "CREATE_TABLE",
                        "table": name,
                        "outcome": "NOOP_ALREADY_EXISTS",
                        "declared_variant": parsed,
                    }
                )
            else:
                tables[name] = sql_table(parsed, event)
                outcomes.append({"operation": "CREATE_TABLE", "table": name, "outcome": "APPLIED"})
            continue
        changes = parse_changes(sql)
        if changes:
            for change in changes:
                table = change["table"]
                name = change["name"]
                op = change["operation"]
                kind = change["object_kind"]
                outcome = "APPLIED"
                if table not in tables:
                    need(tolerate_absent, "ALTER targets missing table")
                    outcomes.append(
                        {"operation": "ALTER", "change": change, "outcome": "TABLE_ABSENT_ERROR_CAUGHT_BY_SOURCE"}
                    )
                    continue
                t = tables[table]
                cols = {c["name"]: c for c in t["columns"]}
                if op == "ADD" and kind in {"COLUMN", "UNSPECIFIED"}:
                    if name in cols:
                        need("IF NOT EXISTS" in change["declaration"].upper(), "duplicate column without guard")
                        outcome = "NOOP_COLUMN_ALREADY_EXISTS"
                    else:
                        t["columns"].append(
                            {
                                "name": name,
                                "origin": "EXPLICIT_SOURCE_TRANSITION",
                                "declaration": change["details"],
                                "evidence": [witness],
                                "mutations": [],
                            }
                        )
                elif op == "DROP" and kind == "COLUMN":
                    if name not in cols:
                        need("IF EXISTS" in change["declaration"].upper(), "DROP missing column")
                        outcome = "NOOP_COLUMN_ABSENT"
                    else:
                        need(
                            name not in t["primary_key"]["names"]
                            and all(name not in f["local_columns"] for f in t["foreign_keys"]),
                            "unsupported dependent column drop",
                        )
                        t["columns"] = [c for c in t["columns"] if c["name"] != name]
                elif op == "DROP" and kind == "CONSTRAINT":
                    # Encountered explicit PostgreSQL source transition only.
                    need(
                        table == "organizations_domains" and name == "organizations_domains_pkey",
                        "unimplemented constraint drop",
                    )
                    t["primary_key"] = {
                        "names": [],
                        "origin": "KNOWN_ABSENT_AFTER_SOURCE_TRANSITION",
                        "evidence": [witness],
                        "rule": "PostgreSQL unnamed PRIMARY KEY uses table_pkey; the source explicitly drops this constraint during fresh version0 upgrade.",
                    }
                elif op == "ALTER" and kind == "COLUMN":
                    need(name in cols, "ALTER missing column")
                    need(
                        bool(re.match(r"(SET DEFAULT|DROP DEFAULT)\b", change["details"], re.I)),
                        "unimplemented ALTER COLUMN",
                    )
                    cols[name]["mutations"].append({"declaration": change["details"], "evidence": witness})
                else:
                    raise ValueError("unimplemented selected ALTER " + repr(change))
                outcomes.append({"operation": "ALTER", "change": change, "outcome": outcome})
            continue
        drop = re.fullmatch(r"\s*DROP\s+TABLE\s+(IF\s+EXISTS\s+)?([\w.]+)\s*", sql, re.I)
        if drop:
            name = drop[2]
            if name not in tables:
                need(bool(drop[1]), "DROP missing table")
            outcomes.append(
                {
                    "operation": "DROP_TABLE",
                    "table": name,
                    "outcome": "APPLIED" if name in tables else "NOOP_TABLE_ABSENT",
                }
            )
            tables.pop(name, None)
            continue
        index = re.match(
            r"\s*CREATE\s+(UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w]+)\s+ON\s+([\w]+)\b", sql, re.I
        )
        if index:
            need(index[3] in tables, "index target missing")
            t = tables[index[3]]
            exists = any(x["name"] == index[2] for x in t["indexes"])
            if not exists:
                t["indexes"].append(
                    {"name": index[2], "unique": bool(index[1]), "declaration": sql, "evidence": [witness]}
                )
            outcomes.append(
                {
                    "operation": "CREATE_INDEX",
                    "table": index[3],
                    "index": index[2],
                    "outcome": "NOOP_ALREADY_EXISTS" if exists else "APPLIED",
                }
            )
            continue
        dropidx = re.fullmatch(r"\s*DROP\s+INDEX\s+(IF\s+EXISTS\s+)?([\w]+)\s*", sql, re.I)
        if dropidx:
            found = False
            for t in tables.values():
                if any(x["name"] == dropidx[2] for x in t["indexes"]):
                    found = True
                t["indexes"] = [x for x in t["indexes"] if x["name"] != dropidx[2]]
            need(found or bool(dropidx[1]), "DROP missing index")
            outcomes.append(
                {"operation": "DROP_INDEX", "index": dropidx[2], "outcome": "APPLIED" if found else "NOOP_INDEX_ABSENT"}
            )
            continue
        raise ValueError("Unimplemented selected SQL: " + sql)
    return outcomes
