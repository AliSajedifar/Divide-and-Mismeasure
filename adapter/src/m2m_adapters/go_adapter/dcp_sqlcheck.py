"""Second SQL checker: lexical clauses and independent source literal evaluation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .dcp_check import need, nodes


def tokenize(sql: str) -> list[str]:
    tokens = []
    i = 0
    while i < len(sql):
        if sql[i].isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = len(sql) if j < 0 else j + 1
            continue
        if sql[i] in "'\"`":
            q = sql[i]
            j = i + 1
            while j < len(sql):
                if sql[j] == q:
                    if j + 1 < len(sql) and sql[j + 1] == q:
                        j += 2
                        continue
                    break
                j += 1
            need(j < len(sql), "unterminated SQL literal")
            tokens.append(sql[i : j + 1])
            i = j + 1
            continue
        m = re.match(r"[A-Za-z_][A-Za-z_0-9.]*|[0-9]+", sql[i:])
        if m:
            tokens.append(m[0])
            i += len(m[0])
            continue
        tokens.append(sql[i])
        i += 1
    return tokens


def create_tables(sql: str) -> list[dict[str, Any]]:
    tokens = tokenize(sql)
    out = []
    i = 0

    def unquote(s):
        return s[1:-1] if s.startswith(('"', "`")) else s

    while i < len(tokens):
        if [x.upper() for x in tokens[i : i + 2]] != ["CREATE", "TABLE"]:
            i += 1
            continue
        i += 2
        if [x.upper() for x in tokens[i : i + 3]] == ["IF", "NOT", "EXISTS"]:
            i += 3
        table = unquote(tokens[i])
        i += 1
        need(tokens[i] == "(", "CREATE TABLE requires a body")
        i += 1
        depth = 1
        clauses = []
        current = []
        while i < len(tokens) and depth:
            token = tokens[i]
            i += 1
            if token == "(":
                depth += 1
            if token == ")":
                depth -= 1
            if depth == 0:
                if current:
                    clauses.append(current)
            elif token == "," and depth == 1:
                clauses.append(current)
                current = []
            else:
                current.append(token)
        need(depth == 0, "incomplete CREATE TABLE")
        columns = []
        pk = []
        fks = []

        def ids(clause, offset):
            need(clause[offset] == "(", "key list expected")
            end = clause.index(")", offset)
            return [unquote(v) for v in clause[offset + 1 : end] if v != ","], end + 1

        for clause in clauses:
            up = [v.upper() for v in clause]
            if up[0] == "CONSTRAINT":
                clause = clause[2:]
                up = up[2:]
            if up[:2] == ["PRIMARY", "KEY"]:
                keys, _ = ids(clause, 2)
                pk.extend(keys)
                continue
            if up[:2] == ["FOREIGN", "KEY"]:
                local, end = ids(clause, 2)
                need(up[end] == "REFERENCES", "FK missing REFERENCES")
                target = unquote(clause[end + 1])
                remote = ids(clause, end + 2)[0] if end + 2 < len(clause) and clause[end + 2] == "(" else None
                fks.append((local, target, remote))
                continue
            if up[0] in {"UNIQUE", "CHECK", "EXCLUDE"}:
                continue
            col = unquote(clause[0])
            columns.append(col)
            if "PRIMARY" in up:
                pk.append(col)
            if "REFERENCES" in up:
                r = up.index("REFERENCES")
                remote = ids(clause, r + 2)[0] if r + 2 < len(clause) and clause[r + 2] == "(" else None
                fks.append(([col], unquote(clause[r + 1]), remote))
        out.append({"name": table, "columns": columns, "primary_key": pk, "foreign_keys": fks})
    return out


def alter_changes(sql: str) -> list[tuple[str, str, str, str | None]]:
    tokens = tokenize(sql)
    statements = []
    current = []
    depth = 0
    for token in [*tokens, ";"]:
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
        if token == ";" and depth == 0:
            statements.append(current)
            current = []
        else:
            current.append(token)
    result = []
    for statement in statements:
        if [v.upper() for v in statement[:2]] != ["ALTER", "TABLE"]:
            continue
        i = 2
        if [v.upper() for v in statement[i : i + 2]] == ["IF", "EXISTS"]:
            i += 2
        table = statement[i].strip('"`')
        i += 1
        clauses = []
        current = []
        depth = 0
        for token in [*statement[i:], ","]:
            if token == "(":
                depth += 1
            elif token == ")":
                depth -= 1
            if token == "," and depth == 0:
                clauses.append(current)
                current = []
            else:
                current.append(token)
        for clause in clauses:
            operation = clause[0].upper() if clause else ""
            if operation not in {"ADD", "DROP", "ALTER", "RENAME"}:
                result.append((table, "UNRECOGNIZED", "UNSPECIFIED", None))
                continue
            j = 1
            kind = "UNSPECIFIED"
            if clause[j].upper() in {"COLUMN", "CONSTRAINT"}:
                kind = clause[j].upper()
                j += 1
            if clause[j].upper() == "IF":
                j += 1
                if clause[j].upper() == "NOT":
                    j += 1
                need(clause[j].upper() == "EXISTS", "ALTER IF grammar")
                j += 1
            result.append((table, operation, kind, clause[j].strip('"`')))
    return result


def verify_sql(directory: Path, catalog: dict[str, Any], evidence: dict[str, Any]) -> dict[str, int]:
    files = {f["id"]: f for f in catalog["files"]}
    spans = {}
    constants = {}
    literal_methods = {}
    marker_spans = []
    wanted = {
        (s["evidence"]["file_id"], s["evidence"]["start"], s["evidence"]["end"]) for s in evidence["sql_statements"]
    }
    for line in (directory / "syntax.jsonl").open(encoding="utf-8"):
        row = json.loads(line)
        fid = row["id"]
        tree = row["syntax"]
        source = (directory / files[fid]["source_snapshot"]).read_bytes()
        for n in nodes(tree):
            if (
                n.get("kind") in {"BasicLit", "BinaryExpr", "CallExpr", "Ident", "ParenExpr"}
                and (fid, n["start"], n["end"]) in wanted
            ):
                spans[(fid, n["start"], n["end"])] = n
            if n.get("kind") == "BasicLit":
                need(source[n["start"] : n["end"]].decode() == n["Value"], "syntax literal does not match source bytes")
            if (
                n.get("kind") == "BasicLit"
                and isinstance(n.get("decoded"), str)
                and re.search(
                    r"\b(?:CREATE\s+(?:TABLE|INDEX|UNIQUE\s+INDEX)|ALTER\s+TABLE|DROP\s+(?:TABLE|INDEX))\b",
                    n["decoded"],
                    re.I,
                )
            ):
                marker_spans.append((fid, n["start"], n["end"]))
        for d in tree["Decls"]:
            if d["kind"] == "GenDecl" and d["Tok"] == 64:
                for spec in d["Specs"]:
                    for key, val in zip(spec.get("Names", []), spec.get("Values", []), strict=False):
                        constants.setdefault(key["Name"], []).append(val)
            if (
                d["kind"] == "FuncDecl"
                and d["Name"]["Name"] == "GetNullUUID"
                and files[fid]["data"]["path"] == "server/repository/settings-repository.go"
            ):
                body = (d.get("Body") or {}).get("List", [])
                need(
                    len(body) == 1 and body[0]["kind"] == "ReturnStmt" and len(body[0]["Results"]) == 1,
                    "literal accessor shape changed",
                )
                literal_methods["GetNullUUID"] = body[0]["Results"][0]

    def decode(n):
        k = n.get("kind")
        if k == "BasicLit":
            raw = n["Value"]
            if raw.startswith("`"):
                return raw[1:-1].replace("\r", "")
            if raw.startswith('"'):
                return json.loads(raw)
            return int(raw) if raw.isdigit() else None
        if k == "Ident":
            values = constants.get(n["Name"], [])
            return decode(values[0]) if len(values) == 1 else None
        if k == "ParenExpr":
            return decode(n["X"])
        if k == "BinaryExpr" and n["Op"] == 12:
            a, b = decode(n["X"]), decode(n["Y"])
            return a + b if isinstance(a, str) and isinstance(b, str) else None
        if k == "CallExpr":
            fun = n["Fun"]
            leaf = fun.get("Name") if fun["kind"] == "Ident" else fun.get("Sel", {}).get("Name")
            if leaf in {"int", "int32", "int64", "Itoa"} and len(n["Args"]) == 1:
                v = decode(n["Args"][0])
                return str(v) if leaf == "Itoa" and isinstance(v, int) else v
            if leaf == "GetNullUUID" and not n["Args"]:
                return decode(literal_methods["GetNullUUID"])
        return None

    totals = 0
    fk_total = 0
    columns = 0
    changes = 0
    for statement in evidence["sql_statements"]:
        w = statement["evidence"]
        node = spans.get((w["file_id"], w["start"], w["end"]))
        need(node is not None, "SQL expression span missing from syntax")
        expected = decode(node)
        need(statement["sql"] == expected, "SQL string differs from independent source-literal evaluation")
        if expected is None:
            need(
                statement["interpretation"] == "UNRESOLVED_CONSTANT_EXPRESSION" and not statement["tables"],
                "unknown SQL became a table",
            )
            continue
        if re.search(r"\b(?:ALTER|CREATE|DROP)\s+TABLE\s+%", expected, re.I):
            need(
                statement["interpretation"] == "UNSUPPORTED_SQL_FORM"
                and not statement["tables"]
                and not statement.get("changes"),
                "SQL format template silently interpreted",
            )
            continue
        parsed = create_tables(expected)
        observed = [
            {
                "name": t["name"],
                "columns": [c["name"] for c in t["columns"]],
                "primary_key": t["primary_key"],
                "foreign_keys": [(f["columns"], f["ref_table"], f["ref_columns"]) for f in t["foreign_keys"]],
            }
            for t in statement["tables"]
        ]
        need(parsed == observed, "independent SQL CREATE values differ")
        expected_changes = alter_changes(expected)
        need(
            expected_changes
            == [(c["table"], c["operation"], c["object_kind"], c["name"]) for c in statement.get("changes", [])],
            "independent ALTER declarations differ",
        )
        changes += len(expected_changes)
        totals += len(parsed)
        fk_total += sum(len(t["foreign_keys"]) for t in parsed)
        columns += sum(len(t["columns"]) for t in parsed)
    # Every literal carrying a discovery marker must be represented, including
    # unresolved or excluded expressions. This is a measured syntax population.
    for fid, start, end in marker_spans:
        need(
            any(
                s["evidence"]["file_id"] == fid and s["evidence"]["start"] <= start and end <= s["evidence"]["end"]
                for s in evidence["sql_statements"]
            ),
            "SQL marker expression omitted from census",
        )
    return {
        "sql_create_declarations_checked": totals,
        "sql_columns_checked": columns,
        "sql_fk_declarations_checked": fk_total,
        "sql_alter_clauses_checked": changes,
        "sql_marker_literals_accounted": len(marker_spans),
    }
