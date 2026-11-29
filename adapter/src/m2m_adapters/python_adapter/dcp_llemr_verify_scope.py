"""Independent app boundary, declaration census and native-owner checker.

This module imports no writer or writer collector. The reviewed source rules are
versioned interpretation rules; every use also authenticates the actual bytes.
"""

import ast

from .dcp_django_source import RULE_VERSION
from .dcp_llemr_scope_rules import SCOPE_SOURCES
from .raw import check


def verify_scope(raw, binding, schema, files, external, module, provenance, declaration, is_model):
    values, config_sources = {}, []
    for node in module("config.settings.base")[0].body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key in {"DEFAULT_AUTO_FIELD", "AUTH_USER_MODEL", "DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS"}:
                values[key] = ast.literal_eval(node.value)
                config_sources.append(provenance("config.settings.base", node))
    apps = []
    for family in ("DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS"):
        apps.extend(value.partition(".apps.")[0] for value in values[family])
    apps.append("anymail")
    paths = {record[2]: record for record in files.values()}
    rules = []
    for path in sorted(SCOPE_SOURCES):
        rule = SCOPE_SOURCES[path]
        data, file_id, _, digest = paths[path]
        distribution = "native" if file_id else next(s["distribution"] for (_, p), s in external.items() if p == path)
        check(
            digest == rule["sha256"] and distribution == rule["distribution"],
            "independent initialization rule source: " + path,
        )
        rules.append({"path": path, **rule, "file_id": file_id})
    check(
        not any(p in paths for p in ("osler/users/signals.py", "osler/users/signals/__init__.py")),
        "independent optional signal boundary",
    )
    trace = []

    def step(app, phase, suffix):
        path = app.replace(".", "/") + "/" + suffix + ".py"
        trace.append(
            {
                "phase": phase,
                "app": app,
                "path": path,
                "source_sha256": paths[path][3] if path in paths else None,
                "state": "BOUND_SOURCE" if path in paths else "ABSENT_FROM_BOUND_SOURCE_SET",
            }
        )

    for app in apps:
        step(app, "IMPORT_APP", "__init__")
        step(app, "SELECT_APPCONFIG", "apps")
    for app in apps:
        step(app, "IMPORT_MODELS", "models")
    for app in apps:
        step(app, "READY_APPCONFIG", "apps")
        if app == "django.contrib.admin":
            for discovered in apps:
                step(discovered, "ADMIN_AUTODISCOVERY", "admin")
    check(
        schema["initialization"]
        == {
            "profile": "SOURCE_DEFAULT_PRODUCTION_NO_ENVIRONMENT_OVERRIDE",
            "apps": apps,
            "source_rules": rules,
            "phase_trace": trace,
            "optional_signal": {"module": "osler.users.signals", "state": "ABSENT_CAUGHT_IMPORTERROR"},
            "schema_generation": "DECLARED_MODELS_AND_HISTORICALRECORDS_AND_IMPLICIT_M2M",
            "excluded_execution": [
                "migrations",
                "requests",
                "data signals",
                "management commands",
                "unselected settings",
            ],
            "deployed_registry_observed": False,
        },
        "independent complete initialization trace",
    )
    # The two base modules are pulled by the declared ancestry, not by the
    # filename convention. SortableMixin's source is a third-party abstract base.
    imported_external = [
        "django.contrib.auth.models",
        "django.contrib.auth.base_user",
        "django.contrib.contenttypes.models",
        "django.contrib.sessions.models",
        "django.contrib.sessions.base_session",
        "django.contrib.sites.models",
        "django.contrib.admin.models",
        "allauth.account.models",
        "allauth.socialaccount.models",
        "adminsortable.models",
        "rest_framework.authtoken.models",
    ]
    local = [a.partition(".apps.")[0] + ".models" for a in values["LOCAL_APPS"]]
    inventory = []
    for name in local:
        exists = name in files
        inventory.append(
            {
                "module": name,
                "state": "SOURCE_MODEL_MODULE" if exists else "NO_NATIVE_MODEL_MODULE_IN_SELECTED_SNAPSHOT",
                "source_sha256": files[name][3] if exists else None,
            }
        )
    for name in imported_external:
        inventory.append(
            {"module": name, "state": "BOUND_EXTERNAL_MODEL_OR_BASE_MODULE", "source_sha256": files[name][3]}
        )
    check(
        schema["boundary"]
        == {
            "mode": "CURRENT_SOURCE_DECLARED_LOGICAL_ORM_MODELS",
            "profile": "source WSGI production default; no environment overrides or deployed state claimed",
            "settings": values,
            "settings_contributors": config_sources,
            "module_inventory": inventory,
            "rule_version": RULE_VERSION,
            "namespace": "",
            "namespace_basis": "explicit default logical namespace, not a physical PostgreSQL search_path",
            "column_order": "bound Field creation order; inherited copies retain counters, implicit AutoField first; history transforms preserve/copy counters as declared",
        },
        "independent complete schema boundary",
    )

    def qualify(node, mod, aliases):
        head, dot, tail = ast.unparse(node).partition(".")
        return aliases.get(head, mod + "." + head) + dot + tail

    def non_model(key, visited=()):
        if key in {"django.db.models.Manager", "django.db.models.manager.EmptyManager"} or key.rsplit(".", 1)[-1] in {
            "object",
            "Exception",
        }:
            return True
        check(key not in visited, "independent non-model ancestry cycle")
        mod, _, name = key.rpartition(".")
        check(mod in files, "unresolved potentially model ancestry: " + key)
        tree, aliases = module(mod)
        matches = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name]
        check(len(matches) == 1 and not matches[0].keywords, "unresolved class/metaclass: " + key)
        return all(non_model(qualify(base, mod, aliases), visited + (key,)) for base in matches[0].bases)

    joined, external_candidates = {}, []
    for mod in local + imported_external:
        if mod not in files:
            continue
        tree, aliases = module(mod)
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            name = mod + "." + node.name
            source = provenance(mod, node)
            if is_model(name):
                meta = declaration(name)["meta"]
                disposition = (
                    "ABSTRACT_MODEL"
                    if meta.get("abstract")
                    else "PROXY_MODEL"
                    if meta.get("proxy")
                    else "SWAPPED_OUT_MODEL"
                    if meta.get("swappable") == "AUTH_USER_MODEL"
                    else "CURRENT_LOGICAL_MODEL_DECLARATION"
                )
            else:
                check(non_model(name), "independent non-model ancestry proof")
                disposition = "SOURCE_PROVEN_NON_MODEL_MANAGER_OR_PLAIN_CLASS"
            if source["file_id"]:
                joined[(source["file_id"], tuple(source["span"]))] = disposition
            else:
                external_candidates.append({"name": name, "disposition": disposition, "contributors": [source]})
    expected = []
    for entity in raw.bundle["entities"]:
        if entity["kind"] != "TYPE":
            continue
        f = raw.files[entity["file_id"]]
        expected.append(
            {
                "id": entity["id"],
                "name": entity["name"],
                "file_id": f["id"],
                "path": f["path"],
                "role": f["role"],
                "span": entity["span"],
                "source_sha256": f["sha256"],
                "disposition": joined.get(
                    (f["id"], tuple(entity["span"])),
                    "OUTSIDE_SELECTED_SCHEMA_CONSTRUCTION; NOT_A_NONRELATIONSHIP_CLAIM",
                ),
            }
        )
    check(schema["candidate_inventory"] == expected, "independent complete native candidate census")
    check(schema["external_candidates"] == external_candidates, "independent external declaration census")
    check(
        schema["generated_candidates"]
        == [
            {
                "model_name": t["model_name"],
                "table_id": t["id"],
                "contributors": t["contributors"],
                "disposition": "GENERATED_LOGICAL_MODEL",
            }
            for t in schema["tables"]
            if t["implicit"]
        ],
        "independent generated model census",
    )
