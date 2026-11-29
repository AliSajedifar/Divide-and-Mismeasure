"""Finite Django source producer. No application/framework imports or evaluation."""

import ast
from copy import deepcopy

from .dcp_django_catalog import Catalog
from .dcp_rules import compact
from .raw import check, sha

VERSION = "PY046_DJANGO_FINITE_SOURCE_V2"
FIELDS = set(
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
        "ForeignKey",
        "OneToOneField",
        "ManyToManyField",
    ]
)
STRUCTURAL = set(
    [
        "null",
        "unique",
        "primary_key",
        "db_column",
        "db_constraint",
        "to_field",
        "through",
        "through_fields",
        "db_table",
        "parent_link",
    ]
)


class Producer:
    def __init__(self, raw, binding):
        self.raw, self.binding = raw, binding
        self.cat = Catalog(raw, binding)
        self.classes, self.models, self.order, self.visited = {}, {}, [], set()
        self.constants = {}
        self.settings_module = {
            "ralph": "ralph.settings.base",
            "bytedeck": "hackerspace_online.settings",
            "inventree": "InvenTree.settings",
        }[raw.subject]
        self.settings, self.setting_sources = {}, []
        for n in self.cat.tree(self.settings_module).body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                key = n.targets[0].id
                try:
                    self.constants[self.settings_module + "." + key] = ast.literal_eval(n.value)
                except (ValueError, TypeError):
                    pass
                if key in {
                    "INSTALLED_APPS",
                    "SHARED_APPS",
                    "TENANT_APPS",
                    "DEFAULT_AUTO_FIELD",
                    "AUTH_USER_MODEL",
                    "TENANT_MODEL",
                    "TENANT_DOMAIN_MODEL",
                }:
                    self.settings[key] = ast.literal_eval(n.value)
                    self.setting_sources.append(self.cat.anchor(self.settings_module, n))
        self.settings.setdefault("AUTH_USER_MODEL", "auth.User")
        self.settings.setdefault("DEFAULT_AUTO_FIELD", "django.db.models.AutoField")
        self.apps = [x.split(".apps.")[0] for x in self.settings["INSTALLED_APPS"]]
        if raw.subject == "inventree":
            self.apps.remove("django.contrib.sites")
            self.apps += ["allauth.socialaccount.providers.saml", "allauth.socialaccount.providers.openid_connect"]
        self.constants.update(
            {
                "settings.AUTH_USER_MODEL": self.settings["AUTH_USER_MODEL"],
                "app_settings.UNIQUE_EMAIL": True,
                "allauth.app_settings.SITES_ENABLED": "django.contrib.sites" in self.apps,
                "app_settings.SITES_ENABLED": "django.contrib.sites" in self.apps,
                "settings.INSTALLED_APPS": self.apps,
                "app_settings.DEFAULT_AUTO_FIELD": None,
                "'rest_framework.authtoken' in settings.INSTALLED_APPS": "rest_framework.authtoken" in self.apps,
                "settings.TENANT_MODEL": self.settings.get("TENANT_MODEL"),
                "settings.TENANT_DOMAIN_MODEL": self.settings.get("TENANT_DOMAIN_MODEL"),
            }
        )

    def literal(self, node, module):
        text = ast.unparse(node)
        if text in self.constants:
            return self.constants[text]
        try:
            return ast.literal_eval(node)
        except (ValueError, TypeError):
            pass
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not self.literal(node.operand, module)
        if isinstance(node, ast.BoolOp):
            value = self.literal(node.values[0], module)
            for part in node.values[1:]:
                if (isinstance(node.op, ast.Or) and value) or (isinstance(node.op, ast.And) and not value):
                    break
                value = self.literal(part, module)
            return value
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = self.literal(node.left, module), self.literal(node.comparators[0], module)
            if isinstance(node.ops[0], ast.In):
                return left in right
            if isinstance(node.ops[0], ast.NotIn):
                return left not in right
            if isinstance(node.ops[0], ast.Eq):
                return left == right
            if isinstance(node.ops[0], ast.NotEq):
                return left != right
        if isinstance(node, (ast.Name, ast.Attribute)):
            q = self.cat.qualify(module, node)
            if q in self.constants:
                return self.constants[q]
            mod, _, name = q.rpartition(".")
            if mod in self.cat.files:
                for n in self.cat.tree(mod).body:
                    if isinstance(n, (ast.Assign, ast.AnnAssign)) and any(
                        isinstance(t, ast.Name) and t.id == name
                        for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
                    ):
                        return self.literal(n.value, mod)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.literal(node.left, module) + self.literal(node.right, module)
        if (
            isinstance(node, ast.Call)
            and ast.unparse(node.func) == "getattr"
            and len(node.args) == 3
            and ast.unparse(node.args[0]) == "settings"
        ):
            key = ast.literal_eval(node.args[1])
            return self.settings.get(key, self.literal(node.args[2], module))
        raise ValueError("unbound schema expression " + module + ": " + text)

    def statements(self, body, module):
        for node in body:
            if isinstance(node, ast.If):
                yield from self.statements(node.body if self.literal(node.test, module) else node.orelse, module)
            else:
                yield node

    def canonical(self, name):
        result = self.cat.symbol(name)
        if result:
            mod, node, _ = result

            # Preserve nested class qualifications, while resolving re-exports.
            def search(body, prefix=""):
                for n in body:
                    if isinstance(n, ast.ClassDef):
                        current = prefix + n.name
                        if n is node:
                            return current
                        found = search(n.body, current + ".")
                        if found:
                            return found

            if isinstance(node, ast.ClassDef):
                return mod + "." + search(self.cat.tree(mod).body)
        return name

    def membership(self, name, active=()):
        name = self.canonical(name)
        if name in {"django.db.models.Model", "django.db.models.base.Model"}:
            return True
        if name in self.models:
            return self.models[name]
        leaf = name.rsplit(".", 1)[-1]
        if leaf in FIELDS or leaf in {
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
        }:
            return False
        if ".from_queryset(" in name:
            return False
        check(name not in active, "model inheritance cycle " + name)
        result = self.cat.symbol(name)
        check(result is not None, "unresolved class ancestry " + name)
        module, node, _ = result
        check(isinstance(node, ast.ClassDef), "non-class base requires factory interpretation " + name)
        self.classes[name] = (module, node)
        bases = [self.cat.qualify(module, b) for b in node.bases]
        outcomes = [self.membership(base, active + (name,)) for base in bases]
        self.models[name] = any(outcomes)
        return self.models[name]

    def visit(self, module):
        if module in self.visited or module not in self.cat.files:
            return
        self.visited.add(module)
        aliases, stars = self.cat.aliases(module)
        for target in list(aliases.values()) + stars:
            candidates = [
                m
                for m in self.cat.files
                if (target == m or target.startswith(m + "."))
                and any(m == a + ".models" or m.startswith(a + ".models.") for a in self.apps)
            ]
            if candidates:
                self.visit(max(candidates, key=len))
        for node in self.cat.tree(module).body:
            if isinstance(node, ast.ClassDef):
                name = module + "." + node.name
                self.membership(name)
                self.order.append(name)

    def root_field(self, name, seen=()):
        leaf = name.rsplit(".", 1)[-1]
        if name == "django_resized.forms.ImageField":
            node = next(n for n in self.cat.tree("django_resized.forms").body if isinstance(n, ast.Try))
            return "ImageField", [self.cat.anchor("django_resized.forms", node)]
        if self.canonical(name) == "timezone_field.fields.TimeZoneField":
            mod, node, _ = self.cat.symbol(name)
            return "CharField", [self.cat.anchor(mod, node)]
        if name.startswith("django.db.models.") and leaf in FIELDS:
            return leaf, []
        if leaf in {"GenericForeignKey", "GenericRelation"} and name.startswith("django.contrib.contenttypes."):
            return leaf, []
        if name in {"taggit.managers.TaggableManager", "djmoney.models.fields.MoneyField"}:
            mod, node, _ = self.cat.symbol(name)
            return leaf, [self.cat.anchor(mod, node)]
        if name in seen:
            return None, []
        result = self.cat.symbol(name)
        if result and isinstance(result[1], ast.ClassDef):
            module, node, _ = result
            if any(self.cat.qualify(module, b) == "django.db.models.Field" for b in node.bases):
                internal = next(
                    (n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "get_internal_type"), None
                )
                if internal and len(internal.body) == 1 and isinstance(internal.body[0], ast.Return):
                    value = ast.literal_eval(internal.body[0].value)
                    check(value in FIELDS, "unbound custom storage type")
                    return value, [self.cat.anchor(module, node)]
            for base in node.bases:
                kind, proof = self.root_field(self.cat.qualify(module, base), seen + (name,))
                if kind:
                    return kind, [self.cat.anchor(module, node)] + proof
        return None, []

    def relation_target(self, node, module):
        text = ast.unparse(node)
        if text in {"settings.AUTH_USER_MODEL", "get_user_model()", "allauth_app_settings.USER_MODEL"}:
            return self.settings["AUTH_USER_MODEL"]
        if text in {"settings.TENANT_MODEL", "get_tenant_model()"}:
            return self.settings["TENANT_MODEL"]
        if isinstance(node, ast.Constant):
            return node.value
        if text.startswith("oauth2_settings."):
            return self.literal(ast.Name(id=text.split(".")[-1]), "oauth2_provider.settings")
        try:
            literal = self.literal(node, module)
            if isinstance(literal, str):
                return literal
        except ValueError:
            pass
        if isinstance(node, ast.Name):
            for n in self.cat.tree(module).body:
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets):
                    if isinstance(n.value, ast.Call) and ast.unparse(n.value.func) in {
                        "get_user_model",
                        "get_tenant_model",
                    }:
                        return self.settings[
                            "AUTH_USER_MODEL" if ast.unparse(n.value.func) == "get_user_model" else "TENANT_MODEL"
                        ]
        return self.canonical(self.cat.qualify(module, node))

    def declaration(self, name, active=()):
        name = self.canonical(name)
        if hasattr(self, "declarations") and name in self.declarations:
            return self.declarations[name]
        check(name not in active, "cyclic effective field construction")
        module, node = self.classes.get(name) or self.cat.symbol(name)[:2]
        base_declarations = []
        for base in node.bases:
            parent = self.canonical(self.cat.qualify(module, base))
            if self.membership(parent) and parent not in {"django.db.models.Model", "django.db.models.base.Model"}:
                base_declarations.append((parent, self.declaration(parent, active + (name,))))
        meta, fields, hidden, generic = {}, [], [], []
        meta_nodes = [n for n in node.body if isinstance(n, ast.ClassDef) and n.name == "Meta"]
        inherited_constraints = []
        if meta_nodes and meta_nodes[-1].bases:
            for base in reversed(meta_nodes[-1].bases):
                parent = self.canonical(self.cat.qualify(module, base).removesuffix(".Meta"))
                inherited = self.declaration(parent, active + (name,))
                meta.update(deepcopy(inherited["inheritable_meta"]))
                inherited_constraints = deepcopy(inherited["inheritable_constraints"])
        elif not meta_nodes:
            for _, parent in base_declarations:
                if parent["inheritable_meta"] or parent["inheritable_constraints"]:
                    meta = deepcopy(parent["inheritable_meta"])
                    inherited_constraints = deepcopy(parent["inheritable_constraints"])
                    break
        constraint_nodes = []
        if meta_nodes:
            for n in self.statements(meta_nodes[-1].body, module):
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
                    key = n.targets[0].id
                    if key in {
                        "abstract",
                        "proxy",
                        "db_table",
                        "app_label",
                        "swappable",
                        "managed",
                        "unique_together",
                        "order_with_respect_to",
                    }:
                        meta[key] = self.literal(n.value, module)
                    elif key == "constraints":
                        constraint_nodes = list(n.value.elts)
                        inherited_constraints = []
                elif (
                    isinstance(n, ast.Expr)
                    and isinstance(n.value, ast.Call)
                    and ast.unparse(n.value.func) == "constraints.append"
                ):
                    constraint_nodes += n.value.args
        assignments = {}
        for n in self.statements(node.body, module):
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                if len(targets) == 1 and isinstance(targets[0], ast.Name):
                    assignments[targets[0].id] = n
        for field_name, n in assignments.items():
            if not isinstance(n.value, ast.Call):
                hidden.append(field_name)
                continue
            call = n.value
            constructor = self.cat.qualify(module, call.func)
            wrapper_proof = []
            if constructor in {"ralph.lib.mixins.fields.NUMP", "django_cryptography.fields.encrypt"}:
                check(len(call.args) >= 1 and isinstance(call.args[0], ast.Call), "field wrapper argument")
                sm, sn, _ = self.cat.symbol(constructor)
                wrapper_proof = [self.cat.anchor(sm, sn)]
                original_constructor = constructor
                call = call.args[0]
                constructor = self.cat.qualify(module, call.func)
            else:
                original_constructor = constructor
            kind, proof = self.root_field(constructor)
            if not kind:
                check(
                    not constructor.rsplit(".", 1)[-1].endswith(("Field", "ForeignKey", "ManyToMany", "OneToOne")),
                    "uninterpreted field constructor " + constructor,
                )
                continue
            proof = wrapper_proof + proof
            if original_constructor == "django_cryptography.fields.encrypt":
                kind = "BinaryField"
            check(all(k.arg is not None for k in call.keywords), "dynamic field options " + name + "." + field_name)
            kw = {k.arg: k.value for k in call.keywords}
            options = {k: self.literal(v, module) for k, v in kw.items() if k in STRUCTURAL and k not in {"through"}}
            if constructor == "ralph.lib.mixins.fields.TicketIdField":
                options.setdefault("null", True)
            if constructor == "InvenTree.fields.InvenTreeNotesField":
                options["null"] = True
            target = None
            if kind in {"ForeignKey", "OneToOneField", "ManyToManyField", "GenericRelation"}:
                target = self.relation_target(call.args[0] if call.args else kw["to"], module)
            through = self.relation_target(kw["through"], module) if "through" in kw else None
            anchor = self.cat.anchor(module, n)
            field = {
                "name": field_name,
                "kind": kind,
                "constructor": constructor,
                "options": options,
                "target": target,
                "through": through,
                "default_expression": ast.unparse(kw["default"]) if "default" in kw else None,
                "on_delete": ast.unparse(kw["on_delete"])
                if "on_delete" in kw
                else ast.unparse(call.args[1])
                if kind in {"ForeignKey", "OneToOneField"} and len(call.args) > 1
                else None,
                "source": [anchor],
                "custom_field_rules": proof,
                "order": [self.module_rank.get(module, 999999), n.lineno, n.col_offset, 0],
            }
            if self.canonical(constructor) == "django_extensions.db.fields.json.JSONField" and "default" not in kw:
                field["default_expression"] = "dict"
            if kind == "MoneyField":
                field["currency_field_name"] = (
                    self.literal(kw["currency_field_name"], module)
                    if "currency_field_name" in kw
                    else field_name + "_currency"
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
                field["generic_arguments"] = [ast.unparse(x) for x in call.args]
                generic.append(field)
            else:
                fields.append(field)
        for f in list(fields):
            if f["kind"] == "MoneyField":
                currency = deepcopy(f)
                currency.update(
                    name=f["currency_field_name"],
                    kind="CharField",
                    constructor="djmoney.models.fields.CurrencyField",
                    target=None,
                    options={"null": f["options"].get("null", False)},
                    default_expression=f["currency_default"],
                    order=f["order"][:-1] + [-1],
                )
                fields.append(currency)
                f["kind"] = "DecimalField"
            if f.get("status_companion"):
                extra = deepcopy(f)
                extra.update(
                    name=f["name"] + "_custom_key",
                    kind="PositiveIntegerField",
                    constructor="generic.states.fields.ExtraInvenTreeCustomStatusModelField",
                    options={"null": True},
                    default_expression="None",
                    order=[self.module_rank[module], node.end_lineno, 0, len(fields)],
                )
                extra.pop("status_companion", None)
                fields.append(extra)
        parents = []
        for parent, d in base_declarations:
            if d["meta"].get("abstract"):
                for field in d["fields"]:
                    if field["name"] not in assignments and not any(f["name"] == field["name"] for f in fields):
                        fields.append(deepcopy(field))
                generic.extend(deepcopy(d["generic"]))
            else:
                parents.append(parent)
        mptt = name == "mptt.models.MPTTModel" or any(d["mptt"] for _, d in base_declarations)
        if (
            mptt
            and not meta.get("abstract")
            and not meta.get("proxy")
            and not any(d["mptt"] and not d["meta"].get("abstract") for _, d in base_declarations)
        ):
            sm, sn, _ = self.cat.symbol("mptt.models.MPTTModelBase")
            proof = [self.cat.anchor(sm, sn)]
            for i, fn in enumerate(["lft", "rght", "tree_id", "level"]):
                if not any(f["name"] == fn for f in fields):
                    fields.append(
                        {
                            "name": fn,
                            "kind": "PositiveIntegerField",
                            "constructor": "mptt.models.MPTTModelBase.register",
                            "options": {},
                            "target": None,
                            "through": None,
                            "default_expression": None,
                            "on_delete": None,
                            "source": [self.cat.anchor(module, node)],
                            "custom_field_rules": proof,
                            "order": [self.module_rank[module], node.end_lineno, 1, i],
                        }
                    )
        result = {
            "name": name,
            "module": module,
            "class_name": node.name,
            "meta": meta,
            "fields": fields,
            "generic": generic,
            "parents": parents,
            "source": [self.cat.anchor(module, node)],
            "constraints": inherited_constraints,
            "mptt": mptt,
        }
        for _, parent in base_declarations:
            for source in parent["source"]:
                if source not in result["source"]:
                    result["source"].append(source)
        for n in constraint_nodes:
            check(isinstance(n, ast.Call), "non-call constraint expression " + name)
            kw = {k.arg: k.value for k in n.keywords}
            result["constraints"].append(
                {
                    "kind": ast.unparse(n.func).split(".")[-1],
                    "fields": self.literal(kw["fields"], module) if "fields" in kw else [],
                    "condition": ast.unparse(kw["condition"]) if "condition" in kw else None,
                    "expression": ast.unparse(n),
                    "source": self.cat.anchor(module, n),
                }
            )
        if meta_nodes:
            result["inheritable_meta"] = (
                {k: v for k, v in meta.items() if k != "abstract"} if meta.get("abstract") else {}
            )
            result["inheritable_constraints"] = deepcopy(result["constraints"]) if meta.get("abstract") else []
        else:
            result["inheritable_meta"] = deepcopy(meta)
            result["inheritable_constraints"] = deepcopy(result["constraints"])
        self.declarations[name] = result
        return result

    def collect(self):
        for app in self.apps:
            self.visit(app + ".models")
        # An imported base module can itself contain concrete declarations.
        while True:
            before = len(self.visited)
            for mod, _ in list(self.classes.values()):
                if any(mod == a + ".models" or mod.startswith(a + ".models.") for a in self.apps):
                    self.visit(mod)
            if len(self.visited) == before:
                break
        modules = {mod for mod, _ in self.classes.values()}
        ordered, seen = [], set()

        def walk(mod):
            if mod in seen:
                return
            seen.add(mod)
            aliases, stars = self.cat.aliases(mod)
            for target in list(aliases.values()) + stars:
                candidates = [m for m in modules if target == m or target.startswith(m + ".")]
                if candidates:
                    walk(max(candidates, key=len))
            ordered.append(mod)

        for app in self.apps:
            if app + ".models" in modules:
                walk(app + ".models")
        for mod in sorted(modules):
            walk(mod)
        self.module_rank = {m: i for i, m in enumerate(ordered)}
        self.declarations = {}
        for name in list(self.classes):
            if self.membership(name):
                self.declaration(name)
        return self.declarations

    def app(self, d):
        if d["meta"].get("app_label"):
            return d["meta"]["app_label"]
        matches = [a for a in self.apps if d["module"] == a or d["module"].startswith(a + ".")]
        check(matches, "model has no selected app " + d["name"])
        return max(matches, key=len).rsplit(".", 1)[-1]

    def app_name(self, d):
        matches = [a for a in self.apps if d["module"] == a or d["module"].startswith(a + ".")]
        if matches:
            return max(matches, key=len)
        label = self.app(d)
        matches = [a for a in self.apps if a.rsplit(".", 1)[-1] == label]
        check(len(matches) == 1, "explicit app label has no unique selected app " + label)
        return matches[0]

    def namespaces(self, d):
        if self.raw.subject != "bytedeck":
            return [""]
        app = self.app_name(d)
        out = []
        if app in self.settings["SHARED_APPS"]:
            out.append("SHARED")
        if app in self.settings["TENANT_APPS"]:
            out.append("TENANT:{schema}")
        check(out, "selected model app has no namespace routing " + app)
        return out

    def auto_field(self, d):
        module = self.app_name(d) + ".apps"
        if module in self.cat.files:
            for cls in self.cat.tree(module).body:
                if isinstance(cls, ast.ClassDef):
                    for n in cls.body:
                        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "default_auto_field":
                            return self.literal(n.value, module).rsplit(".", 1)[-1], [self.cat.anchor(module, n)]
        return self.settings["DEFAULT_AUTO_FIELD"].rsplit(".", 1)[-1], self.setting_sources

    def emit(self):
        self.collect()
        from .dcp_django_scope import derive_scope

        scope = derive_scope(self)
        selected = {}
        dispositions = {}
        for name, d in self.declarations.items():
            meta = d["meta"]
            if meta.get("abstract"):
                state = "ABSTRACT_MODEL"
            elif meta.get("proxy"):
                state = "PROXY_MODEL"
            elif (
                meta.get("swappable") == "AUTH_USER_MODEL"
                and (self.app(d) + "." + d["class_name"]).lower() != self.settings["AUTH_USER_MODEL"].lower()
            ):
                state = "SWAPPED_OUT_MODEL"
            else:
                state = "SELECTED_LOGICAL_MODEL"
                selected[name] = d
            dispositions[name] = state
        boundary = {
            "rule_version": VERSION,
            "subject": self.raw.subject,
            "mode": "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS",
            "configuration": "SOURCE_DEFAULTS_NO_ENVIRONMENT_OR_DEPLOYED_STATE",
            "settings": self.settings,
            "selected_apps": self.apps,
            "settings_contributors": self.setting_sources,
            "version_authority": self.binding["version_authority"],
            "initialization_scope_sha256": sha(compact(scope)),
            "namespace_policy": "SHARED_AND_SYMBOLIC_TENANT_WITH_SHARED_SEARCH_PATH_FALLBACK"
            if self.raw.subject == "bytedeck"
            else "DEFAULT_LOGICAL_NAMESPACE",
            "migrations": "OUTSIDE_BOUNDARY",
            "method_execution": False,
        }
        bd = sha(compact(boundary))

        def tid(ns, name):
            return "table:" + sha(
                compact(["PY046_DCP_TABLE_V2", self.raw.subject, self.raw.git["commit"], bd, ns, name])
            )

        def cid(tid, name):
            return "column:" + sha(compact(["PY046_DCP_COLUMN_V1", tid, name]))

        def resolve(target, d):
            if target == "self":
                return d["name"]
            target = self.canonical(target)
            if target in selected:
                return target
            if target in self.declarations and self.declarations[target]["meta"].get("proxy"):
                parents = self.declarations[target]["parents"]
                check(len(parents) == 1, "proxy concrete endpoint")
                return resolve(parents[0], d)
            matches = [
                name
                for name, q in selected.items()
                if (self.app(q) + "." + q["class_name"]).lower() == target.lower()
                or ("." not in target and q["class_name"].lower() == target.lower() and self.app(q) == self.app(d))
            ]
            check(len(matches) == 1, "unresolved/ambiguous relation target " + str(target) + " from " + d["name"])
            return matches[0]

        tables, lookup, pending, many, generic = [], {}, [], [], []
        for name, d in selected.items():
            for namespace in self.namespaces(d):
                physical = d["meta"].get("db_table", self.app(d) + "_" + d["class_name"].lower())
                table = {
                    "id": tid(namespace, physical),
                    "namespace": namespace,
                    "name": physical,
                    "model_name": name,
                    "model_entity_id": None,
                    "columns": [],
                    "primary_key": [],
                    "unique_keys": [],
                    "owner_file_ids": [],
                    "contributors": d["source"],
                    "rules": ["DJANGO_MODEL_BASE", "DJANGO_OPTIONS"],
                    "implicit": False,
                    "declared_constraints": d["constraints"],
                    "managed": d["meta"].get("managed", True),
                }
                source = d["source"][0]
                if source["file_id"]:
                    entities = [
                        e
                        for e in self.raw.entities.values()
                        if e["kind"] == "TYPE" and e["file_id"] == source["file_id"] and e["span"] == source["span"]
                    ]
                    check(len(entities) == 1, "native class identity " + name)
                    table["model_entity_id"] = entities[0]["id"]
                    table["owner_file_ids"] = [source["file_id"]]
                fields = sorted(d["fields"], key=lambda f: f["order"])
                for parent in d["parents"]:
                    parent = resolve(parent, d)
                    field_name = self.declarations[parent]["class_name"].lower() + "_ptr"
                    if not any(f["options"].get("parent_link") and resolve(f["target"], d) == parent for f in fields):
                        fields.insert(
                            0,
                            {
                                "name": field_name,
                                "kind": "OneToOneField",
                                "constructor": "Django.ModelBase parent link",
                                "options": {
                                    "parent_link": True,
                                    "primary_key": not any(f["options"].get("primary_key") for f in fields),
                                },
                                "target": parent,
                                "through": None,
                                "default_expression": None,
                                "on_delete": "models.CASCADE",
                                "source": d["source"]
                                + [s for s in self.declarations[parent]["source"] if s not in d["source"]],
                                "custom_field_rules": [],
                            },
                        )
                for f in fields:
                    if f["kind"] == "ManyToManyField":
                        many.append((table, d, f, resolve(f["target"], d)))
                        continue
                    opt = f["options"]
                    column_name = opt.get("db_column", f["name"] + ("_id" if f["target"] else ""))
                    column = {
                        "id": cid(table["id"], column_name),
                        "name": column_name,
                        "field_name": f["name"],
                        "constructor": f["kind"],
                        "nullable": opt.get("null", False),
                        "primary_key": opt.get("primary_key", False),
                        "unique": opt.get("unique", f["kind"] == "OneToOneField"),
                        "default_expression": f["default_expression"],
                        "contributors": f["source"],
                        "rules": ["DJANGO_FIELD", "DJANGO_RELATED_FIELD"] if f["target"] else ["DJANGO_FIELD"],
                        "custom_field_rules": f["custom_field_rules"],
                    }
                    table["columns"].append(column)
                    if f["target"]:
                        pending.append((table, column, d, f, resolve(f["target"], d)))
                if not any(c["primary_key"] for c in table["columns"]):
                    auto, proof = self.auto_field(d)
                    table["columns"].insert(
                        0,
                        {
                            "id": cid(table["id"], "id"),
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
                table["primary_key"] = [c["id"] for c in table["columns"] if c["primary_key"]]
                check(len(table["primary_key"]) == 1, "unclosed primary key " + name)
                check(len({c["name"] for c in table["columns"]}) == len(table["columns"]), "column collision " + name)
                table["unique_keys"] = [[c["id"]] for c in table["columns"] if c["unique"]]
                unique = d["meta"].get("unique_together", [])
                if unique and isinstance(unique[0], str):
                    unique = [unique]
                unique = list(unique) + [
                    c["fields"]
                    for c in d["constraints"]
                    if c["kind"] == "UniqueConstraint" and c["condition"] is None and c["fields"]
                ]
                for key in unique:
                    columns = []
                    for fn in key:
                        matches = [c["id"] for c in table["columns"] if c["field_name"] == fn]
                        check(len(matches) == 1, "unique key endpoint " + name + "." + fn)
                        columns += matches
                    table["unique_keys"].append(columns)
                tables.append(table)
                lookup[(name, namespace)] = table
                for f in d["generic"]:
                    generic.append(
                        {
                            "source_table": table["id"],
                            "field": f["name"],
                            "kind": f["kind"],
                            "arguments": f["generic_arguments"],
                            "target_expression": f["target"],
                            "target_universe": "NOT_A_CONCRETE_FOREIGN_KEY",
                            "contributors": f["source"],
                            "custom_field_rules": f["custom_field_rules"],
                        }
                    )

        def target_table(name, ns):
            if (name, ns) in lookup:
                return lookup[(name, ns)]
            check(
                self.raw.subject == "bytedeck" and ns == "TENANT:{schema}" and (name, "SHARED") in lookup,
                "namespace endpoint missing " + name + " " + ns,
            )
            return lookup[(name, "SHARED")]

        through_evidence = []
        for left, d, f, target in many:
            right = target_table(target, left["namespace"])
            if f["through"]:
                through = target_table(resolve(f["through"], d), left["namespace"])
                through_evidence.append(
                    {
                        "source_table": left["id"],
                        "field": f["name"],
                        "target_table": right["id"],
                        "through_table": through["id"],
                        "through_fields": f["options"].get("through_fields"),
                        "contributors": f["source"],
                    }
                )
                continue
            physical = f["options"].get("db_table", left["name"] + "_" + f["name"])
            check(len(physical) <= 63, "bound backend identifier truncation required")
            name = d["name"] + "_" + f["name"]
            names = [d["class_name"].lower(), self.declarations[target]["class_name"].lower()]
            if names[0] == names[1]:
                names = ["from_" + names[0], "to_" + names[1]]
            table = {
                "id": tid(left["namespace"], physical),
                "namespace": left["namespace"],
                "name": physical,
                "model_name": name,
                "model_entity_id": None,
                "columns": [],
                "primary_key": [],
                "unique_keys": [],
                "owner_file_ids": [],
                "contributors": f["source"],
                "rules": ["DJANGO_IMPLICIT_THROUGH"],
                "implicit": True,
                "declared_constraints": [],
                "managed": left["managed"] or right["managed"],
            }
            auto, _ = self.auto_field(d)
            for i, (fn, kind) in enumerate([("id", auto)] + [(n, "ForeignKey") for n in names]):
                cn = fn + ("_id" if i else "")
                column = {
                    "id": cid(table["id"], cn),
                    "name": cn,
                    "field_name": fn,
                    "constructor": kind,
                    "nullable": False,
                    "primary_key": i == 0,
                    "unique": False,
                    "default_expression": None,
                    "contributors": f["source"],
                    "rules": ["DJANGO_IMPLICIT_THROUGH"],
                    "custom_field_rules": [],
                }
                table["columns"].append(column)
                if i:
                    target_name = d["name"] if i == 1 else target
                    pending.append(
                        (
                            table,
                            column,
                            d,
                            {
                                **f,
                                "options": {"db_constraint": f["options"].get("db_constraint", True)},
                                "on_delete": "models.CASCADE",
                            },
                            target_name,
                        )
                    )
            table["primary_key"] = [table["columns"][0]["id"]]
            table["unique_keys"] = [[c["id"] for c in table["columns"][1:]]]
            tables.append(table)
        relations = []
        for table, column, d, f, target in pending:
            right = target_table(target, table["namespace"])
            field = f["options"].get("to_field")
            endpoint = (
                right["primary_key"]
                if field is None
                else [c["id"] for c in right["columns"] if c["field_name"] == field]
            )
            check(
                endpoint and (endpoint == right["primary_key"] or endpoint in right["unique_keys"]),
                "reference target not a unique ordered key " + target,
            )
            relations.append(
                {
                    "id": "fk:" + sha(compact([table["id"], column["id"], right["id"], endpoint])),
                    "source_table": table["id"],
                    "source_columns": [column["id"]],
                    "target_table": right["id"],
                    "target_columns": endpoint,
                    "target_key_kind": "PRIMARY_KEY" if endpoint == right["primary_key"] else "UNIQUE_KEY",
                    "on_delete": f["on_delete"],
                    "on_update": None,
                    "db_constraint": f["options"].get("db_constraint", True),
                    "relationship_kind": "CURRENT_LOGICAL_ORM_REFERENCE",
                    "contributors": f["source"],
                    "rules": ["DJANGO_RELATED_FIELD"],
                }
            )
        check(len({t["id"] for t in tables}) == len(tables), "duplicate table identity")
        check(len({r["id"] for r in relations}) == len(relations), "duplicate relation identity")
        for record in through_evidence:
            ends = []
            for index, target in enumerate([record["source_table"], record["target_table"]]):
                candidates = [
                    r for r in relations if r["source_table"] == record["through_table"] and r["target_table"] == target
                ]
                if record["through_fields"]:
                    name = record["through_fields"][index]
                    table = next(t for t in tables if t["id"] == record["through_table"])
                    ids = [c["id"] for c in table["columns"] if c["field_name"] == name]
                    candidates = [r for r in candidates if r["source_columns"] == ids]
                elif record["source_table"] == record["target_table"]:
                    table = next(t for t in tables if t["id"] == record["through_table"])
                    candidates.sort(
                        key=lambda r: next(
                            i for i, c in enumerate(table["columns"]) if c["id"] == r["source_columns"][0]
                        )
                    )
                    candidates = candidates[index : index + 1]
                check(len(candidates) == 1, "unclosed explicit through endpoint " + record["field"])
                ends.append(candidates[0]["id"])
            record["endpoint_relationship_ids"] = ends
        tables.sort(key=lambda t: (t["namespace"].encode(), t["name"].encode(), t["id"].encode()))
        relations.sort(key=lambda r: r["id"])
        candidates = []
        decl_by_span = {
            (d["source"][0]["file_id"], tuple(d["source"][0]["span"])): name for name, d in self.declarations.items()
        }
        for e in self.raw.bundle["entities"]:
            if e["kind"] != "TYPE":
                continue
            f = self.raw.files[e["file_id"]]
            name = decl_by_span.get((e["file_id"], tuple(e["span"])))
            candidates.append(
                {
                    "id": e["id"],
                    "file_id": e["file_id"],
                    "name": e["name"],
                    "path": f["path"],
                    "span": e["span"],
                    "role": f["role"],
                    "source_sha256": f["sha256"],
                    "disposition": dispositions[name]
                    if name
                    else "OUTSIDE_PROVEN_SCHEMA_CONSTRUCTION; NATIVE_RECOGNITION_UNCHANGED",
                }
            )
        ancestry = []
        for name, (module, node) in sorted(self.classes.items()):
            a = self.cat.anchor(module, node)
            a.pop("text")
            ancestry.append(
                {
                    "name": name,
                    "is_model_by_source_ancestry": self.models.get(name, False),
                    "source": a,
                    "bases": [self.canonical(self.cat.qualify(module, b)) for b in node.bases],
                }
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
        return {
            "boundary": boundary,
            "boundary_digest": bd,
            "tables": tables,
            "relationships": relations,
            "generic_relationships": generic,
            "explicit_through": through_evidence,
            "initialization_scope": scope,
            "ancestry_candidate_inventory": ancestry,
            "generated_candidate_inventory": generated,
            "candidate_inventory": candidates,
            "declaration_inventory": [
                {"name": name, "disposition": dispositions[name], "source": d["source"]}
                for name, d in sorted(self.declarations.items())
            ],
            "unresolved_mandatory": [],
            "native_recognition": "UNCHANGED; UNKNOWN remains native UNKNOWN",
            "deployment_schema": None,
            "method_execution": False,
        }
