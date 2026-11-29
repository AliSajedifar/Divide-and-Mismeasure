"""Independent source-first checker for provisional LLEMR Django construction.

No import of the writer or its declarations. This checker deliberately does not
certify app initialization/registration closure or publish a DCP input.
"""

import ast
from collections import OrderedDict

from .dcp_django_source import RULE_VERSION, framework_bytes, rule_proofs
from .dcp_rules import compact
from .raw import check, sha


def audit_schema(raw, binding, schema, *, complete=False):
    """Independently check local/external declared fields and generated endpoints.

    The remaining closure obligation is explicit even when all checked facts
    agree. In particular, this is not authority to call a provisional table set
    the complete installed-app registry.
    """
    ext = framework_bytes(binding)
    files = {
        f["path"].removesuffix(".py").replace("/", "."): (raw.source[f["id"]], f["id"], f["path"], f["sha256"])
        for f in raw.files.values()
        if f["path"].endswith(".py")
    }
    for (_, path), source in ext.items():
        files.setdefault(path.removesuffix(".py").replace("/", "."), (source["data"], None, path, source["sha256"]))
    parsed, class_cache = {}, {}

    def module(name):
        if name not in parsed:
            check(name in files, "independent missing declaration module: " + name)
            data, file_id, path, digest = files[name]
            tree = ast.parse(data)
            aliases = {}
            for node in tree.body:
                if isinstance(node, ast.ImportFrom):
                    prefix = name.split(".")[: -node.level] if node.level else []
                    prefix = ".".join(prefix + ([node.module] if node.module else []))
                    for item in node.names:
                        aliases[item.asname or item.name] = prefix + "." + item.name
                elif isinstance(node, ast.Import):
                    for item in node.names:
                        aliases[item.asname or item.name.split(".")[0]] = (
                            item.name if item.asname else item.name.split(".")[0]
                        )
            parsed[name] = (tree, aliases)
        return parsed[name]

    def qualified(node, name, aliases):
        parts = ast.unparse(node).split(".")
        return ".".join([aliases.get(parts[0], name + "." + parts[0])] + parts[1:])

    def provenance(name, node):
        data, file_id, path, digest = files[name]
        lines = data.splitlines(keepends=True)
        span = [
            sum(len(x) for x in lines[: node.lineno - 1]) + node.col_offset,
            sum(len(x) for x in lines[: node.end_lineno - 1]) + node.end_col_offset,
        ]
        result = {
            "path": path,
            "file_id": file_id,
            "source_sha256": digest,
            "span": span,
            "text": data[span[0] : span[1]].decode(),
        }
        if file_id is None:
            source = next(s for (_, p), s in ext.items() if p == path and s["sha256"] == digest)
            result.update({k: source[k] for k in ("distribution", "version", "artifact_sha256")})
        return result

    def value(node):
        expr = ast.unparse(node)
        constants = {
            "app_settings.UNIQUE_EMAIL": True,
            "not app_settings.UNIQUE_EMAIL": False,
            "'rest_framework.authtoken' not in settings.INSTALLED_APPS": False,
            "'rest_framework.authtoken' in settings.INSTALLED_APPS": True,
        }
        return constants[expr] if expr in constants else ast.literal_eval(node)

    def declaration(key, active=()):
        if key == "django.db.models.Model":
            return {"fields": OrderedDict(), "abstract": True, "meta": {}, "history": [], "source": None}
        if key in class_cache:
            return class_cache[key]
        check(key not in active, "independent inheritance cycle")
        name, _, clsname = key.rpartition(".")
        tree, aliases = module(name)
        matches = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == clsname]
        check(len(matches) == 1, "independent class identity: " + key)
        cls = matches[0]
        meta, fields, histories = {}, OrderedDict(), []
        meta_classes = [n for n in cls.body if isinstance(n, ast.ClassDef) and n.name == "Meta"]
        if meta_classes:
            todo = list(meta_classes[-1].body)
            while todo:
                n = todo.pop(0)
                if isinstance(n, ast.If):
                    todo[:0] = n.body if value(n.test) else n.orelse
                elif isinstance(n, ast.Assign):
                    key_name = ast.unparse(n.targets[0])
                    if key_name in ("abstract", "proxy", "db_table", "app_label", "unique_together", "swappable"):
                        meta[key_name] = value(n.value)
        # Traverse backwards to select the effective class namespace binding.
        # This independently retains the last declaration without borrowing a
        # writer effective-fields list.
        seen = set()
        effective_assignments = []
        for n in reversed(cls.body):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                target = n.targets[0].id
                if target not in seen:
                    seen.add(target)
                    effective_assignments.append((target, n))
        for field_name, n in reversed(effective_assignments):
            if not isinstance(n.value, ast.Call):
                continue
            call = n.value
            constructor = qualified(call.func, name, aliases)
            if constructor == "simple_history.models.HistoricalRecords":
                check(not call.args and not call.keywords, "independent custom history constructor")
                histories.append(provenance(name, n))
                continue
            kind = constructor.split(".")[-1]
            if constructor == "allauth.socialaccount.fields.JSONField":
                kind = "TextField"
            elif not constructor.startswith("django.db.models.") or kind not in {
                "AutoField",
                "BigAutoField",
                "BooleanField",
                "CharField",
                "DateField",
                "DateTimeField",
                "DecimalField",
                "DurationField",
                "EmailField",
                "FileField",
                "FloatField",
                "GenericIPAddressField",
                "IntegerField",
                "PositiveIntegerField",
                "PositiveSmallIntegerField",
                "SmallIntegerField",
                "TextField",
                "TimeField",
                "URLField",
                "ForeignKey",
                "OneToOneField",
                "ManyToManyField",
            }:
                continue
            kw = {k.arg: k.value for k in call.keywords}
            check(None not in kw, "independent dynamic field kwargs")
            is_reference = kind in ("ForeignKey", "OneToOneField", "ManyToManyField")
            endpoint = None
            if is_reference:
                target = call.args[0] if call.args else kw["to"]
                if ast.unparse(target) in {
                    "get_user_model()",
                    "settings.AUTH_USER_MODEL",
                    "allauth_app_settings.USER_MODEL",
                    "allauth.app_settings.USER_MODEL",
                }:
                    endpoint = "users.User"
                elif isinstance(target, ast.Constant):
                    endpoint = target.value
                else:
                    endpoint = qualified(target, name, aliases)
            fields[field_name] = {
                "constructor": constructor,
                "kind": kind,
                "target": endpoint,
                "name": value(kw["db_column"])
                if "db_column" in kw
                else field_name + ("_id" if is_reference and kind != "ManyToManyField" else ""),
                "nullable": value(kw["null"]) if "null" in kw else False,
                "primary_key": value(kw["primary_key"]) if "primary_key" in kw else False,
                "unique": value(kw["unique"]) if "unique" in kw else kind == "OneToOneField",
                "to_field": value(kw["to_field"]) if "to_field" in kw else None,
                "db_constraint": value(kw["db_constraint"]) if "db_constraint" in kw else True,
                "default_expression": ast.unparse(kw["default"]) if "default" in kw else None,
                "on_delete": ast.unparse(kw["on_delete"])
                if "on_delete" in kw
                else (
                    ast.unparse(call.args[1])
                    if kind in ("ForeignKey", "OneToOneField") and len(call.args) > 1
                    else None
                ),
                "source": provenance(name, n),
            }
        own = dict(fields)
        for parent in cls.bases:
            parent_key = qualified(parent, name, aliases)
            inherited = declaration(parent_key, active + (key,))
            check(inherited["abstract"] or meta.get("proxy"), "independent unsupported concrete parent")
            for fn, field in inherited["fields"].items():
                if fn not in own and fn not in fields:
                    fields[fn] = dict(field)
        result = {
            "fields": fields,
            "abstract": meta.get("abstract", False),
            "meta": meta,
            "history": histories,
            "source": provenance(name, cls),
        }
        class_cache[key] = result
        return result

    # Obtain model modules from the literal selected settings, then recursively
    # prove ancestry using their own imports. No emitted table drives this census.
    values = {}
    settings_tree = ast.parse(files["config.settings.base"][0])
    for n in settings_tree.body:
        if (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id in ("DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS")
        ):
            values[n.targets[0].id] = ast.literal_eval(n.value)
    app_modules = [
        a.split(".apps.")[0] + ".models"
        for family in ("DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS")
        for a in values[family]
    ] + ["anymail.models"]
    ancestry = {}

    def is_model(key, stack=()):
        if key == "django.db.models.Model":
            return True
        if key in {"django.db.models.Manager", "builtins.object", "object"} or key.endswith(".object"):
            return False
        if key in ancestry:
            return ancestry[key]
        if key in stack:
            return False
        mod, _, clsname = key.rpartition(".")
        if mod not in files:
            return False  # Unproven bases are separately counted below.
        tree, aliases = module(mod)
        matches = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == clsname]
        if len(matches) != 1:
            return False
        ancestry[key] = any(is_model(qualified(b, mod, aliases), stack + (key,)) for b in matches[0].bases)
        return ancestry[key]

    expected_models = set()
    module_coverage = []
    for mod in app_modules:
        if mod not in files:
            module_coverage.append({"module": mod, "state": "NO_BOUND_MODEL_MODULE"})
            continue
        tree, aliases = module(mod)
        count = 0
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            key = mod + "." + cls.name
            if is_model(key):
                d = declaration(key)
                if not d["abstract"] and not d["meta"].get("proxy") and not d["meta"].get("swappable"):
                    expected_models.add(key)
                    count += 1
        module_coverage.append({"module": mod, "state": "SOURCE_DECLARATIONS_EXAMINED", "concrete_declarations": count})
    actual = {t["model_name"]: t for t in schema["tables"]}
    check(len(actual) == len(schema["tables"]), "independent duplicate table")
    ordinary = {k: t for k, t in actual.items() if not t["implicit"]}
    check(set(ordinary) == expected_models, "independent declared model population")
    check(
        schema["boundary"]["rule_version"] == RULE_VERSION
        and schema["boundary"]["mode"] == "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS"
        and schema["boundary"]["namespace"] == "",
        "Django source boundary mode",
    )
    bound = schema["boundary"]["settings"]
    expected_settings = dict(values)
    settings_contributors = []
    for n in settings_tree.body:
        if (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id
            in ("DEFAULT_AUTO_FIELD", "AUTH_USER_MODEL", "DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS")
        ):
            expected_settings[n.targets[0].id] = ast.literal_eval(n.value)
            settings_contributors.append(provenance("config.settings.base", n))
    check(
        bound == expected_settings and schema["boundary"]["settings_contributors"] == settings_contributors,
        "independent source settings/occurrences",
    )
    boundary_digest = sha(compact(schema["boundary"]))
    check(schema["boundary_digest"] == boundary_digest, "independent schema boundary identity")
    for t in schema["tables"]:
        expected_id = "table:" + sha(
            compact(
                [
                    "PY046_DCP_TABLE_V1",
                    raw.subject,
                    raw.git["commit"],
                    boundary_digest,
                    RULE_VERSION,
                    t["namespace"],
                    t["name"],
                ]
            )
        )
        check(t["id"] == expected_id, "independent table identity")
        for c in t["columns"]:
            check(
                c["id"] == "column:" + sha(compact(["PY046_DCP_COLUMN_V1", t["id"], c["name"]])),
                "independent column identity",
            )
    # Source imports and lexical order establish field counters independently of
    # the writer's construction-order sidecar.
    model_modules = {k.rpartition(".")[0] for k in class_cache}
    import_done, module_order = set(), []

    def import_order(name):
        if name in import_done or name not in model_modules:
            return
        import_done.add(name)
        tree, aliases = module(name)
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    target = aliases[alias.asname or alias.name.split(".")[0]]
                    match = [m for m in model_modules if target == m or target.startswith(m + ".")]
                    if match:
                        import_order(max(match, key=len))
        module_order.append(name)

    for name in app_modules:
        import_order(name)
    check(import_done == model_modules, "independent model import population")
    rank = {files[name][3]: i for i, name in enumerate(module_order)}

    def field_order(field):
        return (rank[field["source"]["source_sha256"]], field["source"]["span"][0])

    expected_fks, expected_joins, expected_histories = [], [], []
    checked_columns = 0

    def check_source(actual_source, expected):
        check(actual_source == expected, "independent Django occurrence provenance")

    def target_model(endpoint, current):
        if endpoint == "self":
            return current
        if endpoint in ordinary:
            return endpoint
        app = current.split(".")[-3]
        candidates = [
            k
            for k in ordinary
            if (k.split(".")[-3] + "." + k.split(".")[-1]).lower() == endpoint.lower()
            or ("." not in endpoint and k.split(".")[-1].lower() == endpoint.lower() and k.split(".")[-3] == app)
        ]
        check(len(candidates) == 1, "independent endpoint closure: " + endpoint)
        return candidates[0]

    for key, table in ordinary.items():
        d = declaration(key)
        check(
            not d["abstract"] and not d["meta"].get("proxy") and not d["meta"].get("swappable"),
            "non-concrete model became table",
        )
        expected_name = d["meta"].get(
            "db_table", d["meta"].get("app_label", key.split(".")[-3]) + "_" + key.split(".")[-1].lower()
        )
        check(table["name"] == expected_name and table["namespace"] == "", "independent table name/namespace")
        check_source(table["contributors"][0], d["source"])
        check(len(table["contributors"]) == 1, "duplicate table occurrence provenance")
        expected_owner = [d["source"]["file_id"]] if d["source"]["file_id"] else []
        check(table["owner_file_ids"] == expected_owner, "independent model ownership")
        if complete:
            matches = [
                e["id"]
                for e in raw.entities.values()
                if e["kind"] == "TYPE" and e["file_id"] == d["source"]["file_id"] and e["span"] == d["source"]["span"]
            ]
            check(
                table["model_entity_id"] == (matches[0] if len(matches) == 1 else None),
                "independent native model identity",
            )
            check(table["rules"] == ["MODEL_INHERITANCE", "TABLE_DEFAULT_PK"], "independent model rules")
        fields = {n: f for n, f in d["fields"].items() if f["kind"] != "ManyToManyField"}
        has_pk = any(f["primary_key"] for f in fields.values())
        check(
            {c["field_name"] for c in table["columns"]} == set(fields) | (set() if has_pk else {"id"}),
            "independent column population",
        )
        wanted_order = [n for n, f in sorted(fields.items(), key=lambda item: field_order(item[1]))]
        if not has_pk:
            wanted_order.insert(0, "id")
        check([c["field_name"] for c in table["columns"]] == wanted_order, "independent effective Django column order")
        for column in table["columns"]:
            if column["field_name"] not in fields:
                check(
                    column["field_name"] == "id"
                    and column["constructor"] == "AutoField"
                    and column["primary_key"]
                    and column["name"] == "id",
                    "independent default primary key",
                )
                if complete:
                    check(
                        column["nullable"] is False
                        and column["unique"] is False
                        and column["default_expression"] is None
                        and column["rules"] == ["TABLE_DEFAULT_PK"]
                        and column["contributors"] == [d["source"]] + settings_contributors[:1],
                        "independent implicit PK provenance/defaults",
                    )
                continue
            f = fields[column["field_name"]]
            check(column["constructor"] == f["kind"], "independent field storage class")
            for attribute in ("name", "nullable", "primary_key", "unique", "default_expression"):
                check(column[attribute] == f[attribute], "independent field value: " + attribute)
            check(len(column["contributors"]) == 1, "duplicate field provenance")
            check_source(column["contributors"][0], f["source"])
            if complete:
                rules = ["FIELD_COLUMN_DEFAULTS", "COLUMN_NAME"] + (["FK_AND_ONE_TO_ONE"] if f["target"] else [])
                if f["constructor"] == "allauth.socialaccount.fields.JSONField":
                    rules.append("ALLAUTH_JSON_TEXT")
                check(column["rules"] == rules, "independent field rule provenance")
            if f["target"]:
                expected_fks.append((table, column, target_model(f["target"], key), f))
            checked_columns += 1
        check(
            table["primary_key"] == [c["id"] for c in table["columns"] if c["primary_key"]],
            "independent primary-key endpoints",
        )
        uniques = [[c["id"]] for c in table["columns"] if c["unique"]]
        composite = d["meta"].get("unique_together", [])
        if composite and isinstance(composite[0], str):
            composite = [composite]
        uniques += [
            [next(c["id"] for c in table["columns"] if c["field_name"] == n) for n in names] for names in composite
        ]
        check(table["unique_keys"] == uniques, "independent ordered unique keys")
        for name, f in d["fields"].items():
            if f["kind"] == "ManyToManyField":
                expected_joins.append((key, name, f, target_model(f["target"], key)))
        if d["history"]:
            expected_histories.append((key, d["history"]))
    relationships = schema["relationships"]
    for table, column, target, field in expected_fks:
        matches = [
            r for r in relationships if r["source_table"] == table["id"] and r["source_columns"] == [column["id"]]
        ]
        check(len(matches) == 1, "independent declared FK occurrence")
        fk = matches[0]
        target_table = ordinary[target]
        tc = (
            target_table["primary_key"]
            if not field["to_field"]
            else [c["id"] for c in target_table["columns"] if c["field_name"] == field["to_field"]]
        )
        check(fk["target_table"] == target_table["id"] and fk["target_columns"] == tc, "independent exact FK endpoints")
        check(
            fk["db_constraint"] == field["db_constraint"] and fk["on_delete"] == field["on_delete"],
            "independent FK constraint semantics",
        )
        check(len(fk["contributors"]) == 1, "duplicated FK source occurrence")
        check_source(fk["contributors"][0], field["source"])
        if complete:
            check(fk["rules"] == ["FK_AND_ONE_TO_ONE"], "independent relation rules")
    checked_generated = set()
    generated_fk_count = 0
    for key, field_name, field, target in expected_joins:
        generated_name = key + "_" + field_name
        check(generated_name in actual, "missing implicit join table")
        table = actual[generated_name]
        left, right = ordinary[key], ordinary[target]
        check(
            table["implicit"] and table["model_entity_id"] is None and table["owner_file_ids"] == [],
            "implicit join acquired an invented owner",
        )
        check(table["name"] == left["name"] + "_" + field_name, "independent through physical name")
        ends = [key.split(".")[-1].lower(), target.split(".")[-1].lower()]
        if ends[0] == ends[1]:
            ends = ["from_" + ends[0], "to_" + ends[1]]
        check(
            [c["name"] for c in table["columns"]] == ["id"] + [n + "_id" for n in ends],
            "independent through column order",
        )
        check(
            table["primary_key"] == [table["columns"][0]["id"]]
            and table["unique_keys"] == [[c["id"] for c in table["columns"][1:]]],
            "independent through ordered keys",
        )
        check(len(table["contributors"]) == 1, "duplicate through construction site")
        check_source(table["contributors"][0], field["source"])
        if complete:
            check(
                table["namespace"] == "" and table["rules"] == ["IMPLICIT_THROUGH", "THROUGH_NAME", "TABLE_DEFAULT_PK"],
                "independent join rules",
            )
        for index, column in enumerate(table["columns"]):
            check(
                column["constructor"] == ("AutoField" if index == 0 else "ForeignKey")
                and column["primary_key"] == (index == 0)
                and column["nullable"] is False
                and column["unique"] is False,
                "independent through column defaults",
            )
            check(len(column["contributors"]) == 1, "duplicate through column occurrence")
            check_source(column["contributors"][0], field["source"])
            if complete:
                check(
                    column["field_name"] == ("id" if index == 0 else ends[index - 1])
                    and column["default_expression"] is None
                    and column["rules"] == ["IMPLICIT_THROUGH", "TABLE_DEFAULT_PK"],
                    "independent join metadata",
                )
            if index:
                fk = [
                    r
                    for r in relationships
                    if r["source_table"] == table["id"] and r["source_columns"] == [column["id"]]
                ]
                check(len(fk) == 1, "independent through FK occurrence")
                target_table = (left, right)[index - 1]
                check(
                    fk[0]["target_table"] == target_table["id"]
                    and fk[0]["target_columns"] == target_table["primary_key"]
                    and fk[0]["on_delete"] == "models.CASCADE"
                    and fk[0]["db_constraint"] == field["db_constraint"],
                    "independent through endpoints/actions",
                )
                check(len(fk[0]["contributors"]) == 1, "duplicate through FK contributor")
                check_source(fk[0]["contributors"][0], field["source"])
                if complete:
                    check(fk[0]["rules"] == ["IMPLICIT_THROUGH", "FK_AND_ONE_TO_ONE"], "independent join FK rules")
                generated_fk_count += 1
        checked_generated.add(generated_name)
    for key, history_sources in expected_histories:
        check(len(history_sources) == 1, "independent multiple history declarations")
        source = history_sources[0]
        module_name, _, model_name = key.rpartition(".")
        generated_name = module_name + ".Historical" + model_name
        check(generated_name in actual, "missing generated history table")
        table, base = actual[generated_name], ordinary[key]
        check(
            table["name"] == key.split(".")[-3] + "_historical" + model_name.lower()
            and table["owner_file_ids"] == base["owner_file_ids"]
            and table["model_entity_id"] is None
            and table["implicit"],
            "independent historical table identity/ownership",
        )
        check(len(table["contributors"]) == 2, "history table contributor population")
        check_source(table["contributors"][0], source)
        check_source(table["contributors"][1], declaration(key)["source"])
        if complete:
            check(
                table["namespace"] == ""
                and table["rules"] == ["HISTORY_COPY", "HISTORY_EXTRA", "HISTORY_TRANSFORM", "TABLE_DEFAULT_PK"],
                "independent history rules",
            )
        fields = declaration(key)["fields"]
        original = {c["name"]: c for c in base["columns"]}
        extras = [
            ("history_id", "AutoField", False, True),
            ("history_date", "DateTimeField", False, False),
            ("history_change_reason", "CharField", True, False),
            ("history_type", "CharField", False, False),
            ("history_user_id", "ForeignKey", True, False),
        ]
        check(
            {c["name"] for c in table["columns"]} == set(original) | {x[0] for x in extras},
            "independent history field population",
        )
        if complete:
            old_order = list(base["columns"])
            wanted = [c["name"] for c in old_order if not fields.get(c["field_name"], {}).get("target")]
            wanted += [c["name"] for c in old_order if fields.get(c["field_name"], {}).get("target")]
            wanted += [x[0] for x in extras]
            check([c["name"] for c in table["columns"]] == wanted, "independent history creation order")
        for column in table["columns"]:
            if column["name"] in original:
                old = original[column["name"]]
                field = fields.get(old["field_name"])
                relation = field is not None and field["target"] is not None
                kind = (
                    "ForeignKey"
                    if relation
                    else {"AutoField": "IntegerField", "BigAutoField": "BigIntegerField", "FileField": "TextField"}.get(
                        old["constructor"], old["constructor"]
                    )
                )
                check(
                    column["constructor"] == kind
                    and column["nullable"] == (True if relation else old["nullable"])
                    and column["primary_key"] is False
                    and column["unique"] is False,
                    "independent history field transformation",
                )
                check(
                    column["contributors"][:-1] == old["contributors"]
                    and len(column["contributors"]) == len(old["contributors"]) + 1,
                    "history copy occurrence provenance",
                )
                check_source(column["contributors"][-1], source)
                if complete:
                    check(
                        column["field_name"] == old["field_name"]
                        and column["default_expression"] == old["default_expression"]
                        and column["rules"] == old["rules"] + ["HISTORY_COPY", "HISTORY_TRANSFORM"],
                        "independent history copied metadata",
                    )
                if relation:
                    target = ordinary[target_model(field["target"], key)]
                    matches = [
                        r
                        for r in relationships
                        if r["source_table"] == table["id"] and r["source_columns"] == [column["id"]]
                    ]
                    check(
                        len(matches) == 1
                        and matches[0]["target_table"] == target["id"]
                        and matches[0]["target_columns"] == target["primary_key"],
                        "independent history copied endpoint",
                    )
                    check(
                        matches[0]["db_constraint"] is False and matches[0]["on_delete"] == "models.DO_NOTHING",
                        "logical history FK misrepresented as physical constraint",
                    )
                    check(len(matches[0]["contributors"]) == 2, "history FK contribution population")
                    check_source(matches[0]["contributors"][0], field["source"])
                    check_source(matches[0]["contributors"][1], source)
                    if complete:
                        check(
                            matches[0]["rules"] == ["FK_AND_ONE_TO_ONE", "HISTORY_COPY"], "independent history FK rules"
                        )
                    generated_fk_count += 1
            else:
                expected = next(x for x in extras if x[0] == column["name"])
                check(
                    (column["constructor"], column["nullable"], column["primary_key"]) == expected[1:]
                    and column["unique"] is False,
                    "independent history extra field",
                )
                check(len(column["contributors"]) == 1, "history extra contributor population")
                check_source(column["contributors"][0], source)
                if complete:
                    check(
                        column["field_name"] == column["name"].removesuffix("_id")
                        if column["name"] == "history_user_id"
                        else column["field_name"] == column["name"],
                        "independent history field name",
                    )
                    check(
                        column["default_expression"] is None and column["rules"] == ["HISTORY_EXTRA"],
                        "independent history extra metadata",
                    )
        check(
            table["primary_key"] == [next(c["id"] for c in table["columns"] if c["name"] == "history_id")]
            and table["unique_keys"] == [],
            "independent history keys",
        )
        user_column = next(c for c in table["columns"] if c["name"] == "history_user_id")
        user_table = ordinary[target_model("users.User", key)]
        user_fk = [
            r for r in relationships if r["source_table"] == table["id"] and r["source_columns"] == [user_column["id"]]
        ]
        check(
            len(user_fk) == 1
            and user_fk[0]["target_table"] == user_table["id"]
            and user_fk[0]["target_columns"] == user_table["primary_key"]
            and user_fk[0]["db_constraint"] is True
            and user_fk[0]["on_delete"] == "models.SET_NULL",
            "independent history user endpoint",
        )
        check(len(user_fk[0]["contributors"]) == 1, "history user contributor population")
        check_source(user_fk[0]["contributors"][0], source)
        if complete:
            check(user_fk[0]["rules"] == ["HISTORY_EXTRA", "FK_AND_ONE_TO_ONE"], "independent history user rules")
        generated_fk_count += 1
        checked_generated.add(generated_name)
    check(set(actual) == set(ordinary) | checked_generated, "unexpected generated table population")
    check(len(relationships) == len(expected_fks) + generated_fk_count, "unexpected logical relation population")
    if complete:
        from .dcp_llemr_verify_scope import verify_scope

        verify_scope(raw, binding, schema, files, ext, module, provenance, declaration, is_model)
        check(schema["rules"] == rule_proofs(ext), "independent complete rule source bytes")
        table_keys = set(
            [
                "id",
                "name",
                "namespace",
                "model_name",
                "model_entity_id",
                "columns",
                "primary_key",
                "unique_keys",
                "owner_file_ids",
                "contributors",
                "rules",
                "implicit",
            ]
        )
        column_keys = set(
            [
                "id",
                "name",
                "field_name",
                "constructor",
                "nullable",
                "primary_key",
                "unique",
                "default_expression",
                "contributors",
                "rules",
            ]
        )
        fk_keys = set(
            [
                "id",
                "source_table",
                "source_columns",
                "target_table",
                "target_columns",
                "target_key_kind",
                "on_delete",
                "on_update",
                "db_constraint",
                "relationship_kind",
                "contributors",
                "rules",
            ]
        )
        check(
            schema["tables"]
            == sorted(schema["tables"], key=lambda t: (t["namespace"].encode(), t["name"].encode(), t["id"].encode())),
            "independent table axis",
        )
        check(relationships == sorted(relationships, key=lambda r: r["id"]), "independent relation axis")
        tids = {t["id"]: t for t in schema["tables"]}
        check(len(tids) == len(schema["tables"]), "independent duplicate table identities")
        for table in schema["tables"]:
            check(
                set(table) == table_keys and all(set(c) == column_keys for c in table["columns"]),
                "independent table/column contract keys",
            )
            check(
                len({c["id"] for c in table["columns"]}) == len(table["columns"]),
                "independent duplicate column identities",
            )
        check(len({r["id"] for r in relationships}) == len(relationships), "independent duplicate relation identities")
        for relation in relationships:
            target = tids[relation["target_table"]]
            endpoint = relation["target_columns"]
            check(
                set(relation) == fk_keys
                and relation["on_update"] is None
                and relation["relationship_kind"] == "CURRENT_LOGICAL_ORM_REFERENCE",
                "independent logical relation metadata",
            )
            check(
                endpoint == target["primary_key"] or endpoint in target["unique_keys"],
                "independent reference key uniqueness",
            )
            check(
                relation["target_key_kind"] == ("PRIMARY_KEY" if endpoint == target["primary_key"] else "UNIQUE_KEY"),
                "independent key type",
            )
            check(
                relation["id"]
                == "fk:"
                + sha(
                    compact(
                        [relation["source_table"], relation["source_columns"][0], relation["target_table"], endpoint]
                    )
                ),
                "independent relationship identity",
            )
        expected_history = [
            {
                "source_model": key,
                "table_id": actual[key.rpartition(".")[0] + ".Historical" + key.rpartition(".")[2]]["id"],
                "constructor": sources[0],
            }
            for key, sources in expected_histories
        ]
        check(
            sorted(schema["history_population"], key=lambda x: x["source_model"])
            == sorted(expected_history, key=lambda x: x["source_model"]),
            "independent history population evidence",
        )
        check(
            schema["unresolved_mandatory"] == []
            and schema["native_recognition"] == "UNCHANGED; UNKNOWN remains native UNKNOWN"
            and schema["deployment_schema"] is None
            and schema["method_execution"] is False
            and schema["known_empty_semantics"] == "Empty sets only within the closed source-default logical schema",
            "independent scientific scope",
        )
        check(
            set(schema)
            == set(
                [
                    "boundary",
                    "boundary_digest",
                    "tables",
                    "relationships",
                    "history_population",
                    "candidate_inventory",
                    "external_candidates",
                    "generated_candidates",
                    "initialization",
                    "rules",
                    "unresolved_mandatory",
                    "native_recognition",
                    "deployment_schema",
                    "method_execution",
                    "known_empty_semantics",
                ]
            ),
            "independent schema contract keys",
        )
        return {
            "status": "INDEPENDENT_SOURCE_TO_ARTIFACT_VERIFIED",
            "remaining_mandatory": [],
            "tables": len(actual),
            "relationships": len(relationships),
        }
    return {
        "status": "PROVISIONAL_SOURCE_FACTS_CHECKED_NOT_COMPLETE_DCP",
        "ordinary_tables_checked": len(ordinary),
        "explicit_columns_checked": checked_columns,
        "declared_fk_occurrences_checked": len(expected_fks),
        "implicit_join_tables_checked": len(expected_joins),
        "history_tables_checked": len(expected_histories),
        "generated_fk_occurrences_checked": generated_fk_count,
        "module_coverage": module_coverage,
        "remaining_mandatory": [
            "closed app initialization/registration and non-model ancestry proof beyond model-module source declarations",
            "effective column creation order including app import/initialization closure",
            "independent complete stable table/column identities and candidate/owner closure",
        ],
        "actual_emitted_input": False,
        "method_execution": False,
    }
