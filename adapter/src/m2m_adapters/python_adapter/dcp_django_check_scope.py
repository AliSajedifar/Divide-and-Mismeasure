"""Independent reconstruction of the selected initialization trace."""

import ast

from .dcp_django_scope_rules import CONDITIONS, EFFECTS, SOURCE_HASHES
from .raw import check


def verify_scope(checker, actual):
    cat = checker.catalog
    subject = checker.raw.subject
    inventory = []
    for name in sorted(SOURCE_HASHES[subject]):
        source = cat.files.get(name)
        check(
            source and source["sha256"] == SOURCE_HASHES[subject][name],
            "independent initialization source hash " + name,
        )
        row = {"module": name}
        for k in ("path", "file_id", "sha256", "role", "distribution", "version", "artifact_sha256"):
            if k in source:
                row[k] = source[k]
        inventory.append(row)
    trace = []
    selected = {}
    missing = []
    for index, app in enumerate(checker.apps):
        check(app in cat.files, "independent selected app source")
        trace.append({"phase": "IMPORT_APP", "app": app, "module": app, "sha256": cat.files[app]["sha256"]})
        config_module = app + ".apps"
        candidates = []
        if config_module in cat.files:
            for node in cat.tree(config_module).body:
                if not isinstance(node, ast.ClassDef):
                    continue
                defaults = [
                    n.value for n in node.body if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "default"
                ]
                flag = ast.literal_eval(defaults[-1]) if defaults else None
                if flag is not False:
                    candidates.append((node, flag))
        spec = next((x for x in checker.config["INSTALLED_APPS"] if x.partition(".apps.")[0] == app), app)
        if ".apps." in spec:
            found = [n for n, _ in candidates if n.name == spec.rsplit(".", 1)[1]]
            check(len(found) == 1, "independent explicit app config")
            cls = found[0]
        elif len(candidates) == 1:
            cls = candidates[0][0]
        else:
            found = [n for n, flag in candidates if flag is True]
            check(len(found) <= 1, "independent ambiguous app config")
            cls = found[0] if found else None
        selected[app] = config_module + "." + cls.name if cls else "django.apps.config.AppConfig"
        trace.append(
            {
                "phase": "SELECT_APPCONFIG",
                "app": app,
                "class": selected[app],
                "source": cat.anchor(config_module, cls) if cls else None,
            }
        )
    for app in checker.apps:
        module = app + ".models"
        source = cat.files.get(module)
        trace.append(
            {
                "phase": "IMPORT_MODELS",
                "app": app,
                "module": module,
                "present": source is not None,
                "sha256": source["sha256"] if source else None,
            }
        )
        if source is None:
            missing.append(
                {
                    "app": app,
                    "module": module,
                    "state": "ABSENT_IN_COMPLETE_BOUND_SOURCE; INITIALIZATION_REVIEWED_SEPARATELY",
                }
            )
    for app in checker.apps:
        trace.append(
            {
                "phase": "READY_DECLARATION",
                "app": app,
                "class": selected[app],
                "state": "STATIC_SCHEMA_EFFECT_REVIEW; NO_CALL_EXECUTED",
            }
        )
        if app == "django.contrib.admin":
            for other in checker.apps:
                module = other + ".admin"
                source = cat.files.get(module)
                trace.append(
                    {
                        "phase": "ADMIN_AUTODISCOVERY",
                        "app": other,
                        "module": module,
                        "present": source is not None,
                        "sha256": source["sha256"] if source else None,
                    }
                )
    conditions = []
    for module, name, selection in CONDITIONS[subject]:
        sources = []
        for n in ast.walk(cat.tree(module)):
            if isinstance(n, ast.Assign):
                targets = n.targets
            elif isinstance(n, ast.AnnAssign):
                targets = [n.target]
            else:
                continue
            if any(isinstance(t, ast.Name) and t.id == name for t in targets):
                sources.append(cat.anchor(module, n))
        check(sources, "independent configuration selection source")
        conditions.append({"module": module, "name": name, "selection": selection, "sources": sources})
    expected = {
        "kind": "FINITE_SOURCE_DECLARATION_REGISTRY_BOUNDARY",
        "reviewed_sources": inventory,
        "phase_trace": trace,
        "configuration_conditions": conditions,
        "missing_models_modules": missing,
        "schema_effect_rules": EFFECTS[subject],
        "declaration_module_order": [m for m in sorted(checker.ranks, key=checker.ranks.get)],
        "runtime_environment": "NOT_OBSERVED",
        "runtime_plugins": "NOT_CLAIMED",
        "source_default_profile": True,
        "framework_or_target_execution": False,
        "migration_execution": False,
    }
    check(actual == expected, "independent initialization/app/configuration/rule/candidate boundary")
