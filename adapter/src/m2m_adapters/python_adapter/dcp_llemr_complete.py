"""Writer closure for the exact LLEMR source-default Django configuration."""

import ast

from .dcp_django_source import framework_bytes
from .dcp_llemr import declaration_interpretation, schema_from_declarations
from .dcp_llemr_scope_rules import SCOPE_SOURCES
from .raw import check


def scope_from_sources(raw, binding):
    external = framework_bytes(binding)
    files = {
        f["path"]: {"sha256": f["sha256"], "data": raw.source[f["id"]], "file_id": f["id"], "distribution": "native"}
        for f in raw.files.values()
    }
    for (_, path), f in external.items():
        files.setdefault(path, f)
    proofs = []
    for path, rule in sorted(SCOPE_SOURCES.items()):
        source = files[path]
        check(
            source["sha256"] == rule["sha256"] and source["distribution"] == rule["distribution"],
            "reviewed initialization source changed: " + path,
        )
        proofs.append({"path": path, **rule, "file_id": source["file_id"]})
    check(
        "osler/users/signals.py" not in files and "osler/users/signals/__init__.py" not in files,
        "optional user signal module needs a construction rule",
    )
    tree = ast.parse(files["config/settings/base.py"]["data"])
    values = {
        n.targets[0].id: ast.literal_eval(n.value)
        for n in tree.body
        if isinstance(n, ast.Assign)
        and len(n.targets) == 1
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id in {"DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS"}
    }
    apps = [
        a.split(".apps.")[0] for family in ("DJANGO_APPS", "THIRD_PARTY_APPS", "LOCAL_APPS") for a in values[family]
    ] + ["anymail"]
    schedule = []
    for app in apps:
        schedule.extend([(app, "IMPORT_APP", "/__init__.py"), (app, "SELECT_APPCONFIG", "/apps.py")])
    schedule.extend((app, "IMPORT_MODELS", "/models.py") for app in apps)
    for app in apps:
        schedule.append((app, "READY_APPCONFIG", "/apps.py"))
        if app == "django.contrib.admin":
            schedule.extend((target, "ADMIN_AUTODISCOVERY", "/admin.py") for target in apps)
    trace = []
    for app, phase, suffix in schedule:
        path = app.replace(".", "/") + suffix
        source = files.get(path)
        trace.append(
            {
                "phase": phase,
                "app": app,
                "path": path,
                "source_sha256": source["sha256"] if source else None,
                "state": "BOUND_SOURCE" if source else "ABSENT_FROM_BOUND_SOURCE_SET",
            }
        )
    return {
        "profile": "SOURCE_DEFAULT_PRODUCTION_NO_ENVIRONMENT_OVERRIDE",
        "apps": apps,
        "source_rules": proofs,
        "phase_trace": trace,
        "optional_signal": {"module": "osler.users.signals", "state": "ABSENT_CAUGHT_IMPORTERROR"},
        "schema_generation": "DECLARED_MODELS_AND_HISTORICALRECORDS_AND_IMPLICIT_M2M",
        "excluded_execution": ["migrations", "requests", "data signals", "management commands", "unselected settings"],
        "deployed_registry_observed": False,
    }


def candidate_rows(raw, facts, schema):
    declarations = {
        (d["contributors"][0]["file_id"], tuple(d["contributors"][0]["span"])): d
        for d in facts["declarations"]
        if d["contributors"][0]["file_id"]
    }
    rows = []
    for e in raw.bundle["entities"]:
        if e["kind"] != "TYPE":
            continue
        f = raw.files[e["file_id"]]
        d = declarations.get((e["file_id"], tuple(e["span"])))
        disposition = d["disposition"] if d else "OUTSIDE_SELECTED_SCHEMA_CONSTRUCTION; NOT_A_NONRELATIONSHIP_CLAIM"
        if disposition.startswith("NOT_IN_PROVEN"):
            disposition = "SOURCE_PROVEN_NON_MODEL_MANAGER_OR_PLAIN_CLASS"
        rows.append(
            {
                "id": e["id"],
                "name": e["name"],
                "file_id": e["file_id"],
                "path": f["path"],
                "role": f["role"],
                "span": e["span"],
                "source_sha256": f["sha256"],
                "disposition": disposition,
            }
        )
    external = [
        {
            "name": d["qualified_name"],
            "disposition": "SOURCE_PROVEN_NON_MODEL_MANAGER_OR_PLAIN_CLASS"
            if d["disposition"].startswith("NOT_IN_PROVEN")
            else d["disposition"],
            "contributors": d["contributors"],
        }
        for d in facts["declarations"]
        if d["contributors"][0]["file_id"] is None
    ]
    generated = [
        {
            "model_name": t["model_name"],
            "table_id": t["id"],
            "contributors": t["contributors"],
            "disposition": "GENERATED_LOGICAL_MODEL",
        }
        for t in schema["tables"]
        if t["implicit"]
    ]
    return rows, external, generated


def derive(raw, binding):
    facts = declaration_interpretation(raw, binding)
    schema = schema_from_declarations(raw, facts)
    candidates, external, generated = candidate_rows(raw, facts, schema)
    for key in (
        "declaration_evidence",
        "state",
        "actual_emitted_input",
        "known_final_table_count",
        "known_final_relationship_count",
    ):
        schema.pop(key)
    schema.update(
        candidate_inventory=candidates,
        external_candidates=external,
        generated_candidates=generated,
        initialization=scope_from_sources(raw, binding),
        rules=facts["rules"],
        unresolved_mandatory=[],
        native_recognition="UNCHANGED; UNKNOWN remains native UNKNOWN",
        deployment_schema=None,
        method_execution=False,
        known_empty_semantics="Empty sets only within the closed source-default logical schema",
    )
    return schema
