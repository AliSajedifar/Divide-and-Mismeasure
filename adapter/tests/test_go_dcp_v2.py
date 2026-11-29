"""Small contract fixtures; never import or execute a method or application."""

import copy

import pytest

from m2m_adapters.go_adapter.dcp_v2_check import independent_apply
from m2m_adapters.go_adapter.dcp_v2_dependencies import framework_bindings
from m2m_adapters.go_adapter.dcp_v2_policy import endpoint_index, relationship_context, transfer_labels
from m2m_adapters.go_adapter.dcp_v2_sql import transition


def fixture():
    tables = [
        {
            "table_id": t,
            "columns": [{"column_id": t + "." + c} for c in cols],
            "primary_key": {"column_ids": [t + "." + c for c in pk]},
        }
        for t, cols, pk in [
            ("join", ["subscription_id", "tag_id"], ["subscription_id", "tag_id"]),
            ("subscription", ["id"], ["id"]),
            ("tag", ["id"], ["id"]),
            ("composite", ["a", "b"], ["a", "b"]),
        ]
    ]
    edges = [
        {
            "relationship_id": str(i),
            "source_table_id": "join",
            "source_column_ids": ["join." + c],
            "target_table_id": t,
            "target_column_ids": [t + ".id"],
            "target_key": {"kind": "PRIMARY_KEY"},
        }
        for i, c, t in [(1, "subscription_id", "subscription"), (2, "tag_id", "tag")]
    ]
    return tables, edges


def test_endpoint_names_and_repeated_ids_resolve_exactly():
    tables, edges = fixture()
    graph = endpoint_index(tables, edges)
    assert graph["incoming"]["tag"][0]["source_column_ids"] == ["join.tag_id"]
    assert relationship_context("join", tables, edges)["outgoing"][0]["target_table_id"] == "subscription"
    assert relationship_context("tag", tables, edges)["incoming_source_table_ids"] == ["join"]


@pytest.mark.parametrize(
    "kind", ["missing_table", "missing_column", "wrong_key_order", "duplicate_edge", "wrong_arity"]
)
def test_endpoint_rejections(kind):
    tables, edges = fixture()
    if kind == "missing_table":
        edges[0]["target_table_id"] = "absent"
    if kind == "missing_column":
        edges[0]["target_column_ids"] = ["tag.missing"]
    if kind == "wrong_key_order":
        edges[0].update(
            target_table_id="composite",
            source_column_ids=["join.subscription_id", "join.tag_id"],
            target_column_ids=["composite.b", "composite.a"],
        )
    if kind == "duplicate_edge":
        edges.append(copy.deepcopy(edges[0]))
    if kind == "wrong_arity":
        edges[0]["source_column_ids"].append("join.tag_id")
    with pytest.raises(ValueError):
        endpoint_index(tables, edges)


def test_ordered_composite_endpoint():
    tables, edges = fixture()
    edges[0].update(
        target_table_id="composite",
        source_column_ids=["join.subscription_id", "join.tag_id"],
        target_column_ids=["composite.a", "composite.b"],
    )
    assert len(endpoint_index(tables, edges)["incoming"]["composite"]) == 1


def test_one_many_conflict_and_unowned_retains_every_file():
    owners = [
        {"unit_id": str(i), "state": "RESOLVED_DIRECT_OWNERS" if ts else "NO_DIRECT_OWNER", "table_ids": ts}
        for i, ts in enumerate([["a"], ["a", "b"], ["a", "c"], [], ["d"]])
    ]
    result = transfer_labels(owners, {"a": 1, "b": 1, "c": 2})
    assert [r["state"] for r in result["rows"]] == [
        "UNANIMOUS_TABLE_LABEL",
        "UNANIMOUS_TABLE_LABEL",
        "TABLE_LABEL_CONFLICT",
        "NO_DIRECT_OWNER",
        "TABLE_LABEL_PENDING",
    ]
    assert result["remaining_source_unit_ids"] == ["2", "3", "4"]
    assert result["rows"][2]["hard_label"] is None and not result["rows"][2]["transfer_constraints_allowed"]
    assert result["rows"][2]["all_table_labels"] == [{"table_id": "a", "label": 1}, {"table_id": "c", "label": 2}]
    assert transfer_labels(owners, {})["all_unseeded"]


def test_unknown_owner_and_duplicate_file_rejected():
    with pytest.raises(ValueError):
        transfer_labels([{"unit_id": "x", "state": "UNKNOWN", "table_ids": []}], {})
    row = {"unit_id": "x", "state": "NO_DIRECT_OWNER", "table_ids": []}
    with pytest.raises(ValueError):
        transfer_labels([row, row], {})


def event(sql):
    return {"sql": sql, "evidence": {"file_id": "file1", "start": 0, "end": 1}, "guards": []}


def test_guarded_join_does_not_replace_prior_actions():
    statement = "CREATE TABLE IF NOT EXISTS links (a uuid, b uuid, PRIMARY KEY (a,b), FOREIGN KEY (a) REFERENCES items(id) ON DELETE CASCADE);"
    tables = {}
    transition(tables, event(statement))
    transition(tables, event(statement))
    assert len(tables["links"]["foreign_keys"]) == 1
    assert len(tables["links"]["foreign_keys"][0]["declaration_occurrences"]) == 2
    before = copy.deepcopy(tables["links"]["foreign_keys"][0]["actions"])
    transition(tables, event(statement.replace("CASCADE", "RESTRICT")))
    assert tables["links"]["foreign_keys"][0]["actions"] == before
    assert len(tables["links"]["foreign_keys"][0]["declaration_occurrences"]) == 2


def test_fresh_sql_required_add_drop_and_key_removal():
    sqls = [
        "CREATE TABLE IF NOT EXISTS organizations_domains (domain varchar PRIMARY KEY);",
        "ALTER TABLE organizations_domains ADD COLUMN active boolean;",
        "ALTER TABLE organizations_domains DROP CONSTRAINT organizations_domains_pkey;",
        "ALTER TABLE organizations_domains DROP COLUMN active;",
    ]
    a = {}
    b = {}
    for sql in sqls:
        transition(a, event(sql))
        independent_apply(b, event(sql))
    assert [c["name"] for c in a["organizations_domains"]["columns"]] == ["domain"]
    assert a["organizations_domains"]["primary_key"]["names"] == b["organizations_domains"]["pk"] == []
    assert a["organizations_domains"]["primary_key"]["origin"] == "KNOWN_ABSENT_AFTER_SOURCE_TRANSITION"


def test_framework_hash_mutation_detected(tmp_path):
    import json

    d = tmp_path / "subjects" / "hammond"
    d.mkdir(parents=True)
    (tmp_path / "framework.go").write_text("changed")
    row = {
        "module": "gorm",
        "version": "v1",
        "native_dependency_digest": "digest",
        "relative_path": "gorm.go",
        "retained_copy": "framework.go",
        "bytes": 1,
        "sha256": "bad",
    }
    (d / "DERIVATION_RULES.json").write_text(json.dumps({"files": [row]}))
    (d / "DEPENDENCY_BINDINGS.json").write_text("[]")
    with pytest.raises(ValueError, match="framework witness changed"):
        framework_bindings(d)
