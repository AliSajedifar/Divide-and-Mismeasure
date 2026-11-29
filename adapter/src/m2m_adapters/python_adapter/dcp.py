"""Finite source-declared logical ORM interpretation, without framework execution."""

import ast
from pathlib import Path

from ..core.serialization import write_json
from .dcp_rules import RULE_VERSION, RULES, SOURCE_HASHES, column_id, compact, load_binding, table_id
from .raw import check, sha


class EvidenceBarrier(ValueError):
    def __init__(self, details):
        self.details = details
        super().__init__("mandatory source-declared DCP evidence remains incomplete")


def anchor(f, node, data):
    offsets = [0]
    for line in data.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    span = [offsets[node.lineno - 1] + node.col_offset, offsets[node.end_lineno - 1] + node.end_col_offset]
    return {
        "file_id": f["id"],
        "path": f["path"],
        "source_sha256": f["sha256"],
        "span": span,
        "text": data[span[0] : span[1]].decode("utf-8"),
    }


def literal(node, label):
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        raise EvidenceBarrier(
            [{"datum": label, "expression": ast.unparse(node), "state": "NON_LITERAL_SCHEMA_VALUE"}]
        ) from None


def inventory(raw):
    """All native TYPE candidates remain enumerable; no easy-model pruning."""
    result = []
    for e in raw.bundle["entities"]:
        if e["kind"] == "TYPE":
            f = raw.files[e["file_id"]]
            result.append(
                {
                    "id": e["id"],
                    "name": e["name"],
                    "file_id": f["id"],
                    "path": f["path"],
                    "role": f["role"],
                    "span": e["span"],
                    "disposition": "REQUIRES_MODEL_BOUNDARY_AND_ANCESTRY_PROOF",
                    "source_sha256": f["sha256"],
                }
            )
    return result


