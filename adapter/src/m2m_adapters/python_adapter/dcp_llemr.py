"""Finite, non-executing LLEMR Django declaration interpretation.

Intermediate declarations are never publishable DCP schemas. Unsupported model
construction or a missing independent proof remains a mandatory barrier.
"""

import ast
from copy import deepcopy

from .dcp_django_source import RULE_VERSION, framework_bytes, rule_proofs
from .dcp_rules import compact
from .raw import check, sha

BUILTIN_FIELDS = frozenset(
    "AutoField BigAutoField BooleanField CharField DateField DateTimeField DecimalField DurationField EmailField FileField FloatField GenericIPAddressField IntegerField PositiveIntegerField PositiveSmallIntegerField SmallIntegerField TextField TimeField URLField ForeignKey OneToOneField ManyToManyField".split()
)
STORAGE_OPTIONS = frozenset(
    "db_column primary_key unique null to_field db_constraint through through_fields db_table parent_link".split()
)
EXTERNAL_MODEL_MODULES = {
    "Django": [
        "django.contrib.auth.models",
        "django.contrib.auth.base_user",
        "django.contrib.contenttypes.models",
        "django.contrib.sessions.models",
        "django.contrib.sessions.base_session",
        "django.contrib.sites.models",
        "django.contrib.admin.models",
    ],
    "django-allauth": ["allauth.account.models", "allauth.socialaccount.models"],
    "django-admin-sortable": ["adminsortable.models"],
    "djangorestframework": ["rest_framework.authtoken.models"],
}


def location(source, node):
    data = source["data"]
    lines = data.splitlines(keepends=True)
    start = sum(map(len, lines[: node.lineno - 1])) + node.col_offset
    end = sum(map(len, lines[: node.end_lineno - 1])) + node.end_col_offset
    return {
        "path": source["path"],
        "file_id": source["file_id"],
        "source_sha256": source["sha256"],
        "span": [start, end],
        "text": data[start:end].decode("utf-8"),
        **(
            {
                "distribution": source["distribution"],
                "version": source["version"],
                "artifact_sha256": source["artifact_sha256"],
            }
            if source["file_id"] is None
            else {}
        ),
    }


def qualify(node, module, imports):
    text = ast.unparse(node)
    head, dot, tail = text.partition(".")
    return imports.get(head, module + "." + head) + (dot + tail if dot else "")


