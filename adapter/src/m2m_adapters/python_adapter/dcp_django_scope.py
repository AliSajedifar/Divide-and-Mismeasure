"""Producer's finite source-only Django registry boundary.

The reviewed module hashes pin app initialization, admin registration, task/signal
registration and the schema-sensitive factories. They do not claim execution of
any app, database operation, plugin, task, or deployed environment.
"""

import ast

from .dcp_django_scope_rules import CONDITIONS, EFFECTS, SOURCE_HASHES
from .raw import check


def derive_scope(producer):
    cat = producer.cat
    subject = producer.raw.subject
    reviewed = []
    for module, digest in sorted(SOURCE_HASHES[subject].items()):
        check(
            module in cat.files and cat.files[module]["sha256"] == digest, "unreviewed initialization source " + module
        )
        s = cat.files[module]
        reviewed.append(
            {
                "module": module,
                **{k: s[k] for k in ("path", "file_id", "sha256", "role")},
                **{k: s[k] for k in ("distribution", "version", "artifact_sha256") if k in s},
            }
        )
    configs = {}
    steps = []
    absence = []
    for index, app in enumerate(producer.apps):
        check(app in cat.files, "unbound selected app " + app)
        steps.append({"phase": "IMPORT_APP", "app": app, "module": app, "sha256": cat.files[app]["sha256"]})
        module = app + ".apps"
        choice = None
        if module in cat.files:
            classes = [n for n in cat.tree(module).body if isinstance(n, ast.ClassDef)]
            choices = []
            for cls in classes:
                default = next(
                    (
                        ast.literal_eval(n.value)
                        for n in cls.body
                        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "default"
                    ),
                    None,
                )
                if default is not False:
                    choices.append((cls, default))
            spec = next((x for x in producer.settings["INSTALLED_APPS"] if x.split(".apps.")[0] == app), app)
            if ".apps." in spec:
                choice = next(c for c, _ in choices if c.name == spec.rsplit(".", 1)[-1])
            elif len(choices) == 1:
                choice = choices[0][0]
            else:
                defaults = [c for c, flag in choices if flag is True]
                check(len(defaults) <= 1, "ambiguous configured AppConfig")
                choice = defaults[0] if defaults else None
        configs[app] = (module, choice)
        steps.append(
            {
                "phase": "SELECT_APPCONFIG",
                "app": app,
                "class": module + "." + choice.name if choice else "django.apps.config.AppConfig",
                "source": cat.anchor(module, choice) if choice else None,
            }
        )
    for app in producer.apps:
        module = app + ".models"
        exists = module in cat.files
        steps.append(
            {
                "phase": "IMPORT_MODELS",
                "app": app,
                "module": module,
                "present": exists,
                "sha256": cat.files[module]["sha256"] if exists else None,
            }
        )
        if not exists:
            absence.append(
                {
                    "app": app,
                    "module": module,
                    "state": "ABSENT_IN_COMPLETE_BOUND_SOURCE; INITIALIZATION_REVIEWED_SEPARATELY",
                }
            )
    for app in producer.apps:
        module, cls = configs[app]
        steps.append(
            {
                "phase": "READY_DECLARATION",
                "app": app,
                "class": module + "." + cls.name if cls else "django.apps.config.AppConfig",
                "state": "STATIC_SCHEMA_EFFECT_REVIEW; NO_CALL_EXECUTED",
            }
        )
        if app == "django.contrib.admin":
            for target in producer.apps:
                admin = target + ".admin"
                steps.append(
                    {
                        "phase": "ADMIN_AUTODISCOVERY",
                        "app": target,
                        "module": admin,
                        "present": admin in cat.files,
                        "sha256": cat.files[admin]["sha256"] if admin in cat.files else None,
                    }
                )
    conditions = []
    for module, key, selection in CONDITIONS[subject]:
        matches = [
            n
            for n in ast.walk(cat.tree(module))
            if isinstance(n, (ast.Assign, ast.AnnAssign))
            and any(
                isinstance(t, ast.Name) and t.id == key
                for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
            )
        ]
        check(matches, "missing selected configuration source " + key)
        conditions.append(
            {"module": module, "name": key, "selection": selection, "sources": [cat.anchor(module, n) for n in matches]}
        )
    return {
        "kind": "FINITE_SOURCE_DECLARATION_REGISTRY_BOUNDARY",
        "reviewed_sources": reviewed,
        "phase_trace": steps,
        "configuration_conditions": conditions,
        "missing_models_modules": absence,
        "schema_effect_rules": EFFECTS[subject],
        "declaration_module_order": [m for m, _ in sorted(producer.module_rank.items(), key=lambda item: item[1])],
        "runtime_environment": "NOT_OBSERVED",
        "runtime_plugins": "NOT_CLAIMED",
        "source_default_profile": True,
        "framework_or_target_execution": False,
        "migration_execution": False,
    }
