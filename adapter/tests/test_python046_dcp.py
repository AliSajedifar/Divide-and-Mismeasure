"""Focused source-interpretation fixtures. No framework/model execution."""

import ast
import base64
import json

import pytest

from m2m_adapters.python_adapter.dcp import derive_peewee
from m2m_adapters.python_adapter.dcp_verify import reconstruct
from m2m_adapters.python_adapter.raw import Raw, sha

SOURCE = """from playhouse.signals import Model
from flask_login import UserMixin
from peewee import TextField, ForeignKeyField, ManyToManyField
class BaseModel(Model):
    class Meta:
        database = database
class Account(UserMixin, BaseModel):
    code = TextField(primary_key=True)
    class Meta:
        table_name = "accounts"
class Link(BaseModel):
    account = ForeignKeyField(Account)
    tags = ManyToManyField(Account)
    class Meta:
        indexes = ((('account_id', 'id'), True),)
ALL_MODELS = BaseModel.__subclasses__()
"""


def raw_source(source=SOURCE):
    data = source.encode()
    file = {
        "id": "f",
        "path": "lms/lmsdb/models.py",
        "role": "APPLICATION",
        "origin": "GIT_BLOB",
        "parse_status": "PARSED",
        "sha256": sha(data),
        "byte_length": len(data),
        "bytes_base64": base64.b64encode(data).decode(),
    }
    entities = [
        {
            "id": "m",
            "kind": "MODULE",
            "native_kind": "MODULE",
            "name": "models",
            "file_id": "f",
            "availability": "AVAILABLE",
            "span": [0, len(data)],
        }
    ]
    lines = data.splitlines(keepends=True)
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.ClassDef):
            span = [
                sum(map(len, lines[: n.lineno - 1])) + n.col_offset,
                sum(map(len, lines[: n.end_lineno - 1])) + n.end_col_offset,
            ]
            entities.append(
                {
                    "id": n.name + str(n.lineno),
                    "kind": "TYPE",
                    "native_kind": "CLASS",
                    "name": n.name,
                    "file_id": "f",
                    "availability": "AVAILABLE",
                    "span": span,
                    "owner_id": "m",
                }
            )
    return Raw(
        {
            "source_files": [file],
            "entities": entities,
            "relations": [],
            "build_units": [],
            "repository_snapshots": [{"git": {"commit": "test", "tree": "test"}}],
            "analysis": {"context_id": "test", "implementation": "m2m-python-parser-0.4.6-semantic-review-fixes"},
        },
        "lms",
    )


def test_source_defaults_exact_endpoint_composite_order_and_ownerless_join():
    raw = raw_source()
    a = derive_peewee(raw, {})
    e = reconstruct(raw, {})
    assert a == e
    tables = {t["model_name"]: t for t in a["tables"]}
    assert len(tables) == 3 and len(a["relationships"]) == 3
    account = tables["Account"]
    link = tables["Link"]
    join = tables["LinkAccountThrough"]
    assert account["name"] == "accounts" and [c["name"] for c in account["columns"]] == ["code"]
    assert [c["name"] for c in link["columns"]] == ["id", "account_id"]
    assert link["unique_keys"] == [[link["columns"][1]["id"], link["columns"][0]["id"]]]
    target = next(r for r in a["relationships"] if r["source_table"] == link["id"])
    assert target["target_columns"] == [account["columns"][0]["id"]]
    assert join["owner_file_ids"] == [] and join["contributors"] and join["implicit"]
    assert all(t["namespace"] == "" for t in tables.values())
    assert a["deployment_schema"] is None and a["native_recognition"].startswith("UNCHANGED")


@pytest.mark.parametrize(
    "old,new",
    [
        ('table_name = "accounts"', "table_name = read_name()"),
        ("ForeignKeyField(Account)", "ForeignKeyField(Missing)"),
        ("TextField(primary_key=True)", 'TextField(primary_key=True, db_column="custom")'),
        ("ManyToManyField(Account)", "ManyToManyField(Account, through_model=Unknown)"),
    ],
)
def test_unknown_mandatory_source_rule_blocks_publication(old, new):
    raw = raw_source(SOURCE.replace(old, new))
    with pytest.raises(ValueError):
        derive_peewee(raw, {})
    with pytest.raises(ValueError):
        reconstruct(raw, {})


@pytest.mark.parametrize("mutation", ["key_order", "endpoint", "contributors", "owner", "unknown"])
def test_resealed_schema_is_rejected_even_if_cardinality_unchanged(tmp_path, monkeypatch, mutation):
    from m2m_adapters.core.serialization import write_json
    from m2m_adapters.python_adapter.custody import package_members
    from m2m_adapters.python_adapter.projection import Projection
    from m2m_adapters.python_adapter.verify import verify_package
    from m2m_adapters.python_adapter.writer import write_payload

    # Only external binding I/O is replaced in this synthetic source fixture. Both scientific interpreters run.
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp.load_binding", lambda path, raw: {})
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_verify.load_binding", lambda path, raw: {})
    raw = raw_source()
    raw.binding = {
        "context_sha256": "fixture",
        "input_members": {"subjects/lms/semantic-bundle.json": {"sha256": "fixture"}},
    }
    write_payload(tmp_path, Projection(raw), "data-centric", tmp_path / "fixture-binding.json")
    verify_package(tmp_path, raw, published=False)
    wrong = json.loads((tmp_path / "schema-evidence.json").read_text())
    if mutation == "key_order":
        table = next(t for t in wrong["tables"] if t["model_name"] == "Link")
        table["unique_keys"][0].reverse()
    elif mutation == "endpoint":
        wrong["relationships"][0]["target_columns"] = ["wrong-column"]
    elif mutation == "contributors":
        row = wrong["relationships"][0]
        row["contributors"] = [wrong["relationships"][1]["contributors"][0]]
        # The two through endpoints can share a source site; force a wrong span while retaining one occurrence.
        row["contributors"][0]["span"][0] += 1
    elif mutation == "owner":
        next(t for t in wrong["tables"] if t["implicit"])["owner_file_ids"] = ["f"]
    else:
        wrong["native_recognition"] = "KNOWN_ABSENT"
    write_json(tmp_path / "schema-evidence.json", wrong)
    write_json(tmp_path / "data.json", {t["id"]: t for t in wrong["tables"]})
    write_json(tmp_path / "relationships.json", wrong["relationships"])
    write_json(tmp_path / "manifest.json", package_members(tmp_path))
    with pytest.raises(ValueError, match="independent schema"):
        verify_package(tmp_path, raw, published=False)