def derive_peewee(raw, binding):
    file = next(f for f in raw.files.values() if f["path"] == "lms/lmsdb/models.py")
    data = raw.source[file["id"]]
    tree = ast.parse(data.decode("utf-8"))
    classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    imports = {
        a.asname or a.name: (n.module, a.name) for n in tree.body if isinstance(n, ast.ImportFrom) for a in n.names
    }
    check(
        imports.get("Model") == ("playhouse.signals", "Model")
        and imports.get("UserMixin") == ("flask_login", "UserMixin"),
        "LMS base provenance",
    )
    registry = next(
        (
            n
            for n in tree.body
            if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ALL_MODELS" for t in n.targets)
        ),
        None,
    )
    check(
        registry is not None and ast.unparse(registry.value) == "BaseModel.__subclasses__()",
        "LMS declared registry boundary",
    )
    base = classes["BaseModel"]
    check([ast.unparse(x) for x in base.bases] == ["Model"], "LMS base ancestry")
    base_meta = next(n for n in base.body if isinstance(n, ast.ClassDef) and n.name == "Meta")
    check([ast.unparse(n) for n in base_meta.body] == ["database = database"], "LMS base options changed")
    selected = [n for n in classes.values() if any(isinstance(b, ast.Name) and b.id == "BaseModel" for b in n.bases)]
    for n in selected:
        check(
            all(isinstance(b, ast.Name) and b.id in ("BaseModel", "UserMixin") for b in n.bases),
            "unsupported LMS mixin",
        )
    # A source registry is the logical boundary; other native declarations remain context, not non-model verdicts.
    boundary = {
        "mode": "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS",
        "registry": anchor(file, registry, data),
        "model_source_sha256": file["sha256"],
        "framework_sources": SOURCE_HASHES,
        "schema_namespace": "",
        "namespace_basis": "Peewee Metadata.schema=None; explicit default logical namespace, not a deployed DB name",
        "base_class": anchor(file, base, data),
        "rule_version": RULE_VERSION,
        "implicit_through_models": "included with construction provenance and no exclusive owner",
    }
    bd = sha(compact(boundary))
    tables = []
    pending = []
    m2m = []
    candidate_rows = inventory(raw)
    allowed = {
        "BooleanField",
        "CharField",
        "DateTimeField",
        "ForeignKeyField",
        "IntegerField",
        "TextField",
        "UUIDField",
        "ManyToManyField",
    }
    selected_names = {n.name for n in selected}
    for cls in selected:
        entity = next(
            e
            for e in raw.entities.values()
            if e["kind"] == "TYPE"
            and e["file_id"] == file["id"]
            and e["name"] == cls.name
            and e["span"] == anchor(file, cls, data)["span"]
        )
        options = {}
        for sub in cls.body:
            if isinstance(sub, ast.ClassDef) and sub.name == "Meta":
                for assignment in sub.body:
                    check(
                        isinstance(assignment, ast.Assign)
                        and len(assignment.targets) == 1
                        and isinstance(assignment.targets[0], ast.Name),
                        "nonliteral Meta syntax",
                    )
                    key = assignment.targets[0].id
                    if key not in ("table_name", "indexes"):
                        raise EvidenceBarrier([{"model": cls.name, "option": key, "state": "RULE_NOT_IMPLEMENTED"}])
                    options[key] = literal(assignment.value, cls.name + ".Meta." + key)
        name = options.get("table_name", cls.name.lower())
        tid = table_id(raw.subject, raw.git["commit"], bd, "", name)
        source = anchor(file, cls, data)
        columns = []
        for assignment in cls.body:
            if (
                not isinstance(assignment, ast.Assign)
                or len(assignment.targets) != 1
                or not isinstance(assignment.targets[0], ast.Name)
                or not isinstance(assignment.value, ast.Call)
            ):
                continue
            call = assignment.value
            constructor = ast.unparse(call.func)
            if constructor not in allowed:
                if constructor.endswith("Field"):
                    raise EvidenceBarrier(
                        [
                            {
                                "model": cls.name,
                                "constructor": constructor,
                                "source": anchor(file, assignment, data),
                                "state": "UNBOUND_FIELD_CONSTRUCTOR",
                            }
                        ]
                    )
                continue
            check(imports.get(constructor) == ("peewee", constructor), "field import provenance")
            fname = assignment.targets[0].id
            where = anchor(file, assignment, data)
            kw = {x.arg: x.value for x in call.keywords}
            check(None not in kw, "dynamic field kwargs")
            if constructor == "ManyToManyField":
                if set(kw) - {"backref", "on_delete", "on_update"}:
                    raise EvidenceBarrier([{"source": where, "state": "EXPLICIT_THROUGH_OR_OPTION_UNIMPLEMENTED"}])
                check(len(call.args) == 1 and isinstance(call.args[0], ast.Name), "M2M endpoint expression")
                m2m.append((cls.name, call.args[0].id, where, kw))
                continue
            if set(kw) - {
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
            }:
                raise EvidenceBarrier(
                    [
                        {
                            "source": where,
                            "state": "UNIMPLEMENTED_FIELD_OPTION",
                            "options": sorted(
                                set(kw)
                                - {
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
                                }
                            ),
                        }
                    ]
                )

            def option(key, default):
                return literal(kw[key], fname + "." + key) if key in kw else default

            colname = option(
                "column_name", fname if constructor != "ForeignKeyField" or fname.endswith("_id") else fname + "_id"
            )
            col = {
                "id": column_id(tid, colname),
                "name": colname,
                "field_name": fname,
                "constructor": constructor,
                "nullable": option("null", False),
                "primary_key": option("primary_key", False),
                "unique": option("unique", False),
                "default_expression": ast.unparse(kw["default"]) if "default" in kw else None,
                "constraints_expression": ast.unparse(kw["constraints"]) if "constraints" in kw else None,
                "contributors": [where],
                "rules": ["FIELD", "FK"] if constructor == "ForeignKeyField" else ["FIELD"],
            }
            columns.append(col)
            if constructor == "ForeignKeyField":
                target = call.args[0] if call.args else kw.get("model")
                check(isinstance(target, ast.Name) and target.id in selected_names, "FK model outside proven registry")
                if "field" in kw:
                    raise EvidenceBarrier([{"source": where, "state": "EXPLICIT_REFERENCED_FIELD_UNIMPLEMENTED"}])
                pending.append((tid, col["id"], target.id, option("on_delete", None), option("on_update", None), where))
        check(len({c["name"] for c in columns}) == len(columns), "column name collision")
        primary = [c for c in columns if c["primary_key"]]
        if not primary:
            columns.insert(
                0,
                {
                    "id": column_id(tid, "id"),
                    "name": "id",
                    "field_name": "id",
                    "constructor": "AutoField",
                    "nullable": False,
                    "primary_key": True,
                    "unique": False,
                    "default_expression": None,
                    "constraints_expression": None,
                    "contributors": [source, anchor(file, base, data)],
                    "rules": ["INHERIT_PK", "FIELD"],
                },
            )
        else:
            check(len(primary) == 1, "multiple field primary keys")
            columns.sort(key=lambda c: not c["primary_key"])
        unique = [[c["id"]] for c in columns if c["unique"]]
        for names, is_unique in options.get("indexes", ()):
            if is_unique:
                unique.append([next(c["id"] for c in columns if c["name"] == n or c["field_name"] == n) for n in names])
        tables.append(
            {
                "id": tid,
                "name": name,
                "namespace": "",
                "model_name": cls.name,
                "model_entity_id": entity["id"],
                "columns": columns,
                "primary_key": [c["id"] for c in columns if c["primary_key"]],
                "unique_keys": unique,
                "owner_file_ids": [file["id"]],
                "contributors": [source],
                "rules": ["TABLE", "INHERIT_PK"],
                "implicit": False,
            }
        )
    by_model = {t["model_name"]: t for t in tables}
    for lhs, rhs, where, kw in m2m:
        check(rhs in by_model, "M2M target absent")
        a, b = by_model[lhs], by_model[rhs]
        name = a["name"] + "_" + b["name"] + "_through"
        tid = table_id(raw.subject, raw.git["commit"], bd, "", name)
        cols = [
            {
                "id": column_id(tid, "id"),
                "name": "id",
                "field_name": "id",
                "constructor": "AutoField",
                "nullable": False,
                "primary_key": True,
                "unique": False,
                "default_expression": None,
                "constraints_expression": None,
                "contributors": [where],
                "rules": ["THROUGH", "INHERIT_PK"],
            }
        ]
        for model in (a, b):
            fname = model["model_name"].lower()
            c = {
                "id": column_id(tid, fname + "_id"),
                "name": fname + "_id",
                "field_name": fname,
                "constructor": "ForeignKeyField",
                "nullable": False,
                "primary_key": False,
                "unique": False,
                "default_expression": None,
                "constraints_expression": None,
                "contributors": [where],
                "rules": ["THROUGH", "FK"],
            }
            cols.append(c)
            pending.append(
                (
                    tid,
                    c["id"],
                    model["model_name"],
                    literal(kw["on_delete"], "M2M delete") if "on_delete" in kw else None,
                    literal(kw["on_update"], "M2M update") if "on_update" in kw else None,
                    where,
                )
            )
        tables.append(
            {
                "id": tid,
                "name": name,
                "namespace": "",
                "model_name": lhs + rhs + "Through",
                "model_entity_id": None,
                "columns": cols,
                "primary_key": [cols[0]["id"]],
                "unique_keys": [[c["id"] for c in cols[1:]]],
                "owner_file_ids": [],
                "contributors": [where],
                "rules": ["THROUGH"],
                "implicit": True,
            }
        )
    relationships = []
    for st, sc, target, delete, update, where in pending:
        t = by_model[target]
        relationships.append(
            {
                "id": "fk:" + sha(compact([st, sc, t["id"], t["primary_key"]])),
                "source_table": st,
                "source_columns": [sc],
                "target_table": t["id"],
                "target_columns": t["primary_key"],
                "target_key_kind": "PRIMARY_KEY",
                "on_delete": delete,
                "on_update": update,
                "contributors": [where],
                "rules": ["FK"],
            }
        )
    tables.sort(key=lambda t: (t["namespace"].encode(), t["name"].encode(), t["id"].encode()))
    relationships.sort(key=lambda r: r["id"])
    known = {t["model_entity_id"] for t in tables if t["model_entity_id"]}
    for row in candidate_rows:
        row["disposition"] = (
            "SELECTED_LOGICAL_MODEL"
            if row["id"] in known
            else "OUTSIDE_EXPLICIT_SOURCE_REGISTRY_NOT_A_NONRELATIONSHIP_CLAIM"
        )
    return {
        "boundary": boundary,
        "boundary_digest": bd,
        "tables": tables,
        "relationships": relationships,
        "candidate_inventory": candidate_rows,
        "rules": RULES,
        "unresolved_mandatory": [],
        "known_empty_semantics": "Empty relationship/key/owner sets only within this closed selected source registry",
        "native_recognition": "UNCHANGED; UNKNOWN remains native UNKNOWN",
        "deployment_schema": None,
        "method_execution": False,
    }


