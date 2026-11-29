"""Unprojected source access and versioned rules for a finite Django treatment.

This module never imports Django or an application. Writer and verifier receive
the same authenticated bytes, not a shared model/table expectation.
"""

import re
import tarfile
import tomllib
from pathlib import Path

from .raw import check, identity, sha

LLEMR_ARTIFACTS = {
    ("Django", "3.2.10"): "074e8818b4b40acdc2369e67dcd6555d558329785408dcd25340ee98f1f1d5c4",
    ("django-simple-history", "3.0.0"): "66fe76c560054be393c52b1799661e104fbe372918d37d151e5d41c676158118",
    ("django-model-utils", "4.0.0"): "adf09e5be15122a7f4e372cb5a6dd512bbf8d78a23a90770ad0983ee9d909061",
    ("django-allauth", "0.47.0"): "2bcf09d4c6e672620981d283f555d643982ac066b71f8947dbd81882a1d7c5e8",
    ("django-admin-sortable", "2.2.4"): "0dc797675f14c3c38ed51e732c6f9d1bfee4b4167207a26e9ec7697af696bbe2",
    ("djangorestframework", "3.13.1"): "0c33407ce23acc68eca2a6e46424b008c9c02eceb8cf18581921d0092bc1f2ee",
    ("django-crispy-forms", "1.13.0"): "4dc9e5263c91c5f51766806a050ca2ec5c349d34c5cd91fcca3a1a0363b5e29e",
    ("django-bootstrap3", "21.2"): "9a7e95a053455c15cdcbc5dc7f9261f9aecf01d0558435b59e7b364765f2c3e2",
    ("django-anymail", "8.1"): "0c3e56a339a37e654b7511572564fe0949f4fbb12c072761c9e35cfc49cb4dc1",
}

RULE_VERSION = "PY046_DJANGO_3210_LLEMR_SOURCE_LOGICAL_V1"
RULE_LOCATORS = {
    "MODEL_INHERITANCE": ("Django", "django/db/models/base.py", 67, 322),
    "TABLE_DEFAULT_PK": ("Django", "django/db/models/options.py", 148, 289),
    "FIELD_COLUMN_DEFAULTS": ("Django", "django/db/models/fields/__init__.py", 131, 196),
    "COLUMN_NAME": ("Django", "django/db/models/fields/__init__.py", 806, 817),
    "FK_AND_ONE_TO_ONE": ("Django", "django/db/models/fields/related.py", 830, 1076),
    "IMPLICIT_THROUGH": ("Django", "django/db/models/fields/related.py", 1077, 1122),
    "THROUGH_NAME": ("Django", "django/db/models/fields/related.py", 1539, 1550),
    "HISTORY_COPY": ("django-simple-history", "simple_history/models.py", 195, 309),
    "HISTORY_EXTRA": ("django-simple-history", "simple_history/models.py", 307, 493),
    "HISTORY_TRANSFORM": ("django-simple-history", "simple_history/models.py", 545, 578),
    "ALLAUTH_USER": ("django-allauth", "allauth/app_settings.py", 1, 9),
    "ALLAUTH_EMAIL_UNIQUE": ("django-allauth", "allauth/account/app_settings.py", 131, 135),
    "ALLAUTH_JSON_TEXT": ("django-allauth", "allauth/socialaccount/fields.py", 1, 60),
    "SORTABLE_ABSTRACT": ("django-admin-sortable", "adminsortable/models.py", 16, 38),
}