def import_names(tree, module):
    result = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                result[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            parts = module.split(".")[: -node.level] if node.level else []
            prefix = ".".join(parts + ([node.module] if node.module else []))
            for alias in node.names:
                result[alias.asname or alias.name] = prefix + "." + alias.name
    return result


def schema_literal(node, constants, source):
    expression = ast.unparse(node)
    if expression in constants:
        return constants[expression]
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        raise ValueError(
            "mandatory Django schema expression unbound: " + expression + " at " + source["path"]
        ) from None


def read_declarations(source, module, constants):
    """Writer enumeration; all direct assignment occurrences and overwrites survive."""
    tree = ast.parse(source["data"].decode("utf-8"))
    imports = import_names(tree, module)
    result = []
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        assignments, overwritten, meta = {}, [], {}
        meta_nodes = [n for n in cls.body if isinstance(n, ast.ClassDef) and n.name == "Meta"]
        if meta_nodes:
            for item in meta_nodes[:-1]:
                overwritten.append(
                    {
                        "name": "Meta",
                        "source": location(source, item),
                        "disposition": "OVERWRITTEN_CLASS_NAMESPACE_BINDING",
                    }
                )
            pending = list(meta_nodes[-1].body)
            while pending:
                item = pending.pop(0)
                if isinstance(item, ast.If):
                    expression = ast.unparse(item.test)
                    check(expression in constants, "unbound Meta branch: " + expression)
                    pending[:0] = item.body if constants[expression] else item.orelse
                elif isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name):
                    key = item.targets[0].id
                    if key in {
                        "abstract",
                        "proxy",
                        "db_table",
                        "app_label",
                        "unique_together",
                        "swappable",
                        "managed",
                        "constraints",
                        "order_with_respect_to",
                    }:
                        meta[key] = schema_literal(item.value, constants, source)
                elif not isinstance(item, (ast.Expr, ast.Pass)):
                    raise ValueError("uninterpreted Meta construction in " + module + "." + cls.name)
        for item in cls.body:
            if isinstance(item, ast.Assign):
                if len(item.targets) != 1 or not isinstance(item.targets[0], ast.Name):
                    continue
                name = item.targets[0].id
                if name in assignments:
                    overwritten.append(
                        {
                            "name": name,
                            "source": location(source, assignments[name]),
                            "disposition": "OVERWRITTEN_CLASS_NAMESPACE_BINDING",
                        }
                    )
                assignments[name] = item
            elif isinstance(item, (ast.If, ast.For, ast.While, ast.With, ast.Try, ast.AnnAssign)):
                raise ValueError("conditional/dynamic class namespace needs a rule: " + module + "." + cls.name)
        fields, history, other = [], [], []
        for name, item in assignments.items():
            value = item.value
            if not isinstance(value, ast.Call):
                continue
            constructor = qualify(value.func, module, imports)
            kind = constructor.removeprefix("django.db.models.")
            if constructor == "allauth.socialaccount.fields.JSONField":
                kind = "TextField"
            if constructor == "simple_history.models.HistoricalRecords":
                check(not value.args and not value.keywords, "custom HistoricalRecords options unimplemented")
                history.append(location(source, item))
            elif kind in BUILTIN_FIELDS:
                check(all(k.arg is not None for k in value.keywords), "dynamic field kwargs")
                kwargs = {k.arg: k.value for k in value.keywords}
                structural = {
                    k: schema_literal(v, constants, source)
                    for k, v in kwargs.items()
                    if k in STORAGE_OPTIONS and k != "to"
                }
                target = value.args[0] if value.args else kwargs.get("to")
                if kind in ("ForeignKey", "OneToOneField", "ManyToManyField"):
                    check(target is not None, "missing relation target")
                    expression = ast.unparse(target)
                    if expression in (
                        "settings.AUTH_USER_MODEL",
                        "get_user_model()",
                        "allauth_app_settings.USER_MODEL",
                        "allauth.app_settings.USER_MODEL",
                    ):
                        endpoint = constants["AUTH_USER_MODEL"]
                    elif isinstance(target, ast.Constant) and isinstance(target.value, str):
                        endpoint = target.value
                    else:
                        endpoint = qualify(target, module, imports)
                else:
                    endpoint = None
                fields.append(
                    {
                        "name": name,
                        "kind": kind,
                        "constructor": constructor,
                        "options": structural,
                        "target": endpoint,
                        "on_delete": ast.unparse(kwargs["on_delete"])
                        if "on_delete" in kwargs
                        else (
                            ast.unparse(value.args[1])
                            if kind in ("ForeignKey", "OneToOneField") and len(value.args) > 1
                            else None
                        ),
                        "default_expression": ast.unparse(kwargs["default"]) if "default" in kwargs else None,
                        "contributors": [location(source, item)],
                        "rules": ["FIELD_COLUMN_DEFAULTS", "COLUMN_NAME"]
                        + (["FK_AND_ONE_TO_ONE"] if endpoint else [])
                        + (["ALLAUTH_JSON_TEXT"] if constructor == "allauth.socialaccount.fields.JSONField" else []),
                    }
                )
            else:
                other.append({"name": name, "constructor": constructor, "source": location(source, item)})
        result.append(
            {
                "qualified_name": module + "." + cls.name,
                "name": cls.name,
                "module": module,
                "bases": [qualify(b, module, imports) for b in cls.bases],
                "meta": meta,
                "fields": fields,
                "history": history,
                "other_constructors": other,
                "overwritten": overwritten,
                "contributors": [location(source, cls)],
            }
        )
    return result