def django_barriers(raw, binding):
    rows = inventory(raw)
    settings = []
    constructors = []
    for f in raw.files.values():
        path = f["path"]
        data = raw.source[f["id"]]
        if f["role"] == "CONFIGURATION" or "settings" in path or path.endswith("apps.py"):
            for i, line in enumerate(data.decode("utf-8").splitlines(), 1):
                if any(
                    x in line
                    for x in (
                        "AUTH_USER_MODEL",
                        "DEFAULT_AUTO_FIELD",
                        "INSTALLED_APPS",
                        "SHARED_APPS",
                        "TENANT_APPS",
                        "PLUGINS",
                        "PLUGIN_ENABLED",
                    )
                ):
                    settings.append(
                        {
                            "file_id": f["id"],
                            "path": path,
                            "source_sha256": f["sha256"],
                            "line": i,
                            "text": line.strip(),
                        }
                    )
        if "/migrations/" in path or f["role"] == "TEST" or not (path.endswith("models.py") or "/models/" in path):
            continue
        try:
            tree = ast.parse(data.decode("utf-8"))
        except SyntaxError as e:
            constructors.append(
                {"path": path, "state": "SYNTAX_NOT_SUPPORTED_BY_NUMERICAL_INTERPRETER", "detail": str(e)}
            )
            continue
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            for n in cls.body:
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                    constructors.append(
                        {
                            "model_syntax": cls.name,
                            "constructor_expression": ast.unparse(n.value.func),
                            "source": anchor(f, n, data),
                            "state": "REQUIRES_COMPLETE_VERSIONED_ANCESTRY_STORAGE_AND_APP_INTERPRETATION",
                        }
                    )
    return {
        "subject": raw.subject,
        "state": "DCP_IMPLEMENTATION_AND_EVIDENCE_CLOSURE_INCOMPLETE",
        "configuration_binding": binding,
        "candidate_inventory": rows,
        "settings_source_observations": settings,
        "field_constructor_observations": constructors,
        "barriers": [
            {
                "datum": "Complete selected current Django app/model/default/custom-field closure",
                "state": "INTERPRETER_RULES_NOT_COMPLETE",
                "scope": "all enumerated native TYPE candidates; no easy-model subset published",
            },
            {
                "datum": "External installed-app/generated-model tables and all exact ordered endpoints/owners",
                "state": "ADDITIONAL_BOUND_DEPENDENCIES_AND_INTERPRETATION_REQUIRED",
                "subject_specific": {
                    "inventree": "plugin registration, Money/MPTT/custom fields and configured allauth/OTP/oauth/etc model sources",
                    "ralph": "abstract/proxy/multi-table inheritance, custom fields and ContentType/auth/RalphUser closure",
                    "bytedeck": "shared vs logical tenant namespace, TenantMixin/DomainMixin, custom fields and all declared installed apps",
                    "llemr": "HistoricalRecords generated models, auth/group and current app model closure",
                }[raw.subject],
            },
        ],
        "known_table_count": None,
        "known_relationship_count": None,
        "native_facts_mutated": False,
        "actual_emitted_input": False,
        "resume_action": "Complete and independently verify the finite Django rules for the enumerated constructs and exact configured external models; bind remaining pinned sources; keep the same adopted boundary and all candidates.",
    }