def framework_bytes(binding):
    """Authenticate every supplied source member against its exact artifact binding."""
    if binding.get("subject") in {"ralph", "bytedeck", "inventree"}:
        validate_versions(binding)
    sources = {}
    seen = set()
    for artifact in binding["framework_artifacts"]:
        key = (artifact["name"], artifact["version"])
        if binding.get("subject") == "llemr":
            check(key in LLEMR_ARTIFACTS and artifact["sha256"] == LLEMR_ARTIFACTS[key], "LLEMR version boundary")
        check(identity(artifact["artifact_path"])["sha256"] == artifact["sha256"], "framework archive identity")
        seen.add(key)
        wanted = {member["member"]: member for member in artifact["python_source_members"]}
        check(len(wanted) == len(artifact["python_source_members"]), "duplicate framework source member")
        found = set()
        # Streaming avoids repeatedly seeking/decompressing a gzip archive for
        # the manifest's lexical order. It retains byte-for-byte authentication.
        with tarfile.open(artifact["artifact_path"], "r|*") as archive:
            for entry in archive:
                if entry.name not in wanted:
                    continue
                member = wanted[entry.name]
                data = Path(member["path"]).read_bytes()
                check(
                    len(data) == member["byte_length"] and sha(data) == member["sha256"],
                    "framework source bytes changed",
                )
                check(
                    entry.isfile() and archive.extractfile(entry).read() == data, "source/artifact member disagreement"
                )
                found.add(entry.name)
                relative = "/".join(member["member"].split("/")[1:])
                sources[(artifact["name"], relative)] = {
                    "data": data,
                    "path": relative,
                    "sha256": member["sha256"],
                    "artifact_sha256": artifact["sha256"],
                    "distribution": artifact["name"],
                    "version": artifact["version"],
                    "file_id": None,
                }
        check(found == set(wanted), "missing framework source archive members")
    if binding.get("subject") == "llemr":
        check(seen == set(LLEMR_ARTIFACTS), "incomplete LLEMR exact framework set")
    return sources


def validate_versions(binding):
    """Check interpretation versions against the authenticated snapshot text."""
    subject = binding["subject"]
    path = {
        "ralph": "uv.lock",
        "bytedeck": "requirements-production.txt",
        "inventree": "src/backend/requirements-3.14.txt",
    }[subject]
    source = next(f for f in binding["snapshot_configuration"] if f["snapshot_path"] == path)
    content = Path(source["local_path"]).read_bytes()
    text = content.decode("utf-8")
    check(sha(content) == source["sha256"], "version authority bytes changed")
    if subject == "ralph":
        packages = {p["name"].lower().replace("_", "-"): p for p in tomllib.loads(text)["package"]}
    for artifact in binding["framework_artifacts"]:
        name = artifact["name"].lower().replace("_", "-")
        version = artifact["version"]
        if subject == "ralph":
            package = packages[name]
            check(
                package["version"] == version and package["sdist"]["hash"] == "sha256:" + artifact["sha256"],
                "locked framework version/artifact: " + name,
            )
        elif subject == "bytedeck":
            if artifact.get("transitive_interpretation"):
                rule = artifact["transitive_interpretation"]
                parent = next(
                    a for a in binding["framework_artifacts"] if a["sha256"] == rule["parent_artifact_sha256"]
                )
                check(
                    identity(parent["artifact_path"])["sha256"] == parent["sha256"],
                    "transitive version parent artifact",
                )
                with tarfile.open(parent["artifact_path"], "r:*") as archive:
                    data = archive.extractfile(rule["member"]).read()
                check(
                    sha(data) == rule["source_sha256"] and (name + ">=" + version) in data.decode("utf-8").splitlines(),
                    "transitive declared lower bound",
                )
                continue
            match = re.search(r"^" + re.escape(name) + r"(?:\[[^\]]+\])?>=([^,\s]+)", text, re.M | re.I)
            check(match is not None and match[1] == version, "adopted lower-bound interpretation version: " + name)
        else:
            match = re.search(
                r"^" + re.escape(name) + r"(?:\[[^\]]+\])?==([^\s]+)(.*?)(?=\n[^\s#]|\Z)", text, re.M | re.S | re.I
            )
            check(
                match is not None and match[1] == version and artifact["sha256"] in match[2],
                "compiled framework lock version/artifact: " + name,
            )


def rule_proofs(sources):
    proofs = {}
    for rule, (dist, path, start, end) in RULE_LOCATORS.items():
        f = sources[(dist, path)]
        lines = f["data"].splitlines(keepends=True)
        proofs[rule] = {
            "distribution": dist,
            "version": f["version"],
            "path": path,
            "artifact_sha256": f["artifact_sha256"],
            "source_sha256": f["sha256"],
            "lines": [start, min(end, len(lines))],
            "text": b"".join(lines[start - 1 : end]).decode("utf-8"),
        }
    return proofs
