"""Manual small source scenarios; real-source fidelity is checked separately.

No Django import or execution. Stub framework syntax exposes just the named
versioned rule hooks, not an alternative framework execution oracle.
"""

import ast
import json
from types import SimpleNamespace

import pytest

from m2m_adapters.python_adapter.dcp_django_check import Checker
from m2m_adapters.python_adapter.dcp_django_models import Producer
from m2m_adapters.python_adapter.raw import sha


def source_fixture(monkeypatch, body):
    files = {}
    source = {}
    entities = {}
    texts = {
        "src/ralph/settings/base.py": "INSTALLED_APPS=['app']\nDEFAULT_AUTO_FIELD='django.db.models.BigAutoField'\n",
        "src/app/__init__.py": "",
        "src/app/models.py": body,
    }
    for index, (path, text) in enumerate(texts.items()):
        fid = "file:" + str(index)
        data = text.encode()
        files[fid] = {"id": fid, "path": path, "sha256": sha(data), "role": "APPLICATION"}
        source[fid] = data
        lines = data.splitlines(keepends=True)
        for node in ast.walk(ast.parse(data)):
            if not isinstance(node, ast.ClassDef):
                continue
            eid = "entity:" + str(len(entities))
            span = [
                sum(map(len, lines[: node.lineno - 1])) + node.col_offset,
                sum(map(len, lines[: node.end_lineno - 1])) + node.end_col_offset,
            ]
            entities[eid] = {"id": eid, "kind": "TYPE", "file_id": fid, "name": node.name, "span": span}
    raw = SimpleNamespace(
        subject="ralph",
        files=files,
        source=source,
        entities=entities,
        bundle={"entities": list(entities.values())},
        git={"commit": "manual-fixture"},
    )
    external = {}
    for path, text in {
        "djmoney/models/fields.py": "from django.db import models\nclass MoneyField(models.DecimalField): pass\n",
        "mptt/models.py": "from django.db import models\nclass MPTTModelBase: pass\nclass MPTTModel(models.Model):\n class Meta: abstract=True\n",
    }.items():
        external["fixture", path] = {
            "data": text.encode(),
            "path": path,
            "sha256": sha(text.encode()),
            "file_id": None,
            "distribution": "manual-fixture",
            "version": "0",
            "artifact_sha256": "fixture",
        }
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_django_catalog.framework_bytes", lambda binding: external)
    monkeypatch.setattr(
        "m2m_adapters.python_adapter.dcp_django_scope.derive_scope", lambda producer: {"manual_fixture": True}
    )

    def scope(checker, actual):
        assert actual == {"manual_fixture": True}

    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_django_check_scope.verify_scope", scope)
    return raw, {"version_authority": "MANUAL_SYNTHETIC_SOURCE_SCENARIO"}


SOURCE = """from django.db import models
from djmoney.models.fields import MoneyField
from mptt.models import MPTTModel
class Abstract(models.Model):
    code=models.CharField(unique=True)
    discard=models.IntegerField()
    class Meta:
        abstract=True
        unique_together=(('code','title'),)
class Parent(Abstract):
    discard=None
    title=models.TextField()
    price=MoneyField(null=True,default_currency='USD')
class Child(Parent):
    count=models.IntegerField(default=7)
    class Meta: pass
class Alias(Parent):
    class Meta: proxy=True
class Tree(MPTTModel):
    title=models.TextField()
    peers=models.ManyToManyField('self')
class Record(models.Model):
    parent=models.ForeignKey(Parent,to_field='code',on_delete=models.PROTECT,db_constraint=False)
"""


def test_manual_abstract_override_meta_mti_proxy_and_generated_columns(monkeypatch):
    raw, binding = source_fixture(monkeypatch, SOURCE)
    schema = json.loads(json.dumps(Producer(raw, binding).emit()))
    audit = Checker(raw, binding).verify(schema)
    tables = {t["name"]: t for t in schema["tables"]}
    assert audit["tables"] == 5
    assert "app_alias" not in tables
    assert [c["name"] for c in tables["app_parent"]["columns"]] == ["id", "code", "title", "price_currency", "price"]
    assert [c["name"] for c in tables["app_child"]["columns"]] == ["parent_ptr_id", "count"]
    assert [c["name"] for c in tables["app_tree"]["columns"]] == ["id", "title", "lft", "rght", "tree_id", "level"]
    assert tables["app_parent"]["columns"][3]["nullable"] is True
    assert tables["app_parent"]["columns"][3]["default_expression"] == "'USD'"
    names = {c["id"]: c["field_name"] for c in tables["app_parent"]["columns"]}
    assert [[names[c] for c in key] for key in tables["app_parent"]["unique_keys"]] == [["code"], ["code", "title"]]
    rel = next(r for r in schema["relationships"] if r["source_table"] == tables["app_record"]["id"])
    assert rel["target_key_kind"] == "UNIQUE_KEY" and rel["db_constraint"] is False
    assert [names[c] for c in rel["target_columns"]] == ["code"]
    assert tables["app_tree_peers"]["owner_file_ids"] == []


def test_uninterpreted_custom_field_is_a_barrier(monkeypatch):
    raw, binding = source_fixture(
        monkeypatch,
        "from django.db import models\nfrom unknown import CustomField\nclass Thing(models.Model):\n value=CustomField()\n",
    )
    with pytest.raises(ValueError, match="uninterpreted field constructor"):
        Producer(raw, binding).emit()
    checker = Checker(raw, binding)
    with pytest.raises(ValueError, match="unrecognized field constructor"):
        checker.collect()


def test_manual_ordered_source_and_generated_candidate_corruption(monkeypatch):
    raw, binding = source_fixture(monkeypatch, SOURCE)
    schema = json.loads(json.dumps(Producer(raw, binding).emit()))
    schema["generated_candidate_inventory"] = []
    with pytest.raises(ValueError, match="generated model candidate census"):
        Checker(raw, binding).verify(schema)
