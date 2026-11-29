"""Discriminating fixtures for the unpublished Django source interpretation."""

import base64
import json

import pytest

from m2m_adapters.python_adapter.dcp_llemr import (
    declaration_interpretation,
    read_declarations,
    schema_from_declarations,
)
from m2m_adapters.python_adapter.dcp_llemr_verify import audit_schema
from m2m_adapters.python_adapter.raw import Raw, sha
from test_python046_dcp import raw_source


SOURCE = """from django.db import models
from simple_history.models import HistoricalRecords
class Base(models.Model):
    code = models.CharField(primary_key=True, max_length=10)
    class Meta:
        abstract = True
class User(Base):
    label = models.CharField(max_length=40)
    duplicate = models.IntegerField(default=3)
    parent = models.ForeignKey('self', on_delete=models.PROTECT)
    duplicate = models.TextField(default='last')
    peers = models.ManyToManyField('self')
    history = HistoricalRecords()
"""
CONFIG = """DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'
DJANGO_APPS = []
THIRD_PARTY_APPS = []
LOCAL_APPS = ['osler.users.apps.UsersConfig']
AUTH_USER_MODEL = 'users.User'
"""


@pytest.fixture
def django_fixture(monkeypatch):
    raw = raw_source(SOURCE)
    bundle = raw.bundle
    bundle["source_files"][0]["path"] = "osler/users/models.py"
    data = CONFIG.encode()
    bundle["source_files"].append(
        {
            "id": "config",
            "path": "config/settings/base.py",
            "role": "CONFIGURATION",
            "origin": "GIT_BLOB",
            "parse_status": "PARSED",
            "sha256": sha(data),
            "byte_length": len(data),
            "bytes_base64": base64.b64encode(data).decode(),
        }
    )
    raw = Raw(bundle, "llemr")
    # Fixture boundary: no external model modules. Source reading and all
    # inheritance/field/schema algorithms remain the production implementations.
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_llemr.framework_bytes", lambda binding: {})
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_llemr.rule_proofs", lambda sources: {})
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_llemr.EXTERNAL_MODEL_MODULES", {})
    monkeypatch.setattr("m2m_adapters.python_adapter.dcp_llemr_verify.framework_bytes", lambda binding: {})
    facts = declaration_interpretation(raw, {})
    schema = schema_from_declarations(raw, facts)
    return raw, facts, schema


def test_django_abstract_pk_shadowing_through_and_history_remain_provisional(django_fixture):
    raw, facts, schema = django_fixture
    audit = audit_schema(raw, {}, schema)
    assert audit["ordinary_tables_checked"] == 1
    assert audit["implicit_join_tables_checked"] == 1
    assert audit["history_tables_checked"] == 1
    assert not audit["actual_emitted_input"] and audit["remaining_mandatory"]
    user = next(t for t in schema["tables"] if not t["implicit"])
    assert [c["name"] for c in user["columns"]] == ["code", "label", "parent_id", "duplicate"]
    assert user["columns"][-1]["constructor"] == "TextField"
    assert user["columns"][-1]["default_expression"] == "'last'"
    row = next(d for d in facts["declarations"] if d["name"] == "User")
    assert len(row["overwritten"]) == 1 and "IntegerField" in row["overwritten"][0]["source"]["text"]
    join = next(t for t in schema["tables"] if t["model_name"].endswith("_peers"))
    assert [c["name"] for c in join["columns"]] == ["id", "from_user_id", "to_user_id"]
    assert join["owner_file_ids"] == []


@pytest.mark.parametrize(
    "mutation",
    ["column_order", "identity", "composite_order", "endpoint", "occurrence", "history_constraint", "missing_model"],
)
def test_provisional_django_actual_file_semantic_corruption_rejected(django_fixture, tmp_path, mutation):
    raw, facts, schema = django_fixture
    ordinary = next(t for t in schema["tables"] if not t["implicit"])
    join = next(t for t in schema["tables"] if t["model_name"].endswith("_peers"))
    if mutation == "column_order":
        ordinary["columns"][1:3] = reversed(ordinary["columns"][1:3])
    elif mutation == "identity":
        ordinary["id"] = "table:resealed-wrong"
    elif mutation == "composite_order":
        join["unique_keys"][0].reverse()
    elif mutation == "endpoint":
        schema["relationships"][0]["target_columns"] = ["column:wrong"]
    elif mutation == "occurrence":
        join["columns"][1]["contributors"][0]["span"][0] += 1
    elif mutation == "history_constraint":
        next(r for r in schema["relationships"] if r["db_constraint"] is False)["db_constraint"] = True
    else:
        schema["tables"].remove(ordinary)
    path = tmp_path / "provisional-schema.json"
    path.write_text(json.dumps(schema), encoding="utf-8")
    # A correct hash over changed bytes is not scientific verification.
    (tmp_path / "manifest.json").write_text(json.dumps({path.name: {"sha256": sha(path.read_bytes())}}))
    with pytest.raises(ValueError):
        audit_schema(raw, {}, json.loads(path.read_text()))


def test_dynamic_storage_value_is_not_a_known_default():
    source = SOURCE.replace("primary_key=True", "primary_key=select_primary_key()")
    data = source.encode()
    record = {"data": data, "path": "osler/users/models.py", "file_id": "f", "sha256": sha(data)}
    with pytest.raises(ValueError, match="schema expression unbound"):
        read_declarations(record, "osler.users.models", {})