def source_inputs(raw, binding):
    sources = framework_bytes(binding)
    native = {
        f["path"]: {"data": raw.source[f["id"]], "path": f["path"], "sha256": f["sha256"], "file_id": f["id"]}
        for f in raw.files.values()
    }
    return native, sources


def declaration_interpretation(raw, binding):
    native, external = source_inputs(raw, binding)
    base = ast.parse(native["config/settings/base.py"]["data"])
    values = {}
    settings_evidence = []
    for node in base.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            continue
        name = node.targets[0].id
        if name in {"DEFAULT_AUTO_FIELD", "AUTH_USER_MODEL", "DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS"}:
            values[name] = ast.literal_eval(node.value)
            settings_evidence.append(location(native["config/settings/base.py"], node))
    check(
        values["DEFAULT_AUTO_FIELD"] == "django.db.models.AutoField" and values["AUTH_USER_MODEL"] == "users.User",
        "LLEMR selected settings changed",
    )
    # These explicit finite constants are source/default interpretations, never runtime observations.
    constants = {
        "AUTH_USER_MODEL": values["AUTH_USER_MODEL"],
        "app_settings.UNIQUE_EMAIL": True,
        "not app_settings.UNIQUE_EMAIL": False,
        "'rest_framework.authtoken' not in settings.INSTALLED_APPS": False,
        "'rest_framework.authtoken' in settings.INSTALLED_APPS": True,
    }
    forbidden = ("ACCOUNT_UNIQUE_EMAIL", "ALLAUTH_SETTING_GETTER", "SIMPLE_HISTORY_")
    for path, source in native.items():
        if path.startswith("config/settings/"):
            check(
                not any(token in source["data"].decode() for token in forbidden),
                "history/allauth configuration override requires interpretation",
            )
    declarations = []
    module_sources = {}
    modules = []
    for app in values["LOCAL_APPS"]:
        module = app.split(".apps.")[0] + ".models"
        path = module.replace(".", "/") + ".py"
        modules.append(
            {
                "module": module,
                "state": "SOURCE_MODEL_MODULE" if path in native else "NO_NATIVE_MODEL_MODULE_IN_SELECTED_SNAPSHOT",
                "source_sha256": native[path]["sha256"] if path in native else None,
            }
        )
        if path in native:
            module_sources[module] = native[path]
            declarations += read_declarations(native[path], module, constants)
    for dist, names in EXTERNAL_MODEL_MODULES.items():
        for module in names:
            source = external[(dist, module.replace(".", "/") + ".py")]
            module_sources[module] = source
            declarations += read_declarations(source, module, constants)
            modules.append(
                {"module": module, "state": "BOUND_EXTERNAL_MODEL_OR_BASE_MODULE", "source_sha256": source["sha256"]}
            )
    by_name = {d["qualified_name"]: d for d in declarations}
    check(len(by_name) == len(declarations), "duplicate current Django declaration")
    model_names = {"django.db.models.Model"}
    changed = True
    while changed:
        previous = len(model_names)
        model_names |= {d["qualified_name"] for d in declarations if any(b in model_names for b in d["bases"])}
        changed = previous != len(model_names)
    effective = {}

    def inherit(name, active=()):
        if name == "django.db.models.Model":
            return []
        check(name not in active, "Django model ancestry cycle")
        if name in effective:
            return deepcopy(effective[name])
        d = by_name[name]
        fields = {f["name"]: deepcopy(f) for f in d["fields"]}
        for parent in d["bases"]:
            check(parent in model_names, "unproven model mixin: " + parent)
            if parent == "django.db.models.Model":
                continue
            pd = by_name[parent]
            if not pd["meta"].get("abstract", False):
                check(d["meta"].get("proxy", False), "multi-table inheritance requires a rule")
            for field in inherit(parent, active + (name,)):
                fields.setdefault(field["name"], field)
        effective[name] = sorted(fields.values(), key=lambda f: f["name"].encode())
        return deepcopy(effective[name])

    for d in declarations:
        if d["qualified_name"] in model_names:
            d["effective_fields"] = inherit(d["qualified_name"])
            d["disposition"] = (
                "ABSTRACT_MODEL"
                if d["meta"].get("abstract", False)
                else (
                    "PROXY_MODEL"
                    if d["meta"].get("proxy", False)
                    else (
                        "SWAPPED_OUT_MODEL"
                        if d["meta"].get("swappable") == "AUTH_USER_MODEL"
                        else "CURRENT_LOGICAL_MODEL_DECLARATION"
                    )
                )
            )
        else:
            d["disposition"] = "NOT_IN_PROVEN_MODEL_ANCESTRY; NOT_A_NATIVE_RECOGNITION_CHANGE"
    # Bound import/source order determines Field.creation_counter order; copied
    # abstract fields keep it. No target application is imported to obtain it.
    order, visited = [], set()

    def visit(module):
        if module in visited or module not in module_sources:
            return
        visited.add(module)
        source = module_sources[module]
        tree = ast.parse(source["data"])
        imports = import_names(tree, module)
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    target = imports[alias.asname or alias.name.split(".")[0]]
                    candidates = [m for m in module_sources if target == m or target.startswith(m + ".")]
                    if candidates:
                        visit(max(candidates, key=len))
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, ast.Assign) and isinstance(item.value, ast.Call):
                        loc = location(source, item)
                        order.append([loc["source_sha256"], loc["span"]])

    starts = [
        "django.contrib.auth.models",
        "django.contrib.contenttypes.models",
        "django.contrib.sessions.models",
        "django.contrib.sites.models",
        "django.contrib.admin.models",
        "allauth.account.models",
        "allauth.socialaccount.models",
        "rest_framework.authtoken.models",
        "adminsortable.models",
    ]
    starts += [a.split(".apps.")[0] + ".models" for a in values["LOCAL_APPS"]]
    for module in starts:
        visit(module)
    check(visited == set(module_sources), "unvisited model source module")
    return {
        "subject": raw.subject,
        "rule_version": RULE_VERSION,
        "settings": values,
        "settings_contributors": settings_evidence,
        "module_inventory": modules,
        "declarations": declarations,
        "field_construction_order": order,
        "rules": rule_proofs(external),
        "state": "INTERMEDIATE_DECLARATIONS_NOT_A_PUBLISHED_SCHEMA",
        "native_facts_mutated": False,
        "method_execution": False,
        "table_population": None,
        "relationship_population": None,
    }


