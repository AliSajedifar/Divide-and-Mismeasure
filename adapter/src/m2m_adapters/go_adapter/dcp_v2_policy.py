"""Pure endpoint and future label-transfer interfaces; no method/model execution."""

from __future__ import annotations

from typing import Any

MODE = "DCP_GO_FILE_SOURCE_SCHEMA_ENDPOINTS_V2"


def endpoint_index(tables: list[dict[str, Any]], relationships: list[dict[str, Any]]) -> dict[str, Any]:
    byid = {t["table_id"]: t for t in tables}
    if len(byid) != len(tables):
        raise ValueError("duplicate table identity")
    incoming = {tid: [] for tid in byid}
    outgoing = {tid: [] for tid in byid}
    seen = set()
    for edge in relationships:
        if edge["relationship_id"] in seen:
            raise ValueError("duplicate effective relationship")
        seen.add(edge["relationship_id"])
        a, b = edge["source_table_id"], edge["target_table_id"]
        if a not in byid or b not in byid:
            raise ValueError("missing relationship table")
        ca, cb = edge["source_column_ids"], edge["target_column_ids"]
        if not ca or len(ca) != len(cb) or len(set(ca)) != len(ca) or len(set(cb)) != len(cb):
            raise ValueError("relationship ordered arity")
        if not set(ca) <= {c["column_id"] for c in byid[a]["columns"]} or not set(cb) <= {
            c["column_id"] for c in byid[b]["columns"]
        }:
            raise ValueError("missing relationship column")
        target_key = edge["target_key"]
        if target_key["kind"] == "PRIMARY_KEY":
            if cb != byid[b]["primary_key"]["column_ids"]:
                raise ValueError("wrong ordered target key")
        else:
            raise ValueError("unsupported or unknown target key")
        outgoing[a].append(edge)
        incoming[b].append(edge)
    return {"incoming": incoming, "outgoing": outgoing}


def relationship_context(
    table_id: str, tables: list[dict[str, Any]], relationships: list[dict[str, Any]]
) -> dict[str, Any]:
    """Explicit endpoint replacement for the three native name-based helpers.

    Counts are distinct source tables sharing a referenced ordered key. Legacy
    text repetition factors (3/2 outgoing, 4/3 incoming) remain downstream.
    """
    graph = endpoint_index(tables, relationships)
    if table_id not in graph["outgoing"]:
        raise ValueError("unknown table")
    origins = []
    for edge in graph["outgoing"][table_id]:
        sources = {
            e["source_table_id"]
            for e in relationships
            if (e["target_table_id"], e["target_column_ids"]) == (edge["target_table_id"], edge["target_column_ids"])
        }
        origins.append(
            {
                "relationship_id": edge["relationship_id"],
                "target_table_id": edge["target_table_id"],
                "ordered_source_column_ids": edge["source_column_ids"],
                "ordered_target_column_ids": edge["target_column_ids"],
                "unique_source_table_for_target_key": len(sources) == 1,
            }
        )
    return {
        "table_id": table_id,
        "outgoing": origins,
        "incoming_source_table_ids": sorted({e["source_table_id"] for e in graph["incoming"][table_id]}),
    }


def transfer_labels(ownership: list[dict[str, Any]], labels: dict[str, Any]) -> dict[str, Any]:
    rows = []
    seen = set()
    for row in ownership:
        uid = row["unit_id"]
        if uid in seen:
            raise ValueError("duplicate file unit")
        seen.add(uid)
        if row["state"] not in {"RESOLVED_DIRECT_OWNERS", "NO_DIRECT_OWNER"}:
            raise ValueError("unknown ownership cannot be treated as empty")
        tables = row["table_ids"]
        if len(tables) != len(set(tables)):
            raise ValueError("duplicate owned table")
        if (row["state"] == "NO_DIRECT_OWNER") != (len(tables) == 0):
            raise ValueError("ownership state contradicts table set")
        supplied = [{"table_id": tid, "label": labels.get(tid)} for tid in tables]
        if not tables:
            state = "NO_DIRECT_OWNER"
            label = None
        elif any(tid not in labels or labels[tid] is None for tid in tables):
            state = "TABLE_LABEL_PENDING"
            label = None
        elif all(labels[tid] == labels[tables[0]] for tid in tables):
            state = "UNANIMOUS_TABLE_LABEL"
            label = labels[tables[0]]
        else:
            state = "TABLE_LABEL_CONFLICT"
            label = None
        rows.append(
            {
                "unit_id": uid,
                "state": state,
                "hard_label": label,
                "all_table_labels": supplied,
                "route": "DIRECT_SEED" if state == "UNANIMOUS_TABLE_LABEL" else "REMAINING_SOURCE",
                "transfer_constraints_allowed": state == "UNANIMOUS_TABLE_LABEL",
            }
        )
    return {
        "rows": rows,
        "remaining_source_unit_ids": [r["unit_id"] for r in rows if r["route"] == "REMAINING_SOURCE"],
        "all_unseeded": all(r["route"] == "REMAINING_SOURCE" for r in rows),
        "semantics": "Contract evaluation only; toy labels are not clustering results.",
    }