def write_dcp(root, raw, projection, binding_path):
    if binding_path is None:
        raise EvidenceBarrier([{"state": "DCP_BINDING_NOT_SUPPLIED", "subject": raw.subject}])
    binding = load_binding(binding_path, raw)
    if raw.subject in ("ralph", "bytedeck", "inventree"):
        from .dcp_django_process import source_worker
        from .raw import read_json

        source_worker(raw, binding_path, "derive", root / "schema-evidence.json")
        schema = read_json(root / "schema-evidence.json")
    elif raw.subject == "llemr":
        from .dcp_llemr_complete import derive

        schema = derive(raw, binding)
    else:
        schema = derive_peewee(raw, binding)
    write_json(root / "dcp-binding.json", {"path": str(Path(binding_path).resolve()), "subject_binding": binding})
    write_json(root / "data.json", {t["id"]: t for t in schema["tables"]})
    write_json(root / "relationships.json", schema["relationships"])
    write_json(root / "schema-evidence.json", schema)
    write_json(root / "table-order.json", [t["id"] for t in schema["tables"]])
    owners = [
        {
            "id": u["id"],
            "file_id": u["file_id"],
            "table_ids": [t["id"] for t in schema["tables"] if u["file_id"] in t["owner_file_ids"]],
            "ownership_state": "KNOWN",
            "labels": None,
            "constraint_state": "NOT_EXECUTED",
        }
        for u in projection.units
    ]
    write_json(root / "file-ownership.json", owners)
    write_json(
        root / "source-structure-reference.json",
        {
            "layer": "C",
            "unit_ids": [u["id"] for u in projection.units],
            "contributions": [r for r in projection.contributions if r["question"] == "CALLABLE_DECLARATION"],
            "native_bundle_sha256": raw.binding["input_members"][f"subjects/{raw.subject}/semantic-bundle.json"][
                "sha256"
            ],
        },
    )
