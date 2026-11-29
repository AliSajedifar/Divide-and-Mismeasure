"""Independent Django source reconstruction, without the producer collector."""

import ast
import json
from collections import OrderedDict
from copy import deepcopy

from .dcp_django_catalog import Catalog
from .dcp_rules import compact
from .raw import check, sha

SCALARS = set(
    [
        "AutoField",
        "BigAutoField",
        "SmallAutoField",
        "BigIntegerField",
        "BinaryField",
        "BooleanField",
        "CharField",
        "DateField",
        "DateTimeField",
        "DecimalField",
        "DurationField",
        "EmailField",
        "FileField",
        "FilePathField",
        "FloatField",
        "GenericIPAddressField",
        "ImageField",
        "IntegerField",
        "JSONField",
        "PositiveBigIntegerField",
        "PositiveIntegerField",
        "PositiveSmallIntegerField",
        "SlugField",
        "SmallIntegerField",
        "TextField",
        "TimeField",
        "URLField",
        "UUIDField",
    ]
)
RELATIONS = {"ForeignKey", "OneToOneField", "ManyToManyField"}


class Checker:
    def __init__(self, raw, binding):
        self.raw, self.binding = raw, binding
        self.catalog = Catalog(raw, binding)
        self.module = {
            "ralph": "ralph.settings.base",
            "bytedeck": "hackerspace_online.settings",
            "inventree": "InvenTree.settings",
        }[raw.subject]
        self.config = {}
        self.config_provenance = []
        for node in self.catalog.tree(self.module).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                key = node.targets[0].id
                if key in {
                    "INSTALLED_APPS",
                    "SHARED_APPS",
                    "TENANT_APPS",
                    "DEFAULT_AUTO_FIELD",
                    "AUTH_USER_MODEL",
                    "TENANT_MODEL",
                    "TENANT_DOMAIN_MODEL",
                }:
                    self.config[key] = ast.literal_eval(node.value)
                    self.config_provenance.append(self.catalog.anchor(self.module, node))
        self.config.setdefault("AUTH_USER_MODEL", "auth.User")
        self.config.setdefault("DEFAULT_AUTO_FIELD", "django.db.models.AutoField")
        self.apps = [a.partition(".apps.")[0] for a in self.config["INSTALLED_APPS"]]
        if raw.subject == "inventree":
            self.apps = [a for a in self.apps if a != "django.contrib.sites"] + [
                "allauth.socialaccount.providers.saml",
                "allauth.socialaccount.providers.openid_connect",
            ]
        self.nodes = {}
        self.model_flags = {}
        self.descriptions = {}
        self.loaded = set()

    def constant(self, node, mod, stack=()):
        expression = ast.unparse(node)
        known = {
            "settings.AUTH_USER_MODEL": self.config["AUTH_USER_MODEL"],
            "settings.INSTALLED_APPS": self.apps,
            "settings.TENANT_MODEL": self.config.get("TENANT_MODEL"),
            "settings.TENANT_DOMAIN_MODEL": self.config.get("TENANT_DOMAIN_MODEL"),
            "app_settings.UNIQUE_EMAIL": True,
            "app_settings.DEFAULT_AUTO_FIELD": None,
            "allauth.app_settings.SITES_ENABLED": "django.contrib.sites" in self.apps,
            "app_settings.SITES_ENABLED": "django.contrib.sites" in self.apps,
        }
        if expression in known:
            return known[expression]
        try:
            return ast.literal_eval(node)
        except (ValueError, TypeError):
            pass
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not self.constant(node.operand, mod)
        if isinstance(node, ast.BoolOp):
            result = self.constant(node.values[0], mod)
            for value in node.values[1:]:
                if (isinstance(node.op, ast.Or) and result) or (isinstance(node.op, ast.And) and not result):
                    break
                result = self.constant(value, mod)
            return result
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            l, r = self.constant(node.left, mod), self.constant(node.comparators[0], mod)
            op = node.ops[0]
            if isinstance(op, ast.In):
                return l in r
            if isinstance(op, ast.NotIn):
                return l not in r
            if isinstance(op, ast.Eq):
                return l == r
            if isinstance(op, ast.NotEq):
                return l != r
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.constant(node.left, mod) + self.constant(node.right, mod)
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func) == "getattr"
            and len(node.args) == 3
            and ast.unparse(node.args[0]) == "settings"
        ):
            key = ast.literal_eval(node.args[1])
            return self.config.get(key, self.constant(node.args[2], mod))
        if isinstance(node, (ast.Name, ast.Attribute)):
            name = self.catalog.qualify(mod, node)
            module, _, attr = name.rpartition(".")
            check(name not in stack, "independent cyclic source constant")
            if module in self.catalog.files:
                for assignment in self.catalog.tree(module).body:
                    if isinstance(assignment, (ast.Assign, ast.AnnAssign)) and any(
                        isinstance(t, ast.Name) and t.id == attr
                        for t in (assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target])
                    ):
                        return self.constant(assignment.value, module, stack + (name,))
        raise ValueError("independent unbound schema expression " + mod + ": " + expression)

    def body(self, sequence, mod):
        todo = list(sequence)
        while todo:
            node = todo.pop(0)
            if isinstance(node, ast.If):
                todo[:0] = node.body if self.constant(node.test, mod) else node.orelse
            else:
                yield node

    def canonical(self, name):
        result = self.catalog.symbol(name)
        if result and isinstance(result[1], ast.ClassDef):
            mod, node, _ = result
            queue = [(n, n.name) for n in self.catalog.tree(mod).body if isinstance(n, ast.ClassDef)]
            while queue:
                n, qualified = queue.pop(0)
                if n is node:
                    return mod + "." + qualified
                queue.extend((c, qualified + "." + c.name) for c in n.body if isinstance(c, ast.ClassDef))
        return name

    def model(self, name, stack=()):
        name = self.canonical(name)
        if name in ("django.db.models.Model", "django.db.models.base.Model"):
            return True
        if name in self.model_flags:
            return self.model_flags[name]
        last = name.rsplit(".", 1)[-1]
        if (
            last
            in SCALARS
            | RELATIONS
            | {
                "Manager",
                "QuerySet",
                "ModelBase",
                "type",
                "object",
                "property",
                "str",
                "int",
                "float",
                "dict",
                "list",
                "set",
                "tuple",
                "Exception",
                "TypedDict",
                "Generic",
                "Protocol",
                "Enum",
                "EnumMeta",
                "IntEnum",
                "TextChoices",
                "IntegerChoices",
                "Choices",
                "ChoicesType",
            }
            or ".from_queryset(" in name
        ):
            return False
        check(name not in stack, "independent ancestry cycle")
        result = self.catalog.symbol(name)
        check(result and isinstance(result[1], ast.ClassDef), "independent missing class base " + name)
        mod, node, _ = result
        self.nodes[name] = (mod, node)
        flags = [self.model(self.catalog.qualify(mod, b), stack + (name,)) for b in node.bases]
        self.model_flags[name] = any(flags)
        return self.model_flags[name]

    def load(self, mod):
        if mod in self.loaded or mod not in self.catalog.files:
            return
        self.loaded.add(mod)
        mapping, stars = self.catalog.aliases(mod)
        for ref in list(mapping.values()) + stars:
            matches = [
                m
                for m in self.catalog.files
                if (ref == m or ref.startswith(m + "."))
                and any(m == a + ".models" or m.startswith(a + ".models.") for a in self.apps)
            ]
            if matches:
                self.load(max(matches, key=len))
        for node in self.catalog.tree(mod).body:
            if isinstance(node, ast.ClassDef):
                self.model(mod + "." + node.name)

    def field_kind(self, name, stack=()):
        tail = name.rsplit(".", 1)[-1]
        if name == "django_resized.forms.ImageField":
            choice = next(n for n in self.catalog.tree("django_resized.forms").body if isinstance(n, ast.Try))
            return "ImageField", [self.catalog.anchor("django_resized.forms", choice)]
        if self.canonical(name) == "timezone_field.fields.TimeZoneField":
            mod, cls, _ = self.catalog.symbol(name)
            return "CharField", [self.catalog.anchor(mod, cls)]
        if name.startswith("django.db.models.") and tail in SCALARS | RELATIONS:
            return tail, []
        if name.startswith("django.contrib.contenttypes.") and tail in {"GenericForeignKey", "GenericRelation"}:
            return tail, []
        if name in ("taggit.managers.TaggableManager", "djmoney.models.fields.MoneyField"):
            module, cls, _ = self.catalog.symbol(name)
            return tail, [self.catalog.anchor(module, cls)]
        if name in stack:
            return None, []
        result = self.catalog.symbol(name)
        if not result or not isinstance(result[1], ast.ClassDef):
            return None, []
        mod, cls, _ = result
        if any(self.catalog.qualify(mod, b) == "django.db.models.Field" for b in cls.bases):
            methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "get_internal_type"]
            if methods and len(methods[0].body) == 1 and isinstance(methods[0].body[0], ast.Return):
                scalar = ast.literal_eval(methods[0].body[0].value)
                check(scalar in SCALARS, "independent custom storage type")
                return scalar, [self.catalog.anchor(mod, cls)]
        for base in cls.bases:
            kind, ancestors = self.field_kind(self.catalog.qualify(mod, base), stack + (name,))
            if kind:
                return kind, [self.catalog.anchor(mod, cls)] + ancestors
        return None, []

    def target(self, node, mod):
        expr = ast.unparse(node)
        if expr in ("settings.AUTH_USER_MODEL", "get_user_model()", "allauth_app_settings.USER_MODEL"):
            return self.config["AUTH_USER_MODEL"]
        if expr in ("settings.TENANT_MODEL", "get_tenant_model()"):
            return self.config["TENANT_MODEL"]
        if isinstance(node, ast.Constant):
            return node.value
        if expr.startswith("oauth2_settings."):
            return self.constant(ast.Name(id=expr.rsplit(".", 1)[-1]), "oauth2_provider.settings")
        try:
            value = self.constant(node, mod)
            if isinstance(value, str):
                return value
        except ValueError:
            pass
        if isinstance(node, ast.Name):
            for assignment in self.catalog.tree(mod).body:
                if isinstance(assignment, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == node.id for t in assignment.targets
                ):
                    value = assignment.value
                    if isinstance(value, ast.Call) and ast.unparse(value.func) in (
                        "get_user_model",
                        "get_tenant_model",
                    ):
                        return self.config[
                            "AUTH_USER_MODEL" if ast.unparse(value.func) == "get_user_model" else "TENANT_MODEL"
                        ]
        return self.canonical(self.catalog.qualify(mod, node))

    def describe(self, name, stack=()):
        name = self.canonical(name)
        if name in self.descriptions:
            return self.descriptions[name]
        check(name not in stack, "independent field inheritance cycle")
        mod, node = self.nodes[name]
        ancestors = []
        for base in node.bases:
            parent = self.canonical(self.catalog.qualify(mod, base))
            if parent not in ("django.db.models.Model", "django.db.models.base.Model") and self.model(parent):
                ancestors.append((parent, self.describe(parent, stack + (name,))))
        meta = {}
        constraints = []
        namespace = {}
        fields = OrderedDict()
        generic = []
        parents = []
        for statement in self.body(node.body, mod):
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                if len(targets) == 1 and isinstance(targets[0], ast.Name):
                    namespace[targets[0].id] = statement
        metaclasses = [n for n in node.body if isinstance(n, ast.ClassDef) and n.name == "Meta"]
        inherited_constraints = []
        if metaclasses and metaclasses[-1].bases:
            for base in reversed(metaclasses[-1].bases):
                owner = self.canonical(self.catalog.qualify(mod, base).removesuffix(".Meta"))
                inherited = self.describe(owner, stack + (name,))
                meta.update(deepcopy(inherited["meta_class_attributes"]))
                inherited_constraints = deepcopy(inherited["meta_class_constraints"])
        elif not metaclasses:
            for _, parent in ancestors:
                if parent["meta_class_attributes"] or parent["meta_class_constraints"]:
                    meta = deepcopy(parent["meta_class_attributes"])
                    inherited_constraints = deepcopy(parent["meta_class_constraints"])
                    break
        if metaclasses:
            for n in self.body(metaclasses[-1].body, mod):
                if isinstance(n, ast.Assign):
                    attr = ast.unparse(n.targets[0])
                    if attr in {
                        "abstract",
                        "proxy",
                        "db_table",
                        "app_label",
                        "swappable",
                        "managed",
                        "unique_together",
                        "order_with_respect_to",
                    }:
                        meta[attr] = self.constant(n.value, mod)
                    if attr == "constraints":
                        constraints = list(n.value.elts)
                        inherited_constraints = []
                elif (
                    isinstance(n, ast.Expr)
                    and isinstance(n.value, ast.Call)
                    and ast.unparse(n.value.func) == "constraints.append"
                ):
                    constraints.extend(n.value.args)
        for attr, assignment in namespace.items():
            call = assignment.value
            if not isinstance(call, ast.Call):
                continue
            constructor = self.catalog.qualify(mod, call.func)
            wrapper = constructor
            wrapper_sources = []
            if constructor in {"ralph.lib.mixins.fields.NUMP", "django_cryptography.fields.encrypt"}:
                check(call.args and isinstance(call.args[0], ast.Call), "independent wrapper input")
                sm, sn, _ = self.catalog.symbol(constructor)
                wrapper_sources = [self.catalog.anchor(sm, sn)]
                call = call.args[0]
                constructor = self.catalog.qualify(mod, call.func)
            kind, proof = self.field_kind(constructor)
            proof = wrapper_sources + proof
            if kind is None:
                check(
                    not constructor.rsplit(".", 1)[-1].endswith(("Field", "ForeignKey", "ManyToMany", "OneToOne")),
                    "independent unrecognized field constructor " + constructor,
                )
                continue
            if wrapper == "django_cryptography.fields.encrypt":
                kind = "BinaryField"
            kw = {k.arg: k.value for k in call.keywords}
            check(None not in kw, "independent dynamic field kwargs")
            options = {
                k: self.constant(v, mod)
                for k, v in kw.items()
                if k
                in {
                    "null",
                    "unique",
                    "primary_key",
                    "db_column",
                    "db_constraint",
                    "to_field",
                    "through_fields",
                    "db_table",
                    "parent_link",
                }
            }
            if constructor == "ralph.lib.mixins.fields.TicketIdField":
                options.setdefault("null", True)
            if constructor == "InvenTree.fields.InvenTreeNotesField":
                options["null"] = True
            endpoint = (
                self.target(call.args[0] if call.args else kw["to"], mod)
                if kind in RELATIONS | {"GenericRelation"}
                else None
            )
            field = {
                "field": attr,
                "kind": kind,
                "options": options,
                "target": endpoint,
                "through": self.target(kw["through"], mod) if "through" in kw else None,
                "default": ast.unparse(kw["default"]) if "default" in kw else None,
                "delete": ast.unparse(kw["on_delete"])
                if "on_delete" in kw
                else ast.unparse(call.args[1])
                if kind in {"ForeignKey", "OneToOneField"} and len(call.args) > 1
                else None,
                "source": [self.catalog.anchor(mod, assignment)],
                "custom": proof,
                "order": (self.ranks[mod], assignment.lineno, assignment.col_offset, 0),
            }
            if self.canonical(constructor) == "django_extensions.db.fields.json.JSONField" and "default" not in kw:
                field["default"] = "dict"
            if kind == "MoneyField":
                field["currency_field"] = (
                    self.constant(kw["currency_field_name"], mod) if "currency_field_name" in kw else attr + "_currency"
                )
                field["currency_default"] = (
                    "currency_code_default"
                    if "InvenTreeModelMoneyField" in constructor
                    else ast.unparse(kw["default_currency"])
                    if "default_currency" in kw
                    else None
                )
            if constructor.endswith("InvenTreeCustomStatusModelField"):
                field["status_companion"] = True
            if kind in {"GenericForeignKey", "GenericRelation", "TaggableManager"}:
                field["arguments"] = [ast.unparse(n) for n in call.args]
                generic.append(field)
            else:
                fields[attr] = field
        for attr, f in list(fields.items()):
            if f["kind"] == "MoneyField":
                extra = deepcopy(f)
                extra.update(
                    field=f["currency_field"],
                    kind="CharField",
                    options={"null": f["options"].get("null", False)},
                    target=None,
                    default=f["currency_default"],
                    order=f["order"][:-1] + (-1,),
                )
                fields[extra["field"]] = extra
                f["kind"] = "DecimalField"
            if f.get("status_companion"):
                extra = deepcopy(f)
                extra.update(
                    field=attr + "_custom_key",
                    kind="PositiveIntegerField",
                    options={"null": True},
                    default="None",
                    order=(self.ranks[mod], node.end_lineno, 0, len(fields)),
                )
                extra.pop("status_companion", None)
                fields[extra["field"]] = extra
        for parent, ancestor in ancestors:
            if ancestor["meta"].get("abstract"):
                for key, field in ancestor["fields"].items():
                    if key not in namespace and key not in fields:
                        fields[key] = dict(field)
                generic.extend(ancestor["generic"])
            else:
                parents.append(parent)
        tree_model = name == "mptt.models.MPTTModel" or any(d["tree_model"] for _, d in ancestors)
        if (
            tree_model
            and not (meta.get("abstract") or meta.get("proxy"))
            and not any(d["tree_model"] and not d["meta"].get("abstract") for _, d in ancestors)
        ):
            source_mod, source_class, _ = self.catalog.symbol("mptt.models.MPTTModelBase")
            for index, attr in enumerate(("lft", "rght", "tree_id", "level")):
                if attr not in fields:
                    fields[attr] = {
                        "field": attr,
                        "kind": "PositiveIntegerField",
                        "options": {},
                        "target": None,
                        "through": None,
                        "default": None,
                        "delete": None,
                        "source": [self.catalog.anchor(mod, node)],
                        "custom": [self.catalog.anchor(source_mod, source_class)],
                        "order": (self.ranks[mod], node.end_lineno, 1, index),
                    }
        constraint_records = inherited_constraints
        for call in constraints:
            check(isinstance(call, ast.Call), "independent dynamic constraint")
            kwargs = {k.arg: k.value for k in call.keywords}
            constraint_records.append(
                {
                    "kind": ast.unparse(call.func).rsplit(".", 1)[-1],
                    "fields": self.constant(kwargs["fields"], mod) if "fields" in kwargs else [],
                    "condition": ast.unparse(kwargs["condition"]) if "condition" in kwargs else None,
                    "expression": ast.unparse(call),
                    "source": self.catalog.anchor(mod, call),
                }
            )
        result = {
            "module": mod,
            "name": node.name,
            "source": [self.catalog.anchor(mod, node)],
            "meta": meta,
            "fields": fields,
            "generic": generic,
            "parents": parents,
            "constraints": constraint_records,
            "tree_model": tree_model,
        }
        for _, ancestor in ancestors:
            result["source"].extend(s for s in ancestor["source"] if s not in result["source"])
        if metaclasses:
            result["meta_class_attributes"] = (
                {k: v for k, v in meta.items() if k != "abstract"} if meta.get("abstract") else {}
            )
            result["meta_class_constraints"] = deepcopy(constraint_records) if meta.get("abstract") else []
        else:
            result["meta_class_attributes"] = deepcopy(meta)
            result["meta_class_constraints"] = deepcopy(constraint_records)
        self.descriptions[name] = result
        return result

    def collect(self):
        for app in self.apps:
            self.load(app + ".models")
        while True:
            old = len(self.loaded)
            for mod, _ in list(self.nodes.values()):
                if any(mod == a + ".models" or mod.startswith(a + ".models.") for a in self.apps):
                    self.load(mod)
            if old == len(self.loaded):
                break
        modules = {m for m, _ in self.nodes.values()}
        ordered = []
        done = set()

        def order(mod):
            if mod in done:
                return
            done.add(mod)
            imports, stars = self.catalog.aliases(mod)
            for value in list(imports.values()) + stars:
                matches = [m for m in modules if value == m or value.startswith(m + ".")]
                if matches:
                    order(max(matches, key=len))
            ordered.append(mod)

        for app in self.apps:
            if app + ".models" in modules:
                order(app + ".models")
        for mod in sorted(modules):
            order(mod)
        self.ranks = {m: i for i, m in enumerate(ordered)}
        for name in list(self.nodes):
            if self.model(name):
                self.describe(name)

    def app(self, d):
        matches = [a for a in self.apps if d["module"] == a or d["module"].startswith(a + ".")]
        if d["meta"].get("app_label"):
            return d["meta"]["app_label"]
        check(matches, "independent app identity " + d["module"])
        return max(matches, key=len).rsplit(".", 1)[-1]

    def package(self, d):
        matches = [a for a in self.apps if d["module"] == a or d["module"].startswith(a + ".")]
        if matches:
            return max(matches, key=len)
        matches = [a for a in self.apps if a.rsplit(".", 1)[-1] == self.app(d)]
        check(len(matches) == 1, "independent explicit app label")
        return matches[0]

    def namespaces(self, d):
        if self.raw.subject != "bytedeck":
            return [""]
        a = self.package(d)
        out = []
        for family, label in [("SHARED_APPS", "SHARED"), ("TENANT_APPS", "TENANT:{schema}")]:
            if a in self.config[family]:
                out.append(label)
        check(out, "independent unrouted selected model")
        return out

    def default_pk(self, d):
        mod = self.package(d) + ".apps"
        if mod in self.catalog.files:
            for cls in self.catalog.tree(mod).body:
                if isinstance(cls, ast.ClassDef):
                    for n in cls.body:
                        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "default_auto_field":
                            return self.constant(n.value, mod).rsplit(".", 1)[-1], [self.catalog.anchor(mod, n)]
        return self.config["DEFAULT_AUTO_FIELD"].rsplit(".", 1)[-1], self.config_provenance

    def verify(self, schema):
        """Check actual ordered artifacts against this collector's own declarations."""
        self.collect()
        self.config = json.loads(json.dumps(self.config))
        self.descriptions = json.loads(json.dumps(self.descriptions))
        from .dcp_django_check_scope import verify_scope

        verify_scope(self, schema["initialization_scope"])
        boundary = {
            "rule_version": "PY046_DJANGO_FINITE_SOURCE_V2",
            "subject": self.raw.subject,
            "mode": "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS",
            "configuration": "SOURCE_DEFAULTS_NO_ENVIRONMENT_OR_DEPLOYED_STATE",
            "settings": self.config,
            "selected_apps": self.apps,
            "settings_contributors": self.config_provenance,
            "version_authority": self.binding["version_authority"],
            "initialization_scope_sha256": sha(compact(schema["initialization_scope"])),
            "namespace_policy": "SHARED_AND_SYMBOLIC_TENANT_WITH_SHARED_SEARCH_PATH_FALLBACK"
            if self.raw.subject == "bytedeck"
            else "DEFAULT_LOGICAL_NAMESPACE",
            "migrations": "OUTSIDE_BOUNDARY",
            "method_execution": False,
        }
        digest = sha(compact(boundary))
        check(
            schema["boundary"] == boundary and schema["boundary_digest"] == digest, "independent selected configuration"
        )
        selected = {}
        states = {}
        for name, d in self.descriptions.items():
            if d["meta"].get("abstract"):
                state = "ABSTRACT_MODEL"
            elif d["meta"].get("proxy"):
                state = "PROXY_MODEL"
            elif (
                d["meta"].get("swappable") == "AUTH_USER_MODEL"
                and (self.app(d) + "." + d["name"]).lower() != self.config["AUTH_USER_MODEL"].lower()
            ):
                state = "SWAPPED_OUT_MODEL"
            else:
                state = "SELECTED_LOGICAL_MODEL"
                selected[name] = d
            states[name] = state

        def endpoint(ref, origin):
            if ref == "self":
                return origin
            name = self.canonical(ref)
            if name in selected:
                return name
            if name in self.descriptions and self.descriptions[name]["meta"].get("proxy"):
                bases = self.descriptions[name]["parents"]
                check(len(bases) == 1, "independent proxy base")
                return endpoint(bases[0], origin)
            matches = [
                key
                for key, d in selected.items()
                if (self.app(d) + "." + d["name"]).lower() == ref.lower()
                or ("." not in ref and d["name"].lower() == ref.lower() and self.app(d) == self.app(selected[origin]))
            ]
            check(len(matches) == 1, "independent exact model endpoint " + ref)
            return matches[0]

        def table_id(ns, name):
            return "table:" + sha(
                compact(["PY046_DCP_TABLE_V2", self.raw.subject, self.raw.git["commit"], digest, ns, name])
            )

        def column_id(table, name):
            return "column:" + sha(compact(["PY046_DCP_COLUMN_V1", table, name]))

        tables = schema["tables"]
        by_id = {t["id"]: t for t in tables}
        check(len(by_id) == len(tables), "independent duplicate table identity")
        check(
            tables == sorted(tables, key=lambda t: (t["namespace"].encode(), t["name"].encode(), t["id"].encode())),
            "independent explicit table axis",
        )
        expected_ids = set()
        ordinary = {}
        field_rows = {}
        foreign = []
        many = []
        generics = []
        through = []
        for model, d in selected.items():
            for ns in self.namespaces(d):
                name = d["meta"].get("db_table", self.app(d) + "_" + d["name"].lower())
                key = table_id(ns, name)
                check(key in by_id, "independent missing selected table " + model)
                t = by_id[key]
                expected_ids.add(key)
                ordinary[model, ns] = t
                owner = d["source"][0]["file_id"]
                entity = None
                if owner:
                    found = [
                        e["id"]
                        for e in self.raw.entities.values()
                        if e["kind"] == "TYPE" and e["file_id"] == owner and e["span"] == d["source"][0]["span"]
                    ]
                    check(len(found) == 1, "independent native model identity")
                    entity = found[0]
                wanted = {
                    "id": key,
                    "namespace": ns,
                    "name": name,
                    "model_name": model,
                    "model_entity_id": entity,
                    "owner_file_ids": [owner] if owner else [],
                    "contributors": d["source"],
                    "rules": ["DJANGO_MODEL_BASE", "DJANGO_OPTIONS"],
                    "implicit": False,
                    "declared_constraints": d["constraints"],
                    "managed": d["meta"].get("managed", True),
                }
                check(
                    set(t) == set(wanted) | {"columns", "primary_key", "unique_keys"}, "independent table metadata keys"
                )
                check(
                    all(t[k] == v for k, v in wanted.items()), "independent table identity/owner/contributor " + model
                )
                fields = sorted(d["fields"].values(), key=lambda f: f["order"])
                for base in d["parents"]:
                    base = endpoint(base, model)
                    if not any(
                        f["options"].get("parent_link") and endpoint(f["target"], model) == base for f in fields
                    ):
                        fields.insert(
                            0,
                            {
                                "field": self.descriptions[base]["name"].lower() + "_ptr",
                                "kind": "OneToOneField",
                                "options": {
                                    "parent_link": True,
                                    "primary_key": not any(f["options"].get("primary_key") for f in fields),
                                },
                                "target": base,
                                "through": None,
                                "default": None,
                                "delete": "models.CASCADE",
                                "source": d["source"]
                                + [s for s in self.descriptions[base]["source"] if s not in d["source"]],
                                "custom": [],
                            },
                        )
                cols = []
                for f in fields:
                    if f["kind"] == "ManyToManyField":
                        many.append((model, t, f, endpoint(f["target"], model)))
                        continue
                    options = f["options"]
                    physical = options.get("db_column", f["field"] + ("_id" if f["target"] else ""))
                    col = {
                        "id": column_id(key, physical),
                        "name": physical,
                        "field_name": f["field"],
                        "constructor": f["kind"],
                        "nullable": options.get("null", False),
                        "primary_key": options.get("primary_key", False),
                        "unique": options.get("unique", f["kind"] == "OneToOneField"),
                        "default_expression": f["default"],
                        "contributors": f["source"],
                        "rules": ["DJANGO_FIELD", "DJANGO_RELATED_FIELD"] if f["target"] else ["DJANGO_FIELD"],
                        "custom_field_rules": f["custom"],
                    }
                    cols.append(col)
                    if f["target"]:
                        foreign.append((t, col, f, endpoint(f["target"], model)))
                if not any(c["primary_key"] for c in cols):
                    auto, proof = self.default_pk(d)
                    cols.insert(
                        0,
                        {
                            "id": column_id(key, "id"),
                            "name": "id",
                            "field_name": "id",
                            "constructor": auto,
                            "nullable": False,
                            "primary_key": True,
                            "unique": False,
                            "default_expression": None,
                            "contributors": d["source"] + proof,
                            "rules": ["DJANGO_DEFAULT_PK"],
                            "custom_field_rules": [],
                        },
                    )
                check(t["columns"] == cols, "independent ordered columns/default/generated/storage/provenance " + model)
                pk = [c["id"] for c in cols if c["primary_key"]]
                check(len(pk) == 1 and t["primary_key"] == pk, "independent ordered primary key")
                keys = [[c["id"]] for c in cols if c["unique"]]
                tuples = d["meta"].get("unique_together", [])
                if tuples and isinstance(tuples[0], str):
                    tuples = [tuples]
                tuples = list(tuples) + [
                    c["fields"]
                    for c in d["constraints"]
                    if c["kind"] == "UniqueConstraint" and c["condition"] is None and c["fields"]
                ]
                for names in tuples:
                    group = []
                    for field in names:
                        found = [c["id"] for c in cols if c["field_name"] == field]
                        check(len(found) == 1, "independent unique field")
                        group += found
                    keys.append(group)
                check(t["unique_keys"] == keys, "independent ordered unique keys " + model)
                field_rows[model, ns] = fields
                for f in d["generic"]:
                    generics.append(
                        {
                            "source_table": key,
                            "field": f["field"],
                            "kind": f["kind"],
                            "arguments": f["arguments"],
                            "target_expression": f["target"],
                            "target_universe": "NOT_A_CONCRETE_FOREIGN_KEY",
                            "contributors": f["source"],
                            "custom_field_rules": f["custom"],
                        }
                    )

        def route(model, ns):
            if (model, ns) in ordinary:
                return ordinary[model, ns]
            check(
                self.raw.subject == "bytedeck" and ns == "TENANT:{schema}" and (model, "SHARED") in ordinary,
                "independent namespace endpoint",
            )
            return ordinary[model, "SHARED"]

        for model, left, f, target in many:
            right = route(target, left["namespace"])
            if f["through"]:
                join = route(endpoint(f["through"], model), left["namespace"])
                through.append(
                    {
                        "source_table": left["id"],
                        "field": f["field"],
                        "target_table": right["id"],
                        "through_table": join["id"],
                        "through_fields": f["options"].get("through_fields"),
                        "contributors": f["source"],
                    }
                )
                continue
            physical = f["options"].get("db_table", left["name"] + "_" + f["field"])
            key = table_id(left["namespace"], physical)
            check(key in by_id and key not in expected_ids, "independent implicit through identity")
            expected_ids.add(key)
            names = [selected[model]["name"].lower(), selected[target]["name"].lower()]
            if names[0] == names[1]:
                names = ["from_" + names[0], "to_" + names[1]]
            auto, _ = self.default_pk(selected[model])
            cols = []
            for index, (attr, kind) in enumerate([("id", auto)] + [(n, "ForeignKey") for n in names]):
                name = attr + ("_id" if index else "")
                col = {
                    "id": column_id(key, name),
                    "name": name,
                    "field_name": attr,
                    "constructor": kind,
                    "nullable": False,
                    "primary_key": index == 0,
                    "unique": False,
                    "default_expression": None,
                    "contributors": f["source"],
                    "rules": ["DJANGO_IMPLICIT_THROUGH"],
                    "custom_field_rules": [],
                }
                cols.append(col)
                if index:
                    foreign.append(
                        (
                            by_id[key],
                            col,
                            {
                                **f,
                                "options": {"db_constraint": f["options"].get("db_constraint", True)},
                                "delete": "models.CASCADE",
                            },
                            model if index == 1 else target,
                        )
                    )
            expected = {
                "id": key,
                "namespace": left["namespace"],
                "name": physical,
                "model_name": model + "_" + f["field"],
                "model_entity_id": None,
                "columns": cols,
                "primary_key": [cols[0]["id"]],
                "unique_keys": [[c["id"] for c in cols[1:]]],
                "owner_file_ids": [],
                "contributors": f["source"],
                "rules": ["DJANGO_IMPLICIT_THROUGH"],
                "implicit": True,
                "declared_constraints": [],
                "managed": left["managed"] or right["managed"],
            }
            check(by_id[key] == expected, "independent implicit through construction")
        check(expected_ids == set(by_id), "independent unexpected or missing model table")
        rels = []
        for table, col, f, model in foreign:
            target = route(model, table["namespace"])
            to = f["options"].get("to_field")
            columns = (
                target["primary_key"] if to is None else [c["id"] for c in target["columns"] if c["field_name"] == to]
            )
            check(
                columns and (columns == target["primary_key"] or columns in target["unique_keys"]),
                "independent unique FK target",
            )
            rels.append(
                {
                    "id": "fk:" + sha(compact([table["id"], col["id"], target["id"], columns])),
                    "source_table": table["id"],
                    "source_columns": [col["id"]],
                    "target_table": target["id"],
                    "target_columns": columns,
                    "target_key_kind": "PRIMARY_KEY" if columns == target["primary_key"] else "UNIQUE_KEY",
                    "on_delete": f["delete"],
                    "on_update": None,
                    "db_constraint": f["options"].get("db_constraint", True),
                    "relationship_kind": "CURRENT_LOGICAL_ORM_REFERENCE",
                    "contributors": f["source"],
                    "rules": ["DJANGO_RELATED_FIELD"],
                }
            )
        check(len({r["id"] for r in rels}) == len(rels), "independent duplicate relationship occurrence")
        check(
            schema["relationships"] == sorted(rels, key=lambda r: r["id"]),
            "independent exact logical FK endpoint and provenance",
        )
        for entry in through:
            links = []
            join = by_id[entry["through_table"]]
            for side, target in enumerate((entry["source_table"], entry["target_table"])):
                choices = [r for r in rels if r["source_table"] == join["id"] and r["target_table"] == target]
                if entry["through_fields"]:
                    field = entry["through_fields"][side]
                    ids = [c["id"] for c in join["columns"] if c["field_name"] == field]
                    choices = [r for r in choices if r["source_columns"] == ids]
                elif entry["source_table"] == entry["target_table"]:
                    axis = {c["id"]: i for i, c in enumerate(join["columns"])}
                    choices = sorted(choices, key=lambda r: axis[r["source_columns"][0]])[side : side + 1]
                check(len(choices) == 1, "independent explicit through endpoint")
                links.append(choices[0]["id"])
            entry["endpoint_relationship_ids"] = links
        check(
            schema["generic_relationships"] == generics and schema["explicit_through"] == through,
            "independent generic/through evidence",
        )
        declarations = [
            {"name": name, "disposition": states[name], "source": d["source"]}
            for name, d in sorted(self.descriptions.items())
        ]
        check(schema["declaration_inventory"] == declarations, "independent external/native declaration census")
        by_span = {
            (d["source"][0]["file_id"], tuple(d["source"][0]["span"])): name for name, d in self.descriptions.items()
        }
        candidates = []
        for entity in self.raw.bundle["entities"]:
            if entity["kind"] != "TYPE":
                continue
            source = self.raw.files[entity["file_id"]]
            model = by_span.get((entity["file_id"], tuple(entity["span"])))
            candidates.append(
                {
                    "id": entity["id"],
                    "file_id": entity["file_id"],
                    "name": entity["name"],
                    "path": source["path"],
                    "span": entity["span"],
                    "role": source["role"],
                    "source_sha256": source["sha256"],
                    "disposition": states[model]
                    if model
                    else "OUTSIDE_PROVEN_SCHEMA_CONSTRUCTION; NATIVE_RECOGNITION_UNCHANGED",
                }
            )
        check(schema["candidate_inventory"] == candidates, "independent complete native candidate census")
        ancestry = []
        for name, (module, node) in sorted(self.nodes.items()):
            source = self.catalog.anchor(module, node)
            source.pop("text")
            ancestry.append(
                {
                    "name": name,
                    "is_model_by_source_ancestry": self.model_flags.get(name, False),
                    "source": source,
                    "bases": [self.canonical(self.catalog.qualify(module, b)) for b in node.bases],
                }
            )
        check(
            schema["ancestry_candidate_inventory"] == ancestry, "independent source ancestry and non-model candidates"
        )
        generated = [
            {
                "table_id": t["id"],
                "name": t["model_name"],
                "disposition": "GENERATED_IMPLICIT_THROUGH_MODEL",
                "contributors": t["contributors"],
                "owner_state": "PROVEN_NO_EXCLUSIVE_ADMITTED_MODULE",
            }
            for t in tables
            if t["implicit"]
        ]
        check(schema["generated_candidate_inventory"] == generated, "independent generated model candidate census")
        check(
            schema["unresolved_mandatory"] == []
            and schema["native_recognition"] == "UNCHANGED; UNKNOWN remains native UNKNOWN"
            and schema["deployment_schema"] is None
            and schema["method_execution"] is False,
            "independent unknown/empty/runtime boundary",
        )
        check(
            set(schema)
            == {
                "boundary",
                "boundary_digest",
                "tables",
                "relationships",
                "generic_relationships",
                "explicit_through",
                "candidate_inventory",
                "declaration_inventory",
                "unresolved_mandatory",
                "native_recognition",
                "deployment_schema",
                "method_execution",
                "initialization_scope",
                "ancestry_candidate_inventory",
                "generated_candidate_inventory",
            },
            "independent schema metadata keys",
        )
        return {
            "status": "INDEPENDENT_SOURCE_RECONSTRUCTION_VERIFIED",
            "tables": len(tables),
            "columns": sum(len(t["columns"]) for t in tables),
            "relationships": len(rels),
        }
