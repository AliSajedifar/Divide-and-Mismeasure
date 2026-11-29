"""Independent source/rule/schema reconstruction. Never imports dcp writer."""

import ast
import hashlib
import json

from .dcp_rules import RULE_VERSION, RULES, SOURCE_HASHES, load_binding
from .raw import check, read_json, sha


def encoded(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def tid(raw, boundary, name):
    return (
        "table:"
        + hashlib.sha256(
            encoded(["PY046_DCP_TABLE_V1", raw.subject, raw.git["commit"], boundary, RULE_VERSION, "", name])
        ).hexdigest()
    )


def cid(table, name):
    return "column:" + hashlib.sha256(encoded(["PY046_DCP_COLUMN_V1", table, name])).hexdigest()


def reconstruct(raw, binding):
    check(raw.subject == "lms", "independent DCP rules unavailable for this subject")
    file = next(f for f in raw.bundle["source_files"] if f["path"] == "lms/lmsdb/models.py")
    source = raw.source[file["id"]]
    parsed = ast.parse(source.decode("utf-8"))
    lines = source.splitlines(keepends=True)

    def occurrence(n):
        a = sum(len(x) for x in lines[: n.lineno - 1]) + n.col_offset
        b = sum(len(x) for x in lines[: n.end_lineno - 1]) + n.end_col_offset
        return {
            "file_id": file["id"],
            "path": file["path"],
            "source_sha256": file["sha256"],
            "span": [a, b],
            "text": source[a:b].decode("utf-8"),
        }

    def value(n):
        try:
            return ast.literal_eval(n)
        except (ValueError, TypeError):
            raise ValueError("independent DCP nonliteral mandatory value") from None

    definitions = [x for x in parsed.body if isinstance(x, ast.ClassDef)]
    root = next(x for x in definitions if x.name == "BaseModel")
    imported = {
        a.asname or a.name: (x.module, a.name) for x in parsed.body if isinstance(x, ast.ImportFrom) for a in x.names
    }
    check(
        imported["Model"] == ("playhouse.signals", "Model") and imported["UserMixin"] == ("flask_login", "UserMixin"),
        "independent ORM import binding",
    )
    check([ast.unparse(x) for x in root.bases] == ["Model"], "independent root base")
    root_meta = next(x for x in root.body if isinstance(x, ast.ClassDef) and x.name == "Meta")
    check([ast.unparse(x) for x in root_meta.body] == ["database = database"], "independent inherited options")
    registry = next(
        x
        for x in parsed.body
        if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ALL_MODELS" for t in x.targets)
    )
    check(
        isinstance(registry.value, ast.Call)
        and not registry.value.args
        and isinstance(registry.value.func, ast.Attribute)
        and registry.value.func.attr == "__subclasses__"
        and isinstance(registry.value.func.value, ast.Name)
        and registry.value.func.value.id == "BaseModel",
        "independent registry boundary",
    )
    boundary = {
        "mode": "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS",
        "registry": occurrence(registry),
        "model_source_sha256": file["sha256"],
        "framework_sources": SOURCE_HASHES,
        "schema_namespace": "",
        "namespace_basis": "Peewee Metadata.schema=None; explicit default logical namespace, not a deployed DB name",
        "base_class": occurrence(root),
        "rule_version": RULE_VERSION,
        "implicit_through_models": "included with construction provenance and no exclusive owner",
    }
    boundary_hash = sha(encoded(boundary))
    models = {}
    foreign = []
    joins = []
    for definition in definitions:
        if not any(isinstance(x, ast.Name) and x.id == "BaseModel" for x in definition.bases):
            continue
        check(
            all(isinstance(x, ast.Name) and x.id in {"BaseModel", "UserMixin"} for x in definition.bases),
            "independent mixin closure",
        )
        options = {}
        for member in definition.body:
            if isinstance(member, ast.ClassDef) and member.name == "Meta":
                for item in member.body:
                    check(
                        isinstance(item, ast.Assign)
                        and len(item.targets) == 1
                        and isinstance(item.targets[0], ast.Name),
                        "independent Meta shape",
                    )
                    key = item.targets[0].id
                    check(key in ("table_name", "indexes"), "independent Meta unsupported")
                    options[key] = value(item.value)
        name = options.get("table_name", definition.name.lower())
        table = tid(raw, boundary_hash, name)
        columns = []
        where = occurrence(definition)
        for statement in definition.body:
            if (
                not isinstance(statement, ast.Assign)
                or len(statement.targets) != 1
                or not isinstance(statement.targets[0], ast.Name)
                or not isinstance(statement.value, ast.Call)
            ):
                continue
            name_node = statement.value.func
            kind = ast.unparse(name_node)
            if kind not in {
                "BooleanField",
                "CharField",
                "DateTimeField",
                "ForeignKeyField",
                "IntegerField",
                "TextField",
                "UUIDField",
                "ManyToManyField",
            }:
                check(not kind.endswith("Field"), "independent unbound field")
                continue
            check(imported[kind] == ("peewee", kind), "independent field origin")
            expression = statement.value
            args = {x.arg: x.value for x in expression.keywords}
            check(None not in args, "independent dynamic kwargs")
            field = statement.targets[0].id
            evidence = occurrence(statement)
            if kind == "ManyToManyField":
                check(
                    set(args) <= {"backref", "on_delete", "on_update"}
                    and len(expression.args) == 1
                    and isinstance(expression.args[0], ast.Name),
                    "independent M2M boundary",
                )
                joins.append((definition.name, expression.args[0].id, evidence, args))
                continue
            check(
                set(args)
                <= {
                    "column_name",
                    "null",
                    "primary_key",
                    "unique",
                    "default",
                    "constraints",
                    "choices",
                    "index",
                    "backref",
                    "model",
                    "on_delete",
                    "on_update",
                    "field",
                },
                "independent unsupported field option",
            )

            def opt(key, default):
                return value(args[key]) if key in args else default

            physical = opt(
                "column_name", field + ("_id" if kind == "ForeignKeyField" and not field.endswith("_id") else "")
            )
            column = {
                "id": cid(table, physical),
                "name": physical,
                "field_name": field,
                "constructor": kind,
                "nullable": opt("null", False),
                "primary_key": opt("primary_key", False),
                "unique": opt("unique", False),
                "default_expression": ast.unparse(args["default"]) if "default" in args else None,
                "constraints_expression": ast.unparse(args["constraints"]) if "constraints" in args else None,
                "contributors": [evidence],
                "rules": ["FIELD", "FK"] if kind == "ForeignKeyField" else ["FIELD"],
            }
            columns.append(column)
            if kind == "ForeignKeyField":
                target = expression.args[0] if expression.args else args.get("model")
                check(isinstance(target, ast.Name) and "field" not in args, "independent FK endpoint")
                foreign.append(
                    (table, column["id"], target.id, opt("on_delete", None), opt("on_update", None), evidence)
                )
        pk = [c for c in columns if c["primary_key"]]
        check(len(pk) <= 1 and len({c["name"] for c in columns}) == len(columns), "independent key/column collision")
        if not pk:
            columns = [
                {
                    "id": cid(table, "id"),
                    "name": "id",
                    "field_name": "id",
                    "constructor": "AutoField",
                    "nullable": False,
                    "primary_key": True,
                    "unique": False,
                    "default_expression": None,
                    "constraints_expression": None,
                    "contributors": [where, occurrence(root)],
                    "rules": ["INHERIT_PK", "FIELD"],
                }
            ] + columns
        else:
            columns = pk + [c for c in columns if not c["primary_key"]]
        uniques = [[c["id"]] for c in columns if c["unique"]]
        for names, flag in options.get("indexes", []):
            if flag:
                key = []
                for name in names:
                    matches = [c["id"] for c in columns if name in (c["field_name"], c["name"])]
                    check(len(matches) == 1, "independent unique-key name binding")
                    key.append(matches[0])
                uniques.append(key)
        entities = [
            e
            for e in raw.bundle["entities"]
            if e["kind"] == "TYPE"
            and e["file_id"] == file["id"]
            and e["name"] == definition.name
            and e["span"] == where["span"]
        ]
        check(len(entities) == 1, "independent model native identity")
        models[definition.name] = {
            "id": table,
            "name": options.get("table_name", definition.name.lower()),
            "namespace": "",
            "model_name": definition.name,
            "model_entity_id": entities[0]["id"],
            "columns": columns,
            "primary_key": [c["id"] for c in columns if c["primary_key"]],
            "unique_keys": uniques,
            "owner_file_ids": [file["id"]],
            "contributors": [where],
            "rules": ["TABLE", "INHERIT_PK"],
            "implicit": False,
        }
    tables = list(models.values())
    for left, right, source, args in joins:
        check(left in models and right in models, "independent through endpoints")
        name = models[left]["name"] + "_" + models[right]["name"] + "_through"
        table = tid(raw, boundary_hash, name)
        columns = [
            {
                "id": cid(table, "id"),
                "name": "id",
                "field_name": "id",
                "constructor": "AutoField",
                "nullable": False,
                "primary_key": True,
                "unique": False,
                "default_expression": None,
                "constraints_expression": None,
                "contributors": [source],
                "rules": ["THROUGH", "INHERIT_PK"],
            }
        ]
        for model in (left, right):
            field = model.lower()
            physical = field + "_id"
            columns.append(
                {
                    "id": cid(table, physical),
                    "name": physical,
                    "field_name": field,
                    "constructor": "ForeignKeyField",
                    "nullable": False,
                    "primary_key": False,
                    "unique": False,
                    "default_expression": None,
                    "constraints_expression": None,
                    "contributors": [source],
                    "rules": ["THROUGH", "FK"],
                }
            )
            foreign.append(
                (
                    table,
                    columns[-1]["id"],
                    model,
                    value(args["on_delete"]) if "on_delete" in args else None,
                    value(args["on_update"]) if "on_update" in args else None,
                    source,
                )
            )
        tables.append(
            {
                "id": table,
                "name": name,
                "namespace": "",
                "model_name": left + right + "Through",
                "model_entity_id": None,
                "columns": columns,
                "primary_key": [columns[0]["id"]],
                "unique_keys": [[c["id"] for c in columns[1:]]],
                "owner_file_ids": [],
                "contributors": [source],
                "rules": ["THROUGH"],
                "implicit": True,
            }
        )
    relationships = []
    for origin, column, model, delete, update, source in foreign:
        check(model in models, "independent target model registry")
        target = models[model]
        relationships.append(
            {
                "id": "fk:" + sha(encoded([origin, column, target["id"], target["primary_key"]])),
                "source_table": origin,
                "source_columns": [column],
                "target_table": target["id"],
                "target_columns": target["primary_key"],
                "target_key_kind": "PRIMARY_KEY",
                "on_delete": delete,
                "on_update": update,
                "contributors": [source],
                "rules": ["FK"],
            }
        )
    tables.sort(key=lambda t: (t["namespace"].encode("utf-8"), t["name"].encode("utf-8"), t["id"].encode("utf-8")))
    relationships.sort(key=lambda r: r["id"])
    selected = {t["model_entity_id"] for t in tables if t["model_entity_id"]}
    candidates = []
    for e in raw.bundle["entities"]:
        if e["kind"] != "TYPE":
            continue
        f = raw.files[e["file_id"]]
        candidates.append(
            {
                "id": e["id"],
                "name": e["name"],
                "file_id": f["id"],
                "path": f["path"],
                "role": f["role"],
                "span": e["span"],
                "disposition": "SELECTED_LOGICAL_MODEL"
                if e["id"] in selected
                else "OUTSIDE_EXPLICIT_SOURCE_REGISTRY_NOT_A_NONRELATIONSHIP_CLAIM",
                "source_sha256": f["sha256"],
            }
        )
    return {
        "boundary": boundary,
        "boundary_digest": boundary_hash,
        "tables": tables,
        "relationships": relationships,
        "candidate_inventory": candidates,
        "rules": RULES,
        "unresolved_mandatory": [],
        "known_empty_semantics": "Empty relationship/key/owner sets only within this closed selected source registry",
        "native_recognition": "UNCHANGED; UNKNOWN remains native UNKNOWN",
        "deployment_schema": None,
        "method_execution": False,
    }


def verify_dcp(root, raw, expected):
    pointer = read_json(root / "dcp-binding.json")
    binding = load_binding(pointer["path"], raw)
    check(pointer["subject_binding"] == binding, "DCP dependency binding changed")
    if raw.subject in ("ralph", "bytedeck", "inventree"):
        from .dcp_django_process import source_worker

        source_worker(raw, pointer["path"], "verify", root / "schema-evidence.json")
        schema = read_json(root / "schema-evidence.json")
    elif raw.subject == "llemr":
        from .dcp_llemr_verify import audit_schema

        schema = read_json(root / "schema-evidence.json")
        audit_schema(raw, binding, schema, complete=True)
    else:
        schema = reconstruct(raw, binding)
    check(read_json(root / "schema-evidence.json") == schema, "independent schema/rules/contributors/candidates")
    check(
        read_json(root / "data.json") == {t["id"]: t for t in schema["tables"]},
        "independent tables/columns/ordered keys",
    )
    check(
        read_json(root / "relationships.json") == schema["relationships"], "independent explicit FK endpoint/provenance"
    )
    check(read_json(root / "table-order.json") == [t["id"] for t in schema["tables"]], "independent table order")
    ownership = []
    for unit in expected.units:
        owners = [table["id"] for table in schema["tables"] if unit["file_id"] in table["owner_file_ids"]]
        ownership.append(
            {
                "id": unit["id"],
                "file_id": unit["file_id"],
                "table_ids": owners,
                "ownership_state": "KNOWN",
                "labels": None,
                "constraint_state": "NOT_EXECUTED",
            }
        )
    check(read_json(root / "file-ownership.json") == ownership, "independent complete zero/one/many ownership")
    check(
        read_json(root / "source-structure-reference.json")
        == {
            "layer": "C",
            "unit_ids": [u["id"] for u in expected.units],
            "contributions": [c for c in expected.contributions if c["question"] == "CALLABLE_DECLARATION"],
            "native_bundle_sha256": raw.binding["input_members"][f"subjects/{raw.subject}/semantic-bundle.json"][
                "sha256"
            ],
        },
        "DCP source graph binding",
    )