def schema_from_declarations(raw, facts):
    """Writer schema construction. The separate verifier must reconstruct it."""
    check(facts["rule_version"] == RULE_VERSION, "Django rule version")
    boundary = {
        "mode": "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS",
        "profile": "source WSGI production default; no environment overrides or deployed state claimed",
        "settings": facts["settings"],
        "settings_contributors": facts["settings_contributors"],
        "module_inventory": facts["module_inventory"],
        "rule_version": RULE_VERSION,
        "namespace": "",
        "namespace_basis": "explicit default logical namespace, not a physical PostgreSQL search_path",
        "column_order": "bound Field creation order; inherited copies retain counters, implicit AutoField first; history transforms preserve/copy counters as declared",
    }
    bd = sha(compact(boundary))
    order = {compact(x): i for i, x in enumerate(facts["field_construction_order"])}
    selected = [d for d in facts["declarations"] if d["disposition"] == "CURRENT_LOGICAL_MODEL_DECLARATION"]
    declarations = {d["qualified_name"]: d for d in selected}

    def field_order(field):
        c = field["contributors"][0]
        return order[compact([c["source_sha256"], c["span"]])]

    def app_label(d):
        return d["meta"].get("app_label", d["module"].split(".")[-2])

    def tid(name):
        return "table:" + sha(
            compact(["PY046_DCP_TABLE_V1", raw.subject, raw.git["commit"], bd, RULE_VERSION, "", name])
        )

    def cid(table, name):
        return "column:" + sha(compact(["PY046_DCP_COLUMN_V1", table, name]))

    def resolve(target, source):
        if target == "self":
            return source["qualified_name"]
        if target in declarations:
            return target
        possible = [
            d["qualified_name"]
            for d in selected
            if target.lower() in (d["name"].lower(), (app_label(d) + "." + d["name"]).lower())
            and ("." in target or app_label(d) == app_label(source))
        ]
        check(len(possible) == 1, "ambiguous/unbound Django endpoint " + target)
        return possible[0]

    tables, by_model, relations, many = [], {}, [], []
    for d in selected:
        check(
            not d["meta"].get("constraints") and not d["meta"].get("order_with_respect_to"),
            "extra Django table rules needed",
        )
        name = d["meta"].get("db_table", app_label(d) + "_" + d["name"].lower())
        table = {
            "id": tid(name),
            "name": name,
            "namespace": "",
            "model_name": d["qualified_name"],
            "model_entity_id": None,
            "columns": [],
            "primary_key": [],
            "unique_keys": [],
            "owner_file_ids": [],
            "contributors": d["contributors"],
            "rules": ["MODEL_INHERITANCE", "TABLE_DEFAULT_PK"],
            "implicit": False,
        }
        loc = d["contributors"][0]
        if loc["file_id"] is not None:
            entities = [
                e
                for e in raw.entities.values()
                if e["kind"] == "TYPE" and e["file_id"] == loc["file_id"] and e["span"] == loc["span"]
            ]
            check(len(entities) == 1, "Django/native class identity")
            table["model_entity_id"] = entities[0]["id"]
            table["owner_file_ids"] = [loc["file_id"]]
        for field in sorted(d["effective_fields"], key=field_order):
            options = field["options"]
            check(
                not (set(options) & {"through", "through_fields", "parent_link"}),
                "unsupported explicit intermediary/parent link",
            )
            if field["kind"] == "ManyToManyField":
                many.append((d, field, resolve(field["target"], d)))
                continue
            column_name = options.get("db_column", field["name"] + ("_id" if field["target"] else ""))
            column = {
                "id": cid(table["id"], column_name),
                "name": column_name,
                "field_name": field["name"],
                "constructor": field["kind"],
                "nullable": options.get("null", False),
                "primary_key": options.get("primary_key", False),
                "unique": options.get("unique", field["kind"] == "OneToOneField"),
                "default_expression": field["default_expression"],
                "contributors": field["contributors"],
                "rules": field["rules"],
            }
            table["columns"].append(column)
            if field["target"]:
                relations.append(
                    {
                        "source_model": d["qualified_name"],
                        "source_column": column["id"],
                        "target_model": resolve(field["target"], d),
                        "to_field": options.get("to_field"),
                        "on_delete": field["on_delete"],
                        "db_constraint": options.get("db_constraint", True),
                        "contributors": field["contributors"],
                        "rules": ["FK_AND_ONE_TO_ONE"],
                    }
                )
        if not any(c["primary_key"] for c in table["columns"]):
            table["columns"].insert(
                0,
                {
                    "id": cid(table["id"], "id"),
                    "name": "id",
                    "field_name": "id",
                    "constructor": "AutoField",
                    "nullable": False,
                    "primary_key": True,
                    "unique": False,
                    "default_expression": None,
                    "contributors": d["contributors"] + facts["settings_contributors"][:1],
                    "rules": ["TABLE_DEFAULT_PK"],
                },
            )
        table["primary_key"] = [c["id"] for c in table["columns"] if c["primary_key"]]
        check(len(table["primary_key"]) == 1, "Django PK closure")
        table["unique_keys"] = [[c["id"]] for c in table["columns"] if c["unique"]]
        keys = d["meta"].get("unique_together", [])
        if keys and isinstance(keys[0], str):
            keys = [keys]
        for key in keys:
            table["unique_keys"].append([next(c["id"] for c in table["columns"] if c["field_name"] == k) for k in key])
        check(len({c["name"] for c in table["columns"]}) == len(table["columns"]), "Django column collision")
        tables.append(table)
        by_model[d["qualified_name"]] = table
    # M2M intermediaries are source-generated, with no exclusive module owner.
    for d, field, target in many:
        left = by_model[d["qualified_name"]]
        name = field["options"].get("db_table", left["name"] + "_" + field["name"])
        check(len(name) <= 63, "backend name truncation needs a bound rule")
        table = {
            "id": tid(name),
            "name": name,
            "namespace": "",
            "model_name": d["qualified_name"] + "_" + field["name"],
            "model_entity_id": None,
            "columns": [],
            "primary_key": [],
            "unique_keys": [],
            "owner_file_ids": [],
            "contributors": field["contributors"],
            "rules": ["IMPLICIT_THROUGH", "THROUGH_NAME", "TABLE_DEFAULT_PK"],
            "implicit": True,
        }
        names = [d["name"].lower(), declarations[target]["name"].lower()]
        if names[0] == names[1]:
            names = ["from_" + names[0], "to_" + names[1]]
        for column_name, kind, primary in [("id", "AutoField", True)] + [
            (n + "_id", "ForeignKey", False) for n in names
        ]:
            table["columns"].append(
                {
                    "id": cid(table["id"], column_name),
                    "name": column_name,
                    "field_name": column_name if primary else column_name[:-3],
                    "constructor": kind,
                    "nullable": False,
                    "primary_key": primary,
                    "unique": False,
                    "default_expression": None,
                    "contributors": field["contributors"],
                    "rules": ["IMPLICIT_THROUGH", "TABLE_DEFAULT_PK"],
                }
            )
        table["primary_key"] = [table["columns"][0]["id"]]
        table["unique_keys"] = [[c["id"] for c in table["columns"][1:]]]
        by_model[table["model_name"]] = table
        for column, model in zip(table["columns"][1:], (d["qualified_name"], target), strict=True):
            relations.append(
                {
                    "source_model": table["model_name"],
                    "source_column": column["id"],
                    "target_model": model,
                    "to_field": None,
                    "on_delete": "models.CASCADE",
                    "db_constraint": field["options"].get("db_constraint", True),
                    "contributors": field["contributors"],
                    "rules": ["IMPLICIT_THROUGH", "FK_AND_ONE_TO_ONE"],
                }
            )
        tables.append(table)
    history_population = []
    for d in selected:
        if not d["history"]:
            continue
        check(len(d["history"]) == 1, "multiple history constructors")
        base = by_model[d["qualified_name"]]
        history = d["history"][0]
        name = app_label(d) + "_historical" + d["name"].lower()
        ht = {
            "id": tid(name),
            "name": name,
            "namespace": "",
            "model_name": d["module"] + ".Historical" + d["name"],
            "model_entity_id": None,
            "columns": [],
            "primary_key": [],
            "unique_keys": [],
            "owner_file_ids": list(base["owner_file_ids"]),
            "contributors": [history] + d["contributors"],
            "rules": ["HISTORY_COPY", "HISTORY_EXTRA", "HISTORY_TRANSFORM", "TABLE_DEFAULT_PK"],
            "implicit": True,
        }
        fk_by_column = {r["source_column"]: r for r in relations if r["source_model"] == d["qualified_name"]}
        # Non-FK copies retain their counters. Reconstructed FK objects receive
        # later counters, in original field order, before history extra fields.
        copies = sorted(enumerate(base["columns"]), key=lambda item: (item[1]["id"] in fk_by_column, item[0]))
        for _, column in copies:
            nc = deepcopy(column)
            nc["id"] = cid(ht["id"], column["name"])
            nc["primary_key"] = False
            nc["unique"] = False
            nc["contributors"] += [history]
            nc["rules"] += ["HISTORY_COPY", "HISTORY_TRANSFORM"]
            if column["id"] in fk_by_column:
                nc["constructor"] = "ForeignKey"
                nc["nullable"] = True
                relation = deepcopy(fk_by_column[column["id"]])
                relation.update(
                    source_model=ht["model_name"],
                    source_column=nc["id"],
                    on_delete="models.DO_NOTHING",
                    db_constraint=False,
                )
                relation["contributors"] += [history]
                relation["rules"] += ["HISTORY_COPY"]
                relations.append(relation)
            elif nc["constructor"] == "AutoField":
                nc["constructor"] = "IntegerField"
            elif nc["constructor"] == "BigAutoField":
                nc["constructor"] = "BigIntegerField"
            elif nc["constructor"] == "FileField":
                nc["constructor"] = "TextField"
            ht["columns"].append(nc)
        for field_name, kind, nullable, pk in [
            ("history_id", "AutoField", False, True),
            ("history_date", "DateTimeField", False, False),
            ("history_change_reason", "CharField", True, False),
            ("history_type", "CharField", False, False),
            ("history_user", "ForeignKey", True, False),
        ]:
            column_name = field_name + ("_id" if kind == "ForeignKey" else "")
            ht["columns"].append(
                {
                    "id": cid(ht["id"], column_name),
                    "name": column_name,
                    "field_name": field_name,
                    "constructor": kind,
                    "nullable": nullable,
                    "primary_key": pk,
                    "unique": False,
                    "default_expression": None,
                    "contributors": [history],
                    "rules": ["HISTORY_EXTRA"],
                }
            )
        ht["primary_key"] = [c["id"] for c in ht["columns"] if c["primary_key"]]
        relations.append(
            {
                "source_model": ht["model_name"],
                "source_column": ht["columns"][-1]["id"],
                "target_model": resolve(facts["settings"]["AUTH_USER_MODEL"], d),
                "to_field": None,
                "on_delete": "models.SET_NULL",
                "db_constraint": True,
                "contributors": [history],
                "rules": ["HISTORY_EXTRA", "FK_AND_ONE_TO_ONE"],
            }
        )
        tables.append(ht)
        by_model[ht["model_name"]] = ht
        history_population.append({"source_model": d["qualified_name"], "table_id": ht["id"], "constructor": history})
    relationships = []
    for relation in relations:
        target = by_model[relation["target_model"]]
        endpoint = (
            target["primary_key"]
            if relation["to_field"] is None
            else [c["id"] for c in target["columns"] if c["field_name"] == relation["to_field"]]
        )
        check(
            endpoint == target["primary_key"] or endpoint in target["unique_keys"],
            "Django endpoint is not a known ordered unique key",
        )
        st = by_model[relation["source_model"]]["id"]
        relationships.append(
            {
                "id": "fk:" + sha(compact([st, relation["source_column"], target["id"], endpoint])),
                "source_table": st,
                "source_columns": [relation["source_column"]],
                "target_table": target["id"],
                "target_columns": endpoint,
                "target_key_kind": "PRIMARY_KEY" if endpoint == target["primary_key"] else "UNIQUE_KEY",
                "on_delete": relation["on_delete"],
                "on_update": None,
                "db_constraint": relation["db_constraint"],
                "relationship_kind": "CURRENT_LOGICAL_ORM_REFERENCE",
                "contributors": relation["contributors"],
                "rules": relation["rules"],
            }
        )
    check(len({t["id"] for t in tables}) == len(tables), "Django table name collision")
    check(len({r["id"] for r in relationships}) == len(relationships), "duplicate Django FK occurrence")
    tables.sort(key=lambda t: (t["namespace"].encode(), t["name"].encode(), t["id"].encode()))
    relationships.sort(key=lambda r: r["id"])
    return {
        "boundary": boundary,
        "boundary_digest": bd,
        "tables": tables,
        "relationships": relationships,
        "history_population": history_population,
        "declaration_evidence": facts,
        "state": "WRITER_SCHEMA_AWAITING_INDEPENDENT_CLOSURE",
        "actual_emitted_input": False,
        "unresolved_mandatory": [
            "independent complete app/configuration/model-construction closure",
            "independent complete table/column/key/endpoint/owner reconstruction",
        ],
        "known_final_table_count": None,
        "known_final_relationship_count": None,
    }
