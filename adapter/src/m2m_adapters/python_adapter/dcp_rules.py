"""Finite, source-bound Peewee rules. These are Adapter facts, never native facts."""

import json
from pathlib import Path

from .raw import check, identity, read_json, sha

RULE_VERSION = "PY046_PEEWEE_3171_LOGICAL_V1"
SOURCE_HASHES = {
    "peewee.py": "d0d4202dc1382f6394cf964bc8b75029389d63f3c873f3b078f630d634e3a747",
    "playhouse/signals.py": "15e1e2ed2c49dd3846d2d55eb3a33fc7f2bec31f774619ac22a912072d182a42",
    "src/flask_login/mixins.py": "80f77ba2d311963c70d1e52150c6c7b2710173f8cad9c61dc60e4a14bb897282",
}
RULES = {
    "FIELD": {
        "file": "peewee.py",
        "lines": [4758, 4807],
        "meaning": "Field null/index/unique/PK defaults false, default column=name; primary key columns sort first",
    },
    "FK": {
        "file": "peewee.py",
        "lines": [5514, 5588],
        "meaning": "ForeignKeyField default column ends _id, referenced field defaults to related primary key; actions remain declared/default None",
    },
    "TABLE": {
        "file": "peewee.py",
        "lines": [6158, 6230],
        "meaning": "Metadata schema defaults None, legacy_table_names True, lowercase identifier table name; no deployed namespace assertion",
    },
    "INHERIT_PK": {
        "file": "peewee.py",
        "lines": [6467, 6550],
        "meaning": "ModelBase copies inherited fields/options and parent PK; otherwise AutoField id; explicit PK replaces default",
    },
    "THROUGH": {
        "file": "peewee.py",
        "lines": [5713, 5796],
        "meaning": "ManyToMany implicit lhs_rhs_through with two FK fields, ordered unique pair, default AutoField id; no exclusive code owner",
    },
    "SIGNALS": {
        "file": "playhouse/signals.py",
        "lines": [66, 86],
        "meaning": "signals.Model only wraps lifecycle methods; no stored fields introduced",
    },
    "USER_MIXIN": {
        "file": "src/flask_login/mixins.py",
        "lines": [1, 50],
        "meaning": "UserMixin has methods and __hash__; no ORM fields/options or model metaclass",
    },
}


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def table_id(repository, commit, boundary, namespace, name):
    check(isinstance(namespace, str) and bool(name), "unestablished table identity")
    return "table:" + sha(compact(["PY046_DCP_TABLE_V1", repository, commit, boundary, RULE_VERSION, namespace, name]))


def column_id(table, name):
    return "column:" + sha(compact(["PY046_DCP_COLUMN_V1", table, name]))


def load_binding(path, raw):
    check(path is not None, "DCP binding required")
    all_bindings = read_json(path)
    b = all_bindings["subjects"][raw.subject]
    check(b["commit"] == raw.git["commit"] and b["tree"] == raw.git["tree"], "stale DCP snapshot")
    for f in b["snapshot_configuration"]:
        check(identity(f["local_path"]) == {k: f[k] for k in ("byte_length", "sha256")}, "DCP configuration changed")
        data = Path(f["local_path"]).read_bytes()
        import hashlib

        check(
            hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() == f["oid"],
            "DCP Git blob identity",
        )
    for a in b["framework_artifacts"]:
        check(a["status"] == "BOUND_SOURCE_ONLY", "framework source unavailable")
        check(
            identity(a["artifact_path"]) == {k: a[k] for k in ("byte_length", "sha256")}, "framework artifact changed"
        )
    if raw.subject == "lms":
        found = {}
        for a in b["framework_artifacts"]:
            for f in a["python_source_members"]:
                relative = "/".join(f["member"].split("/")[1:])
                if relative in SOURCE_HASHES:
                    check(
                        identity(f["path"])["sha256"] == SOURCE_HASHES[relative] == f["sha256"],
                        "versioned rule source changed",
                    )
                    found[relative] = f
        check(set(found) == set(SOURCE_HASHES), "missing Peewee/signals/UserMixin proof")
        requirements = next(f for f in b["snapshot_configuration"] if f["snapshot_path"] == "requirements.txt")
        text = Path(requirements["local_path"]).read_text(encoding="utf-8").lower()
        check("peewee==3.17.1" in text and "flask-login==0.6.3" in text, "LMS exact dependency pins")
    return b
