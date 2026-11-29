"""Two evidence regressions and the explicit historical-producer binding."""

import copy
import json

import pytest

from m2m_adapters.go_adapter.dcp_v2_check import (
    check_fk_provenance,
    check_transition_trace,
    independent_apply,
)
from m2m_adapters.go_adapter.dcp_v2_identity import OriginalProducerEvidence
from m2m_adapters.go_adapter.intake import binding


def event(start):
    # Authentic Seatsurfing regression spans; never production whitelist rules.
    return {
        "sql": "CREATE TABLE IF NOT EXISTS location_floor_plans (id uuid PRIMARY KEY, location_id uuid REFERENCES locations(id) ON DELETE CASCADE)",
        "evidence": {"file_id": "floor-plan-source", "start": start, "end": start + 218},
    }


def test_distinct_repeated_declarations_and_dispositions():
    tables = {}
    independent_apply(tables, event(517))
    independent_apply(tables, event(1256))
    expected = tables["location_floor_plans"]["fks"][0]
    actual = {
        "declaration_occurrences": copy.deepcopy(expected["occurrence_evidence"]),
        "evidence": expected["evidence"],
    }
    check_fk_provenance(actual, expected)
    assert [r["disposition"] for r in actual["declaration_occurrences"]] == [
        "EFFECTIVE_CREATE_CONSTRAINT",
        "NOOP_ALREADY_EXISTS_SAME_DECLARATION",
    ]
    duplicate = copy.deepcopy(actual)
    duplicate["declaration_occurrences"][1] = copy.deepcopy(duplicate["declaration_occurrences"][0])
    with pytest.raises(ValueError, match="FK occurrence provenance/disposition"):
        check_fk_provenance(duplicate, expected)
    disposition = copy.deepcopy(actual)
    disposition["declaration_occurrences"][1]["disposition"] = "EFFECTIVE_CREATE_CONSTRAINT"
    with pytest.raises(ValueError, match="FK occurrence provenance/disposition"):
        check_fk_provenance(disposition, expected)


def test_two_constraints_at_one_statement_anchor_are_legal():
    e = event(517)
    e["sql"] = (
        "CREATE TABLE IF NOT EXISTS subscription_tags (subscription_id INTEGER, tag_id INTEGER, PRIMARY KEY(subscription_id,tag_id), FOREIGN KEY(subscription_id) REFERENCES subscriptions(id), FOREIGN KEY(tag_id) REFERENCES tags(id))"
    )
    tables = {}
    independent_apply(tables, e)
    fks = tables["subscription_tags"]["fks"]
    assert len(fks) == 2 and fks[0]["occurrence_evidence"] == fks[1]["occurrence_evidence"]
    for fk in fks:
        check_fk_provenance({"declaration_occurrences": fk["occurrence_evidence"], "evidence": fk["evidence"]}, fk)


@pytest.mark.parametrize("mutation", ["empty", "missing", "reordered", "repeated", "wrong_outcome", "wrong_phase"])
def test_ordered_transition_semantics(mutation):
    tables = {}
    e = {
        "sql": "ALTER TABLE subscriptions ADD COLUMN original_currency TEXT DEFAULT 'USD'",
        "evidence": {"file_id": "migrations", "start": 10, "end": 20},
    }
    first = {
        "phase": "PRE_SUBSCRIPTION_MIGRATION",
        "evidence": e["evidence"],
        "outcomes": independent_apply(tables, e, missing_allowed=True),
    }
    second = {"phase": "FACTORY", "evidence": event(517)["evidence"], "outcomes": independent_apply(tables, event(517))}
    expected = [first, second]
    check_transition_trace(copy.deepcopy(expected), expected)
    actual = copy.deepcopy(expected)
    if mutation == "empty":
        actual = []
    elif mutation == "missing":
        actual.pop()
    elif mutation == "reordered":
        actual.reverse()
    elif mutation == "repeated":
        actual[1] = copy.deepcopy(actual[0])
    elif mutation == "wrong_outcome":
        actual[0]["outcomes"][0]["outcome"] = "APPLIED"
    else:
        actual[0]["phase"] = "FACTORY"
    with pytest.raises(ValueError, match="ordered transition evidence"):
        check_transition_trace(actual, expected)


def test_noop_variant_actions_are_not_effective_actions():
    tables = {}
    first = event(517)
    first["sql"] = first["sql"].replace(" ON DELETE CASCADE", "")
    independent_apply(tables, first)
    outcomes = independent_apply(tables, event(1256))
    assert outcomes[0]["outcome"] == "NOOP_ALREADY_EXISTS"
    assert tables["location_floor_plans"]["fks"][0]["actions"]["on_delete"]["value"] is None
    altered = copy.deepcopy(outcomes)
    altered[0]["declared_variant"]["foreign_keys"][0]["clause"][-1] = "RESTRICT"
    with pytest.raises(ValueError, match="ordered transition evidence"):
        check_transition_trace([{"outcomes": altered}], [{"outcomes": outcomes}])


def test_empty_schema_and_empty_unpromised_trace():
    tables = {}
    e = event(1)
    e["sql"] = "CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY)"
    independent_apply(tables, e)
    assert tables["settings"]["fks"] == []
    check_transition_trace([], [])


def test_original_source_resolution_rejects_invalid_archived_binding(tmp_path):
    old = tmp_path / "old.py"
    old.write_bytes(b"old producer")

    def ref(p):
        return {"path": str(p), **binding(p)}

    original = {"path": str(tmp_path / "changed-live.py"), **binding(old)}
    producer = {"files": [original], "runtime": {"binaries": {}}}
    producer_path = tmp_path / "producer.json"
    producer_path.write_text(json.dumps(producer))
    mapping = {
        "format": "DCP_ORIGINAL_PRODUCER_SOURCE_MAP_V1",
        "producer_manifest": ref(producer_path),
        "mappings": [{"original": original, "retained": ref(old)}],
    }
    path = tmp_path / "mapping.json"
    path.write_text(json.dumps(mapping))
    OriginalProducerEvidence(ref(path)).authenticate(producer)
    old.write_bytes(b"new verifier")
    with pytest.raises(ValueError, match="original producer evidence bytes differ"):
        OriginalProducerEvidence(ref(path)).authenticate(producer)
