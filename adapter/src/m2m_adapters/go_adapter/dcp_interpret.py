"""Encountered Go ORM / SQL evidence interpretation; candidates are never method inputs.

Go syntax comes only from go/parser over authenticated native byte snapshots.
No target code, ORM, migration, type checker or database is executed.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .dcp_source import read_catalog, save
from .intake import binding, read


def walk(node: Any, kind: str | None = None) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        if node.get("kind") and (kind is None or node["kind"] == kind):
            yield node
        for k, v in node.items():
            if k not in {"start", "end", "kind"}:
                yield from walk(v, kind)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item, kind)


def sym(n: Any) -> str:
    if not isinstance(n, dict):
        return ""
    k = n.get("kind")
    if k == "Ident":
        return n["Name"]
    if k == "SelectorExpr":
        return sym(n["X"]) + "." + sym(n["Sel"])
    if k in {"StarExpr", "UnaryExpr", "ParenExpr"}:
        return sym(n["X"])
    if k == "ArrayType":
        return "[]" + sym(n["Elt"])
    if k == "CompositeLit":
        return sym(n["Type"])
    if k == "CallExpr":
        return sym(n["Fun"])
    return ""


def unwrap(n: dict[str, Any]) -> dict[str, Any]:
    while n.get("kind") in {"UnaryExpr", "ParenExpr"}:
        n = n["X"]
    return n


def fields(n: dict[str, Any]) -> dict[str, Any]:
    n = unwrap(n)
    return {sym(e["Key"]): e["Value"] for e in n.get("Elts", []) if e.get("kind") == "KeyValueExpr"}


def constant(n: Any, env: dict[str, Any] | None = None, trail: tuple[str, ...] = ()) -> Any:
    if not isinstance(n, dict):
        return None
    env = env or {}
    k = n["kind"]
    if k == "BasicLit":
        if "decoded" in n:
            return n["decoded"]
        try:
            return int(n["Value"], 0)
        except ValueError:
            return None
    if k == "Ident":
        name = n["Name"]
        if name in {"true", "false"}:
            return name == "true"
        if name in env and name not in trail:
            return constant(env[name], env, (*trail, name))
    if k == "ParenExpr":
        return constant(n["X"], env, trail)
    if k == "CallExpr" and len(n["Args"]) == 1 and sym(n["Fun"]) in {"int", "int32", "int64", "strconv.Itoa"}:
        value = constant(n["Args"][0], env, trail)
        if isinstance(value, int):
            return str(value) if sym(n["Fun"]) == "strconv.Itoa" else value
    if k == "CallExpr" and not n["Args"] and "@call:" + sym(n["Fun"]) in env:
        return constant(env["@call:" + sym(n["Fun"])], env, trail)
    # go/token.ADD is 12. No guessing values from arbitrary calls or mutable locals.
    if k == "BinaryExpr" and n["Op"] == 12:
        a, b = constant(n["X"], env, trail), constant(n["Y"], env, trail)
        if isinstance(a, str) and isinstance(b, str):
            return a + b
    return None


def struct_tags(raw: str) -> dict[str, str]:
    """Decode the encountered Go reflect.StructTag grammar, rejecting leftovers."""
    out = {}
    pos = 0
    while pos < len(raw):
        while pos < len(raw) and raw[pos] == " ":
            pos += 1
        if pos == len(raw):
            break
        m = re.match(r'([^\s:"\x00-\x1f]+):', raw[pos:])
        if not m:
            raise ValueError("unsupported malformed struct tag")
        key = m[1]
        pos += m.end()
        value, used = json.JSONDecoder().raw_decode(raw[pos:])
        if not isinstance(value, str):
            raise ValueError("tag value must be quoted")
        if key in out:
            raise ValueError("duplicate tag key")
        out[key] = value
        pos += used
    return out


def gorm_snake(name: str) -> str:
    # Exact encountered ASCII branch of pinned schema/naming.go::toDBName.
    initialisms = [
        "API",
        "ASCII",
        "CPU",
        "CSS",
        "DNS",
        "EOF",
        "GUID",
        "HTML",
        "HTTP",
        "HTTPS",
        "ID",
        "IP",
        "JSON",
        "LHS",
        "QPS",
        "RAM",
        "RHS",
        "RPC",
        "SLA",
        "SMTP",
        "SSH",
        "TLS",
        "TTL",
        "UID",
        "UI",
        "UUID",
        "URI",
        "URL",
        "UTF8",
        "VM",
        "XML",
        "XSRF",
        "XSS",
    ]
    pattern = re.compile("|".join(map(re.escape, initialisms)))
    value = pattern.sub(lambda m: m[0].title(), name)
    if not value:
        return ""
    out = ""
    last = False
    current = "A" <= value[0] <= "Z"
    for i, char in enumerate(value[:-1]):
        nxt = "A" <= value[i + 1] <= "Z"
        number = "0" <= value[i + 1] <= "9"
        if current:
            if not (last and (nxt or number)) and i > 0 and value[i - 1] != "_" and value[i + 1] != "_":
                out += "_"
            out += char.lower()
        else:
            out += char
        last, current = current, nxt
    if current and not last and len(value) > 1:
        out += "_"
    return out + value[-1].lower()


def gorm_plural(name: str) -> str:
    # Bounded observed suffixes, checked against inflection v1.0.0 rule priority.
    if re.search(r"[^aeiouy]y$", name):
        return name[:-1] + "ies"
    if name.endswith(("x", "ch", "ss", "sh")):
        return name + "es"
    if name.endswith("s"):
        return name
    if not re.fullmatch("[a-z_]+", name):
        raise ValueError("unimplemented plural form")
    return name + "s"


def xorm_snake(name: str) -> str:
    return "".join(("_" if i else "") + c.lower() if "A" <= c <= "Z" else c for i, c in enumerate(name))


class Project:
    def __init__(self, directory: Path):
        self.directory = directory
        self.catalog = read_catalog(directory)
        self.subject = self.catalog["subject"]
        self.files = {f["id"]: f for f in self.catalog["files"]}
        self.sources = {
            f["id"]: (directory / f["source_snapshot"]).read_bytes()
            for f in self.files.values()
            if "source_snapshot" in f
        }
        self.trees = {}
        with (directory / "syntax.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if row.get("error"):
                    raise ValueError(row["error"])
                self.trees[row["id"]] = row["syntax"]
        assert set(self.trees) == set(self.sources)
        self.decls: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for d in self.catalog["declarations"]:
            self.decls[d["data"]["file"]["id"]].append(d)
        self.types = []
        self.constants: dict[str, dict[str, Any]] = defaultdict(dict)
        for fid, tree in self.trees.items():
            for decl in tree["Decls"]:
                if decl["kind"] == "GenDecl":
                    for spec in decl["Specs"]:
                        if spec["kind"] == "TypeSpec" and spec["Type"]["kind"] == "StructType":
                            self.types.append((fid, spec))
                        if spec["kind"] == "ValueSpec" and decl["Tok"] == 64:  # CONST
                            for n, v in zip(spec["Names"], spec["Values"], strict=False):
                                self.constants[self.package(fid)][n["Name"]] = v
        self.by_type = {(self.package(fid), spec["Name"]["Name"]): (fid, spec) for fid, spec in self.types}
        self.candidates: list[dict[str, Any]] = []
        self.controls: list[dict[str, Any]] = []
        self.literal_method_bindings = []

    def environment(self, fid: str) -> dict[str, Any]:
        env = dict(self.constants[self.package(fid)])
        # Only selected local dot imports with an exact module-relative path.
        module = self.catalog["context"]["module"]
        for imp in self.trees[fid].get("Imports", []):
            if sym(imp.get("Name")) != ".":
                continue
            path = constant(imp["Path"])
            prefix = module["path"] + "/"
            if isinstance(path, str) and path.startswith(prefix):
                root = module.get("root", "")
                package = "/".join(x for x in [root if root != "." else "", path[len(prefix) :]] if x)
                for name, val in self.constants[package].items():
                    if name in env:
                        raise ValueError("ambiguous dot-import constant")
                    env[name] = val
        if self.subject != "seatsurfing":
            return env
        # Encountered receiver-independent literal accessor. Match both receiver
        # type and the factory's result type; inspect syntax, never invoke it.
        for ffid, tree in self.trees.items():
            if self.package(ffid) != self.package(fid):
                continue
            for func in tree["Decls"]:
                if func["kind"] != "FuncDecl" or not func.get("Recv") or func["Name"]["Name"] != "GetNullUUID":
                    continue
                body = func.get("Body", {}).get("List", [])
                if len(body) != 1 or body[0]["kind"] != "ReturnStmt" or len(body[0]["Results"]) != 1:
                    continue
                literal = body[0]["Results"][0]
                if literal["kind"] != "BasicLit" or not isinstance(constant(literal), str):
                    continue
                receiver = sym(func["Recv"]["List"][0]["Type"])
                for gfid, gtree in self.trees.items():
                    if self.package(gfid) != self.package(fid):
                        continue
                    for factory in gtree["Decls"]:
                        if factory["kind"] != "FuncDecl" or factory.get("Recv"):
                            continue
                        results = (factory["Type"].get("Results") or {}).get("List", [])
                        if len(results) == 1 and sym(results[0]["Type"]) == receiver:
                            key = "@call:" + factory["Name"]["Name"] + "." + func["Name"]["Name"]
                            env[key] = literal
                            row = {
                                "call": key[6:],
                                "value": constant(literal),
                                "rule": "Receiver-independent one-literal return; factory result type matched; factory/body never executed",
                                "method": self.witness(ffid, func),
                                "factory_result": self.witness(gfid, results[0]),
                            }
                            if row not in self.literal_method_bindings:
                                self.literal_method_bindings.append(row)
        return env

    def package(self, fid: str) -> str:
        return str(Path(self.files[fid]["data"]["path"]).parent).replace("\\", "/")

    def text(self, fid: str, node: dict[str, Any]) -> str:
        return self.sources[fid][node["start"] : node["end"]].decode("utf-8")

    def witness(self, fid: str, node: dict[str, Any]) -> dict[str, Any]:
        start, end = node["start"], node["end"]
        containing = [
            d for d in self.decls[fid] if d["data"]["span"]["start"] <= start and end <= d["data"]["span"]["end"]
        ]
        containing.sort(key=lambda d: d["data"]["span"]["end"] - d["data"]["span"]["start"])
        return {
            "native_sha256": self.catalog["native_members"]["native.json"]["sha256"],
            "input_sha256": self.catalog["native_members"]["input.json"]["sha256"],
            "file_id": fid,
            "file_pointer": self.files[fid]["pointer"],
            "source_path": self.files[fid]["data"]["path"],
            "source_sha256": self.files[fid]["data"]["sha256"],
            "start": start,
            "end": end,
            "span_sha256": hashlib.sha256(self.sources[fid][start:end]).hexdigest(),
            "native_entity_id": containing[0]["id"] if containing else None,
            "native_entity_pointer": containing[0]["pointer"] if containing else None,
        }

    def value(self, value: Any, state: str, rule: str, fid: str, node: dict[str, Any], **extra: Any) -> dict[str, Any]:
        return {"value": value, "state": state, "rule": rule, "evidence": self.witness(fid, node), **extra}

    def admitted(self, fid: str) -> bool:
        d = self.files[fid]["data"]
        return (
            all(
                d[k] == v
                for k, v in {
                    "origin": "AUTHORED",
                    "role": "PRODUCTION",
                    "membership": "ACTIVE",
                    "semantic_inclusion": "SELECTED",
                    "parse_status": "OK",
                }.items()
            )
            and d["path"].endswith(".go")
            and any(r["data"]["kind"] != "BLANK_BINDING" and r["data"].get("name") != "_" for r in self.decls[fid])
        )

    def orm(self, family: str) -> list[dict[str, Any]]:
        migrations: dict[str, list[dict[str, Any]]] = defaultdict(list)
        configs = []
        for fid, tree in self.trees.items():
            for call in walk(tree, "CallExpr"):
                name = sym(call["Fun"]).split(".")[-1]
                if name in {
                    "AutoMigrate",
                    "SyncStructs",
                    "Sync2",
                    "SetupJoinTable",
                    "SetMapper",
                    "SetTableMapper",
                    "SetColumnMapper",
                }:
                    self.controls.append(
                        {"kind": name, "source": self.text(fid, call), "evidence": self.witness(fid, call)}
                    )
                if name in {"AutoMigrate", "SyncStructs"}:
                    for arg in call["Args"]:
                        a = unwrap(arg)
                        if a.get("kind") == "CallExpr" and sym(a["Fun"]) == "new":
                            a = a["Args"][0]
                        model = sym(a).split(".")[-1]
                        if model:
                            migrations[model].append(self.witness(fid, call))
            for lit in walk(tree, "CompositeLit"):
                if sym(lit["Type"]) == "gorm.Config":
                    configs.append(
                        {"fields": {k: constant(v) for k, v in fields(lit).items()}, "evidence": self.witness(fid, lit)}
                    )
        self.controls.extend({"kind": "ORM_CONFIG", **c} for c in configs)
        tagged = set()
        for fid, spec in self.types:
            for f in spec["Type"]["Fields"]["List"]:
                if f.get("Tag") and family in struct_tags(f["Tag"]["decoded"]):
                    tagged.add((self.package(fid), spec["Name"]["Name"]))
        selected = []
        for fid, spec in self.types:
            name = spec["Name"]["Name"]
            key = (self.package(fid), name)
            embedded_base = any(not f["Names"] and sym(f["Type"]) == "Base" for f in spec["Type"]["Fields"]["List"])
            include = key in tagged or name in migrations or (family == "gorm" and embedded_base)
            # Base is a reusable embedded component, not a standalone table root.
            if family == "gorm" and name == "Base" and name not in migrations:
                include = False
            self.candidates.append(
                {
                    "family": "STRUCT_DECLARATION",
                    "name": name,
                    "evidence": self.witness(fid, spec),
                    "disposition": "ORM_MODEL_CANDIDATE" if include else "NO_MODEL_OWNERSHIP_ESTABLISHED",
                    "basis": "Explicit ORM tag / migration registration / embedded persistence Base"
                    if include
                    else "No ORM root in the selected ownership census; not a claim of runtime nonpersistence",
                }
            )
            if include:
                selected.append((fid, spec))
        model_names = {s["Name"]["Name"] for _, s in selected}
        tables = []
        for fid, spec in selected:
            name = spec["Name"]["Name"]
            mapper = gorm_snake if family == "gorm" else xorm_snake
            table_name = gorm_plural(mapper(name)) if family == "gorm" else mapper(name)
            table = {
                "candidate_id": f"{family}:{self.package(fid)}.{name}",
                "family": family,
                "model": name,
                "table_name": self.value(
                    table_name,
                    "FRAMEWORK_DERIVED",
                    f"{family}.default_table_namer",
                    fid,
                    spec["Name"],
                    inputs={"model": name, "config": "See controls and DEPENDENCY_BINDINGS.json"},
                ),
                "owner": self.witness(fid, spec),
                "migration_registrations": migrations.get(name, []),
                "columns": [],
                "relationships": [],
                "excluded_fields": [],
                "unresolved_fields": [],
            }
            pending = [(fid, f, None) for f in spec["Type"]["Fields"]["List"]]
            while pending:
                ffid, f, parent = pending.pop(0)
                tags = struct_tags(f["Tag"]["decoded"]) if f.get("Tag") else {}
                tag = tags.get(family, "")
                typ = sym(f["Type"])
                names = [n["Name"] for n in f["Names"]]
                if not names:
                    target = self.by_type.get((self.package(ffid), typ))
                    if target and family == "gorm" and parent is None:
                        pending[0:0] = [
                            (target[0], a, self.witness(ffid, f)) for a in target[1]["Type"]["Fields"]["List"]
                        ]
                    else:
                        table["unresolved_fields"].append(
                            {"reason": "Embedded type not interpreted", "type": typ, "evidence": self.witness(ffid, f)}
                        )
                    continue
                for name_field in names:
                    if tag == "-" or not name_field[0].isupper():
                        table["excluded_fields"].append(
                            {
                                "field": name_field,
                                "reason": "Explicit ORM ignore or unexported field",
                                "evidence": self.witness(ffid, f),
                            }
                        )
                        continue
                    settings = (
                        {a.split(":", 1)[0].upper(): a.split(":", 1)[1] if ":" in a else a for a in tag.split(";") if a}
                        if family == "gorm"
                        else {}
                    )
                    target_type = typ.lstrip("[]*").split(".")[-1]
                    if family == "gorm" and target_type in model_names:
                        table["relationships"].append(
                            {
                                "field": name_field,
                                "target_model": target_type,
                                "kind": "MANY_TO_MANY"
                                if "MANY2MANY" in settings
                                else ("HAS_MANY" if typ.startswith("[]") else "ASSOCIATION"),
                                "join_table": settings.get("MANY2MANY"),
                                "explicit_foreign_key_fields": settings.get("FOREIGNKEY"),
                                "state": "EXPLICIT_ASSOCIATION_DECLARATION",
                                "physical_constraint_state": "UNKNOWN",
                                "reason": "Relationship intent is source evidence; full GORM constraint synthesis/migration path is not asserted",
                                "evidence": self.witness(ffid, f),
                            }
                        )
                        continue
                    column_name = settings.get("COLUMN") if family == "gorm" else None
                    if family == "xorm":
                        quoted = re.findall(r"(?:^|\s)'([^']+)'(?:\s|$)", tag)
                        if quoted:
                            column_name = quoted[0]
                    pk = (
                        "PRIMARYKEY" in settings or "PRIMARY_KEY" in settings
                        if family == "gorm"
                        else bool(re.search(r"(^|\s)PK($|\s)", tag))
                    )
                    col = {
                        "field": name_field,
                        "type_source": self.text(ffid, f["Type"]),
                        "column_name": self.value(
                            column_name or mapper(name_field),
                            "EXPLICIT_SOURCE" if column_name else "FRAMEWORK_DERIVED",
                            f"{family}.column_tag" if column_name else f"{family}.default_column_namer",
                            ffid,
                            f,
                            inputs={"field": name_field},
                        ),
                        "explicit_primary_key": pk,
                        "tag": tag,
                        "evidence": self.witness(ffid, f),
                        "embedded_via": parent,
                    }
                    table["columns"].append(col)
            explicit_pk = [c["column_name"]["value"] for c in table["columns"] if c["explicit_primary_key"]]
            if explicit_pk:
                table["primary_key"] = {
                    "state": "EXPLICIT_SOURCE",
                    "columns": explicit_pk,
                    "rule": "Explicit primaryKey / PK tags; embedded ID default does not override explicit keys",
                }
            else:
                ids = [c for c in table["columns"] if c["field"] in {"ID", "Id"}]
                table["primary_key"] = {
                    "state": "FRAMEWORK_DERIVED" if len(ids) == 1 else "UNAVAILABLE",
                    "columns": [ids[0]["column_name"]["value"]] if len(ids) == 1 else None,
                    "rule": f"{family}.default_ID_key" if len(ids) == 1 else "No proven primary-key interpretation",
                }
            table["foreign_key_universe"] = {
                "state": "UNKNOWN",
                "count": None,
                "reason": "No complete physical-constraint claim from association/tag syntax alone",
            }
            table["primary_key"]["evidence"] = [
                c["evidence"]
                for c in table["columns"]
                if c["column_name"]["value"] in (table["primary_key"]["columns"] or [])
            ]
            tables.append(table)
        return tables

    def ent(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        authored = []
        tables = []
        for fid, tree in self.trees.items():
            path = self.files[fid]["data"]["path"]
            if "/ent/schema/" in path:
                for func in (d for d in tree["Decls"] if d["kind"] == "FuncDecl" and d.get("Recv")):
                    role = func["Name"]["Name"]
                    if role not in {"Fields", "Edges", "Mixin", "Annotations", "Indexes"}:
                        continue
                    receiver = sym(func["Recv"]["List"][0]["Type"])
                    entries = []
                    for call in walk(func.get("Body"), "CallExpr"):
                        name = sym(call["Fun"])
                        if name.startswith(("field.", "edge.")) and "." not in name.split(".", 1)[1]:
                            entries.append(
                                {
                                    "constructor": name,
                                    "arguments": [constant(a, self.constants[self.package(fid)]) for a in call["Args"]],
                                    "source": self.text(fid, call),
                                    "evidence": self.witness(fid, call),
                                }
                            )
                    authored.append(
                        {
                            "receiver": receiver,
                            "role": role,
                            "declarations": entries,
                            "source": self.text(fid, func),
                            "evidence": self.witness(fid, func),
                        }
                    )
            if not path.endswith("/ent/migrate/schema.go"):
                continue
            values = {
                n["Name"]: v
                for d in tree["Decls"]
                if d["kind"] == "GenDecl"
                for s in d["Specs"]
                if s["kind"] == "ValueSpec"
                for n, v in zip(s["Names"], s["Values"], strict=False)
            }
            colgroups = {}
            for name, val in values.items():
                if sym(unwrap(val).get("Type")) == "[]schema.Column":
                    colgroups[name] = [
                        {
                            "name": constant(fields(c).get("Name")),
                            "declaration": self.text(fid, c),
                            "evidence": self.witness(fid, c),
                        }
                        for c in unwrap(val)["Elts"]
                    ]
            ref_tables = {}
            for ass in walk(tree, "AssignStmt"):
                for lhs, rhs in zip(ass["Lhs"], ass["Rhs"], strict=False):
                    text = self.text(fid, lhs)
                    m = re.fullmatch(r"(\w+)\.ForeignKeys\[(\d+)\]\.RefTable", text)
                    if m:
                        ref_tables[(m[1], int(m[2]))] = (sym(rhs), self.witness(fid, ass))

            def refs(node: Any, colgroups=colgroups, fid=fid) -> list[dict[str, Any]]:
                result = []
                if not node:
                    return result
                for a in unwrap(node).get("Elts", []):
                    if a["kind"] != "IndexExpr":
                        raise ValueError("Unexpected Ent column reference")
                    group = sym(a["X"])
                    idx = constant(a["Index"])
                    result.append(
                        {
                            "group": group,
                            "index": idx,
                            "name": colgroups[group][idx]["name"],
                            "evidence": self.witness(fid, a),
                        }
                    )
                return result

            names = {
                n: constant(fields(v).get("Name"))
                for n, v in values.items()
                if sym(unwrap(v).get("Type")) == "schema.Table"
            }
            for name in names:
                value = values[name]
                fs = fields(value)
                cols = colgroups[sym(fs["Columns"])]
                fks = []
                for i, fk in enumerate(unwrap(fs.get("ForeignKeys", {})).get("Elts", [])):
                    fkf = fields(fk)
                    target, assignment = ref_tables.get((name, i), (None, None))
                    fks.append(
                        {
                            "columns": refs(fkf.get("Columns")),
                            "ref_columns": refs(fkf.get("RefColumns")),
                            "ref_table": names.get(target),
                            "ref_assignment": assignment,
                            "symbol": constant(fkf.get("Symbol")),
                            "state": "EXPLICIT_GENERATED_SOURCE",
                            "evidence": self.witness(fid, fk),
                        }
                    )
                tables.append(
                    {
                        "candidate_id": "ent:" + name,
                        "family": "ent",
                        "table_name": self.value(
                            names[name], "EXPLICIT_GENERATED_SOURCE", "schema.Table.Name", fid, fs["Name"]
                        ),
                        "columns": cols,
                        "primary_key": {
                            "state": "EXPLICIT_GENERATED_SOURCE",
                            "columns": [r["name"] for r in refs(fs.get("PrimaryKey"))],
                        },
                        "foreign_keys": fks,
                        "foreign_key_universe": {
                            "state": "COMPLETE_DECLARED_GENERATED_TABLE",
                            "count": len(fks),
                            "reason": "Only the bound schema.Table declaration; not migration/deployed completeness",
                        },
                        "owner": self.witness(fid, value),
                        "owner_role": "GENERATED_CORROBORATION_NOT_ADMITTED_UNIT",
                        "generated_variable": name,
                    }
                )
            declared = [sym(n) for n in unwrap(values.get("Tables", {})).get("Elts", [])]
            self.controls.append(
                {"kind": "ENT_TABLE_REGISTRY", "variables": declared, "evidence": self.witness(fid, values["Tables"])}
            )
            assert set(declared) == set(names)
        return tables, authored


def split_sql(text: str, separator: str = ",") -> list[str]:
    out = []
    start = 0
    depth = 0
    quote = None
    i = 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                if i + 1 < len(text) and text[i + 1] == quote:
                    i += 2
                    continue
                quote = None
        elif c in "'\"`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == separator and depth == 0:
            out.append(text[start:i].strip())
            start = i + 1
        if depth < 0:
            raise ValueError("unbalanced SQL")
        i += 1
    if quote or depth:
        raise ValueError("unbalanced SQL")
    if text[start:].strip():
        out.append(text[start:].strip())
    return out


def sql_identifier(value: str) -> str:
    return value.strip().strip('"`')


def parse_create(sql: str) -> dict[str, Any] | None:
    # Anchored grammar after Go syntax decoding; balanced clauses prevent nested comma errors.
    m = re.match(r'\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w."`]+)\s*\((.*)\)\s*;?\s*$', sql, re.I | re.S)
    if not m:
        return None
    cols = []
    pk = []
    fks = []
    other = []
    for clause in split_sql(m[2]):
        clean = re.sub(r'^CONSTRAINT\s+[\w"`]+\s+', "", clause, flags=re.I)
        pm = re.match(r"PRIMARY\s+KEY\s*\(([^)]+)\)", clean, re.I)
        fm = re.match(r'FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+([\w."`]+)(?:\s*\(([^)]+)\))?', clean, re.I)
        if pm:
            pk.extend(sql_identifier(x) for x in split_sql(pm[1]))
            continue
        if fm:
            fks.append(
                {
                    "columns": [sql_identifier(x) for x in split_sql(fm[1])],
                    "ref_table": sql_identifier(fm[2]),
                    "ref_columns": [sql_identifier(x) for x in split_sql(fm[3])] if fm[3] else None,
                    "target_column_state": "EXPLICIT_SOURCE"
                    if fm[3]
                    else "OMITTED_REQUIRES_TARGET_PRIMARY_KEY_EVIDENCE",
                    "clause": clause,
                }
            )
            continue
        if re.match(r"(UNIQUE|CHECK|EXCLUDE)\b", clean, re.I):
            other.append(clause)
            continue
        cm = re.match(r'([\w"`]+)\s+(.+)', clean, re.S)
        if not cm:
            raise ValueError("unrecognized CREATE clause: " + clause)
        if cm[1].upper() in {"FOREIGN", "PRIMARY", "CONSTRAINT"}:
            raise ValueError("unrecognized key clause: " + clause)
        name = sql_identifier(cm[1])
        cols.append({"name": name, "declaration": cm[2]})
        if re.search(r"\bPRIMARY\s+KEY\b", cm[2], re.I):
            pk.append(name)
        rf = re.search(r'\bREFERENCES\s+([\w."`]+)(?:\s*\(([^)]+)\))?', cm[2], re.I)
        if rf:
            fks.append(
                {
                    "columns": [name],
                    "ref_table": sql_identifier(rf[1]),
                    "ref_columns": [sql_identifier(x) for x in split_sql(rf[2])] if rf[2] else None,
                    "target_column_state": "EXPLICIT_SOURCE"
                    if rf[2]
                    else "OMITTED_REQUIRES_TARGET_PRIMARY_KEY_EVIDENCE",
                    "clause": clause,
                }
            )
    return {
        "name": sql_identifier(m[1]),
        "columns": cols,
        "primary_key": pk,
        "foreign_keys": fks,
        "other_constraints": other,
    }


def parse_changes(sql: str) -> list[dict[str, Any]]:
    m = re.match(r'\s*ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?([\w."`]+)\s+(.+)', sql, re.I | re.S)
    if not m:
        return []
    result = []
    for clause in split_sql(m[2]):
        c = re.match(
            r'(ADD|DROP|ALTER|RENAME)\s+(COLUMN|CONSTRAINT)?\s*(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([\w"`]+)(.*)',
            clause,
            re.I | re.S,
        )
        result.append(
            {
                "table": sql_identifier(m[1]),
                "operation": c[1].upper() if c else "UNRECOGNIZED",
                "object_kind": c[2].upper() if c and c[2] else "UNSPECIFIED",
                "name": sql_identifier(c[3]) if c else None,
                "details": c[4].strip() if c else clause,
                "declaration": clause,
            }
        )
    return result


def sql_inventory(p: Project) -> list[dict[str, Any]]:
    inventory = []
    for fid, tree in p.trees.items():
        env = p.environment(fid)

        # Maximal constant string expressions, with nested literals accounted once.
        def visit(node: Any, covered: bool = False, env=env, fid=fid) -> None:
            if isinstance(node, dict):
                val = constant(node, env)
                is_ddl = isinstance(val, str) and bool(
                    re.search(
                        r"\b(?:CREATE\s+(?:TABLE|INDEX|UNIQUE\s+INDEX)|ALTER\s+TABLE|DROP\s+(?:TABLE|INDEX))\b",
                        val,
                        re.I,
                    )
                )
                here = False
                if node.get("kind") == "BinaryExpr" and val is None and not covered:
                    literals = [n.get("decoded", "") for n in walk(node, "BasicLit")]
                    if any(re.search(r"\b(?:CREATE\s+TABLE|ALTER\s+TABLE|DROP\s+TABLE)\b", v, re.I) for v in literals):
                        inventory.append(
                            {
                                "sql": None,
                                "source_expression": p.text(fid, node),
                                "evidence": p.witness(fid, node),
                                "state": "UNAVAILABLE_STATIC_VALUE",
                                "tables": [],
                                "interpretation": "UNRESOLVED_CONSTANT_EXPRESSION",
                                "reason": "Contains a call or unresolved value; literal fragments are not complete SQL",
                            }
                        )
                        return
                if is_ddl and not covered:
                    item = {
                        "sql": val,
                        "evidence": p.witness(fid, node),
                        "state": "EXPLICIT_SOURCE_CONSTANT",
                        "ast_kind": node["kind"],
                        "tables": [],
                        "changes": [],
                        "admitted_file": p.admitted(fid),
                        "source_role": p.files[fid]["data"]["role"],
                        "source_origin": p.files[fid]["data"]["origin"],
                    }
                    try:
                        for statement in split_sql(val, ";"):
                            created = parse_create(statement)
                            if created:
                                item["tables"].append(created)
                            item["changes"].extend(parse_changes(statement))
                        item["interpretation"] = (
                            "CREATE_TABLE_PARSED" if item["tables"] else "SCHEMA_CHANGE_REQUIRES_ORDERED_PATH"
                        )
                        if re.search(r"\b(?:ALTER|CREATE|DROP)\s+TABLE\s+%", val, re.I):
                            item["interpretation"] = "UNSUPPORTED_SQL_FORM"
                            item["reason"] = (
                                "Format-template table identifier requires its call-site argument binding; literal is retained without a guessed table name"
                            )
                    except ValueError as exc:
                        item["interpretation"] = "UNSUPPORTED_SQL_FORM"
                        item["reason"] = str(exc)
                    inventory.append(item)
                    here = True
                for v in node.values():
                    if isinstance(v, (dict, list)):
                        visit(v, covered or here)
            elif isinstance(node, list):
                for v in node:
                    visit(v, covered)

        visit(tree)
    return inventory


def interpret(directory: Path) -> dict[str, Any]:
    p = Project(directory)
    tables = []
    authored = []
    if p.subject in {"hammond", "subtrackr"}:
        tables = p.orm("gorm")
    elif p.subject == "ezbookkeeping":
        tables = p.orm("xorm")
    elif p.subject == "homebox":
        tables, authored = p.ent()
    ent_owners = []
    if p.subject == "homebox":
        for fid, spec in p.types:
            if "/ent/schema/" not in p.files[fid]["data"]["path"]:
                continue
            if not any(not f["Names"] and sym(f["Type"]) == "ent.Schema" for f in spec["Type"]["Fields"]["List"]):
                continue
            name = spec["Name"]["Name"]
            package_dir = name.lower()
            expected_suffix = f"/ent/{package_dir}/{package_dir}.go"
            generated = [
                gf for gf in p.files.values() if gf["data"]["path"].endswith(expected_suffix) and gf["id"] in p.trees
            ]
            if len(generated) != 1:
                continue
            gf = generated[0]
            consts = p.constants[p.package(gf["id"])]
            if "Table" not in consts:
                continue
            table_name = constant(consts["Table"], consts)
            matches = [t for t in tables if t["family"] == "ent" and t["table_name"]["value"] == table_name]
            if len(matches) != 1:
                continue
            owner = {
                "model": name,
                "table": table_name,
                "state": "FRAMEWORK_DERIVED_AND_GENERATED_CORROBORATED",
                "rule": "entc/gen/type.go PackageDir strings.ToLower(t.Name); exact generated Table constant; generated migrate registry join by exact Table.Name",
                "owner": p.witness(fid, spec),
                "generated_table_constant": p.witness(gf["id"], consts["Table"]),
            }
            ent_owners.append(owner)
            matches[0]["authored_owner_mapping"] = owner
    sql = sql_inventory(p)
    sql_calls = []
    for fid, tree in p.trees.items():
        for call in walk(tree, "CallExpr"):
            if sym(call["Fun"]).split(".")[-1] in {
                "Exec",
                "ExecContext",
                "Raw",
                "Sync2",
                "SyncStructs",
                "AutoMigrate",
                "CreateTable",
            }:
                sql_calls.append(
                    {"call": sym(call["Fun"]), "source": p.text(fid, call), "evidence": p.witness(fid, call)}
                )
    # DDL tables are declaration snapshots, never a guessed latest database.
    for i, statement in enumerate(sql):
        for j, table in enumerate(statement["tables"]):
            for column in table["columns"]:
                column["evidence"] = statement["evidence"]
            for fk in table["foreign_keys"]:
                fk["evidence"] = statement["evidence"]
            tables.append(
                {
                    "candidate_id": f"sql:{i}:{j}",
                    "family": "sql",
                    "table_name": {
                        "value": table["name"],
                        "state": "EXPLICIT_SOURCE",
                        "rule": "Balanced SQL CREATE TABLE in statically decoded Go expression",
                        "evidence": statement["evidence"],
                    },
                    "columns": table["columns"],
                    "primary_key": {
                        "state": "EXPLICIT_SOURCE" if table["primary_key"] else "KNOWN_ABSENT_IN_DECLARATION",
                        "columns": table["primary_key"],
                    },
                    "foreign_keys": table["foreign_keys"],
                    "foreign_key_universe": {
                        "state": "COMPLETE_IN_THIS_CREATE_DECLARATION",
                        "count": len(table["foreign_keys"]),
                        "reason": "Subsequent migration mutations or runtime path are not implied",
                    },
                    "owner": statement["evidence"],
                    "owner_role": "SCHEMA_CREATOR_CANDIDATE"
                    if p.subject == "seatsurfing"
                    else "SCHEMA_DECLARATION_SITE_NOT_AUTOMATIC_MODEL_OWNER",
                }
            )
    mapping = []
    for fid in p.files:
        if not p.admitted(fid):
            continue
        owned = list(
            dict.fromkeys(
                t["table_name"]["value"]
                for t in tables
                if t["owner"]["file_id"] == fid
                and t.get("owner_role")
                not in {
                    "GENERATED_CORROBORATION_NOT_ADMITTED_UNIT",
                    "SCHEMA_DECLARATION_SITE_NOT_AUTOMATIC_MODEL_OWNER",
                }
            )
        )
        owned.extend(o["table"] for o in ent_owners if o["owner"]["file_id"] == fid and o["table"] not in owned)
        mapping.append(
            {
                "file_id": fid,
                "path": p.files[fid]["data"]["path"],
                "candidate_tables": owned,
                "cardinality": len(owned),
                "state": "MULTIPLE_MODEL_OWNERS"
                if len(owned) > 1
                else ("MODEL_OWNER" if owned else "OWNERSHIP_NOT_ESTABLISHED"),
                "rule": "Positive ORM model declaration ownership, not query/reference count; no-positive-match does not prove nonpersistent",
            }
        )
    missing = [
        {
            "path": f["data"]["path"],
            "native_pointer": f["pointer"],
            "sha256": f["data"]["sha256"],
            "bytes": f["data"]["byte_length"],
            "reason": "Inventory exists but selected export supplies no source bytes",
        }
        for f in p.files.values()
        if "source_snapshot" not in f
        and (
            f["data"]["path"].endswith(".sql")
            or ("schema" in f["data"]["path"] and f["data"]["path"].endswith(".tmpl"))
        )
    ]
    conflicts = [m for m in mapping if m["cardinality"] > 1]
    dep = read(directory / "DEPENDENCY_BINDINGS.json") if (directory / "DEPENDENCY_BINDINGS.json").exists() else []
    if any(not d["matches_native"] for d in dep):
        raise ValueError("ORM dependency identity not proven")
    result = {
        "format": "GO_DCP_SOURCE_CANDIDATES_V1",
        "status": "NOT_METHOD_INPUT",
        "input_mode": "SOURCE_DERIVED_DECLARED_SCHEMA_CANDIDATES_V1",
        "subject": p.subject,
        "deployed_database_authority": "NOT_ESTABLISHED",
        "native_equivalence": "NOT_ESTABLISHED",
        "consumer_execution": "NOT_RUN",
        "native_members": p.catalog["native_members"],
        "catalog": binding(directory / "catalog.json"),
        "syntax": binding(directory / "syntax.jsonl"),
        "dependency_bindings": binding(directory / "DEPENDENCY_BINDINGS.json") if dep else None,
        "tables": tables,
        "authored_ent_declarations": authored,
        "persistence_candidates": p.candidates,
        "controls": p.controls,
        "sql_statements": sql,
        "file_mapping": mapping,
        "missing_evidence": missing,
        "populations": {
            "source_files": len(p.sources),
            "authored_file_units": len(mapping),
            "struct_declarations": len(p.types),
            "table_declaration_candidates": len(tables),
            "distinct_candidate_names": len({t["table_name"]["value"] for t in tables}),
            "column_candidates": sum(len(t["columns"]) for t in tables),
            "primary_key_columns_in_candidates": sum(len(t["primary_key"]["columns"] or []) for t in tables),
            "explicit_foreign_key_declarations": sum(len(t.get("foreign_keys", [])) for t in tables),
            "association_declarations": sum(len(t.get("relationships", [])) for t in tables),
            "multiple_model_owner_files": len(conflicts),
            "maximum_model_ownership_cardinality": max([m["cardinality"] for m in mapping], default=0),
            "inventory_only_relevant_files": len(missing),
            "complete_effective_table_universe": None,
            "complete_effective_table_universe_reason": "Declared candidates, migration variants and ownership uncertainties are preserved; no partial-population denominator promoted to complete schema",
        },
        "publication": {
            "qualified": False,
            "reason": "Evaluate subject-specific gate evidence; no partial data.json emitted",
        },
    }
    result["schema_controls_and_sql_calls"] = sql_calls
    result["literal_method_bindings"] = p.literal_method_bindings
    result["authored_ent_owner_mappings"] = ent_owners
    result["populations"]["ent_named_schema_owners"] = len(ent_owners)
    result["populations"]["sql_expression_candidates"] = len(sql)
    result["populations"]["sql_create_declarations"] = sum(len(s["tables"]) for s in sql)
    result["populations"]["sql_change_clauses"] = sum(len(s.get("changes", [])) for s in sql)
    result["populations"]["sql_unresolved_expressions"] = sum(
        s["interpretation"] in {"UNRESOLVED_CONSTANT_EXPRESSION", "UNSUPPORTED_SQL_FORM"} for s in sql
    )
    result["populations"]["candidate_dispositions"] = dict(Counter(c["disposition"] for c in p.candidates))
    result["populations"]["schema_call_census"] = dict(Counter(c["call"].split(".")[-1] for c in sql_calls))
    result["rules_and_limitations"] = {
        "source_states": ["EXPLICIT_SOURCE", "FRAMEWORK_DERIVED", "UNAVAILABLE", "CONTRADICTED"],
        "declared_model_scope": "Only authored model declarations and explicit source schema declarations in the selected build; runtime physical database instances/extra tables remain unobservable",
        "gorm": "Names and scalar field/key candidates only under inspected default naming configuration. Associations are separately retained; physical FK synthesis is not asserted. Embedding is supported for the encountered Base component. Legacy sql tags are not gorm primary-key tags.",
        "xorm": "Default SnakeMapper under the bound selected source; all exported fields in tagged/registered model structs. Scalar storage and explicit PK tags; no relationship inferred from an ID suffix.",
        "ent": "All entries in bound generated Tables registry; column-array references, key arrays and init RefTable assignments. Authored Fields/Edges/Mixin/Annotations/Indexes retained and generated PackageDir/Table mapping bound. Generated files are evidence, never admitted units.",
        "sql": "Go raw/quoted string literals, concatenation, selected constant identifiers and int/strconv.Itoa of literal integer constants; SQL CREATE balanced clauses and explicit PK/FK, plus structured ALTER clauses. Unknown calls remain unknown; migration branch ordering is not executed or silently flattened.",
        "utility_files": "No positive model ownership is OWNERSHIP_NOT_ESTABLISHED here. A successor requires an independent closed model-registration census before assigning CONFIRMED_NO_TABLE under that exact relation.",
        "deployed_state": "Always unknown; no database queried or migration executed.",
    }
    result["rules_and_limitations"]["provenance_inheritance"] = (
        "SQL column/key/FK clause values inherit the exact full Go expression witness (which can span multiple literals); literal-method bindings carry any external constant-return source. Ent PK components reference the table declaration plus recorded column arrays; ORM PK components carry field witnesses."
    )
    save(directory / "candidates" / "source-evidence.json", result)
    return result
