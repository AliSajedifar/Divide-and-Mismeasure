from __future__ import annotations

import math
import numbers
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from .text import utf8_sort_key

LOCAL_RESOLUTION_STATUS = "RESOLVED_LOCAL"

# The controlling matrix contract selects the Parser's high-level invocation-site
# family. Exact subtypes (for example METHOD_INVOCATION) remain provenance, not
# an alternative admission route.
METHOD_CALL_CARRIER_KINDS = frozenset({"METHOD_CALL"})

DEFAULT_INVOCATION_KINDS = frozenset(
    {
        "METHOD_CALL",
        "CONSTRUCTOR_CALL",
        "METHOD_INVOCATION",
        "CONSTRUCTOR_INVOCATION",
        "EXPLICIT_CONSTRUCTOR_INVOCATION",
        "ENUM_CONSTANT_CONSTRUCTION",
    }
)

RLDEC_STRUCTURAL_KINDS = frozenset(
    {
        "EXTENDS",
        "IMPLEMENTS",
        "FIELD_TYPE",
        "PARAMETER_TYPE",
        "RETURN_TYPE",
        "NESTED_TYPE",
        "GENERAL_TYPE_REFERENCE",
    }
)

EndpointLevel = Literal["executable", "type"]


@dataclass(frozen=True)
class RelationOccurrence:
    source_id: str
    target_id: str
    kind: str
    parser_fact_ids: tuple[str, ...]
    span: Mapping[str, Any] | None = None

    def as_edge(self) -> tuple[str, str]:
        return self.source_id, self.target_id


def _record_value(record: object, name: str, default: object = None) -> object:
    if isinstance(record, Mapping):
        return record.get(name, default)
    return getattr(record, name, default)


def _string_value(record: object, *names: str) -> str | None:
    for name in names:
        value = _record_value(record, name)
        if isinstance(value, str) and value:
            return value
    return None


def _mapping_value(record: object, *names: str) -> Mapping[str, Any] | None:
    for name in names:
        value = _record_value(record, name)
        if isinstance(value, Mapping):
            return value
    return None


def _validated_order(ordered_ids: Sequence[str]) -> tuple[str, ...]:
    result = tuple(ordered_ids)
    if any(not isinstance(entity_id, str) or not entity_id for entity_id in result):
        raise ValueError("entity order must contain only non-empty strings")
    if len(result) != len(set(result)):
        raise ValueError("entity order contains duplicate identifiers")
    return result


def _edge_parts(edge: object) -> tuple[str, str, int]:
    if isinstance(edge, RelationOccurrence):
        return edge.source_id, edge.target_id, 1
    if isinstance(edge, Mapping):
        source = _string_value(edge, "source_id", "source", "caller_id")
        target = _string_value(edge, "target_id", "target")
        weight = _record_value(edge, "occurrence_count", _record_value(edge, "count", 1))
    elif isinstance(edge, Sequence) and not isinstance(edge, (str, bytes)):
        if len(edge) not in {2, 3}:
            raise ValueError("edge tuples must contain source, target, and optional count")
        source, target = edge[0], edge[1]
        weight = edge[2] if len(edge) == 3 else 1
    else:
        raise TypeError("edge must be a RelationOccurrence, mapping, or tuple")

    if not isinstance(source, str) or not source or not isinstance(target, str) or not target:
        raise ValueError("edge endpoints must be non-empty strings")
    if isinstance(weight, bool) or not isinstance(weight, numbers.Real):
        raise ValueError("occurrence count must be a non-negative integer")
    numeric_weight = float(weight)
    if not math.isfinite(numeric_weight) or numeric_weight < 0 or not numeric_weight.is_integer():
        raise ValueError("occurrence count must be a non-negative integer")
    count = int(numeric_weight)
    if count > 2**53:
        raise ValueError("occurrence count exceeds exact float64 integer range")
    return source, target, count


def directed_counts(ordered_ids: Sequence[str], edges: Iterable[object]) -> NDArray[np.float64]:
    """Aggregate directed local occurrences over a full, isolate-safe universe.

    Edges whose source or target is outside the admitted universe are ignored.
    Callers still retain those raw facts in coverage/loss records; they simply do
    not become local numeric evidence.
    """

    entity_ids = _validated_order(ordered_ids)
    index = {entity_id: position for position, entity_id in enumerate(entity_ids)}
    counts: dict[tuple[int, int], int] = {}
    for edge in edges:
        source, target, count = _edge_parts(edge)
        source_index = index.get(source)
        target_index = index.get(target)
        if source_index is None or target_index is None or count == 0:
            continue
        key = (source_index, target_index)
        updated = counts.get(key, 0) + count
        if updated > 2**53:
            raise ValueError("aggregated occurrence count exceeds exact float64 integer range")
        counts[key] = updated

    matrix = np.zeros((len(entity_ids), len(entity_ids)), dtype=np.float64, order="C")
    for (source_index, target_index), count in counts.items():
        matrix[source_index, target_index] = float(count)
    return matrix


def binary_symmetric_adjacency(ordered_ids: Sequence[str], edges: Iterable[object]) -> NDArray[np.float64]:
    """Collapse directed multiplicity to binary symmetric adjacency.

    Self occurrences remain ones on the diagonal. The full ordered universe is
    allocated before edge collapse, so isolated entities remain present.
    """

    entity_ids = _validated_order(ordered_ids)
    index = {entity_id: position for position, entity_id in enumerate(entity_ids)}
    adjacency = np.zeros((len(entity_ids), len(entity_ids)), dtype=np.float64, order="C")
    directed_totals: dict[tuple[int, int], int] = {}
    for edge in edges:
        source, target, count = _edge_parts(edge)
        source_index = index.get(source)
        target_index = index.get(target)
        if source_index is None or target_index is None or count == 0:
            continue
        directed_key = (source_index, target_index)
        updated = directed_totals.get(directed_key, 0) + count
        if updated > 2**53:
            raise ValueError("aggregated occurrence count exceeds exact float64 integer range")
        directed_totals[directed_key] = updated
        adjacency[source_index, target_index] = 1.0
        adjacency[target_index, source_index] = 1.0
    return adjacency


def _resolution_status(record: object) -> str | None:
    direct = _string_value(record, "resolution_status", "mapping_status", "status")
    if direct is not None:
        return direct
    declared_target = _mapping_value(record, "declared_target")
    return _string_value(declared_target, "status", "resolution_status") if declared_target is not None else None


def _nested_local_target(record: object) -> str | None:
    declared_target = _mapping_value(record, "declared_target")
    if declared_target is None:
        return None
    target = _mapping_value(declared_target, "target")
    if target is None or _string_value(target, "reference_kind") != "LOCAL":
        return None
    return _string_value(target, "stable_id")


def _reference_target(record: object) -> str | None:
    for field in ("target_reference", "target"):
        reference = _mapping_value(record, field)
        if reference is not None and _string_value(reference, "reference_kind") == "LOCAL":
            stable_id = _string_value(reference, "stable_id")
            if stable_id is not None:
                return stable_id
    return None


def _parser_fact_ids(record: object) -> tuple[str, ...]:
    values: set[str] = set()
    supplied = _record_value(record, "parser_fact_ids", ())
    if isinstance(supplied, Sequence) and not isinstance(supplied, (str, bytes)):
        values.update(value for value in supplied if isinstance(value, str) and value)
    for name in ("relation_id", "site_id", "id"):
        value = _string_value(record, name)
        if value is not None:
            values.add(value)
    if not values:
        raise ValueError("local occurrence is missing Parser fact identity")
    return tuple(sorted(values, key=utf8_sort_key))


def _span(record: object) -> Mapping[str, Any] | None:
    value = _record_value(record, "span")
    return dict(value) if isinstance(value, Mapping) else None


def _occurrence_sort_key(occurrence: RelationOccurrence) -> tuple[bytes, bytes, bytes, tuple[bytes, ...], bytes, int]:
    span = occurrence.span or {}
    file_id = span.get("file_id", "")
    start = span.get("start_utf8_byte", -1)
    return (
        utf8_sort_key(occurrence.source_id),
        utf8_sort_key(occurrence.target_id),
        utf8_sort_key(occurrence.kind),
        tuple(utf8_sort_key(value) for value in occurrence.parser_fact_ids),
        utf8_sort_key(file_id if isinstance(file_id, str) else ""),
        int(start) if isinstance(start, int) else -1,
    )


def _project_endpoint(
    raw_id: str | None,
    explicit_owner_id: str | None,
    endpoint_level: EndpointLevel,
    owner_by_entity: Mapping[str, str] | None,
) -> str | None:
    if endpoint_level == "executable":
        return raw_id
    if explicit_owner_id is not None:
        return explicit_owner_id
    if raw_id is None:
        return None
    if owner_by_entity is None:
        return raw_id
    current = raw_id
    visited: set[str] = set()
    while current not in visited:
        visited.add(current)
        parent = owner_by_entity.get(current)
        if parent is None:
            return current
        current = parent
    return None


def local_invocation_occurrences(
    invocations: Iterable[object],
    *,
    endpoint_level: EndpointLevel = "executable",
    owner_by_entity: Mapping[str, str] | None = None,
    allowed_kinds: Collection[str] | None = DEFAULT_INVOCATION_KINDS,
) -> tuple[RelationOccurrence, ...]:
    """Select explicit local invocation occurrences without promoting weak states."""

    if endpoint_level not in {"executable", "type"}:
        raise ValueError("endpoint_level must be 'executable' or 'type'")
    occurrences: list[RelationOccurrence] = []
    for invocation in invocations:
        status = _resolution_status(invocation)
        if status is not None and status != LOCAL_RESOLUTION_STATUS:
            continue
        kind = _string_value(invocation, "invocation_kind", "kind", "exact_kind")
        if kind is None or (allowed_kinds is not None and kind not in allowed_kinds):
            continue

        raw_source = _string_value(invocation, "source_id", "caller_id")
        raw_target = _string_value(invocation, "target_id", "resolved_target") or _nested_local_target(invocation)
        source_id = _project_endpoint(
            raw_source,
            _string_value(invocation, "source_type_id"),
            endpoint_level,
            owner_by_entity,
        )
        target_id = _project_endpoint(
            raw_target,
            _string_value(invocation, "target_type_id"),
            endpoint_level,
            owner_by_entity,
        )
        if source_id is None or target_id is None:
            continue
        occurrences.append(
            RelationOccurrence(
                source_id=source_id,
                target_id=target_id,
                kind=kind,
                parser_fact_ids=_parser_fact_ids(invocation),
                span=_span(invocation),
            )
        )
    return tuple(sorted(occurrences, key=_occurrence_sort_key))


def invocation_count_matrix(
    ordered_ids: Sequence[str],
    invocations: Iterable[object],
    *,
    endpoint_level: EndpointLevel = "executable",
    owner_by_entity: Mapping[str, str] | None = None,
    allowed_kinds: Collection[str] | None = DEFAULT_INVOCATION_KINDS,
) -> NDArray[np.float64]:
    occurrences = local_invocation_occurrences(
        invocations,
        endpoint_level=endpoint_level,
        owner_by_entity=owner_by_entity,
        allowed_kinds=allowed_kinds,
    )
    return directed_counts(ordered_ids, occurrences)


def invocation_adjacency(
    ordered_executable_ids: Sequence[str],
    invocations: Iterable[object],
    *,
    allowed_kinds: Collection[str] | None = DEFAULT_INVOCATION_KINDS,
) -> NDArray[np.float64]:
    occurrences = local_invocation_occurrences(
        invocations,
        endpoint_level="executable",
        allowed_kinds=allowed_kinds,
    )
    return binary_symmetric_adjacency(ordered_executable_ids, occurrences)


def local_structural_occurrences(
    relations: Iterable[object],
    *,
    owner_by_entity: Mapping[str, str] | None = None,
    allowed_kinds: Collection[str] | None = RLDEC_STRUCTURAL_KINDS,
) -> tuple[RelationOccurrence, ...]:
    """Project explicit local structural facts to directed owning-type edges."""

    occurrences: list[RelationOccurrence] = []
    for relation in relations:
        status = _resolution_status(relation)
        if status is not None and status != LOCAL_RESOLUTION_STATUS:
            continue
        kind = _string_value(relation, "kind", "relation_kind")
        if kind is None or (allowed_kinds is not None and kind not in allowed_kinds):
            continue

        raw_source = _string_value(relation, "source_id", "source_declaration_id")
        raw_target = (
            _string_value(relation, "target_id", "resolved_target")
            or _reference_target(relation)
            or _nested_local_target(relation)
        )
        source_id = _project_endpoint(
            raw_source,
            _string_value(relation, "source_type_id"),
            "type",
            owner_by_entity,
        )
        target_id = _project_endpoint(
            raw_target,
            _string_value(relation, "target_type_id"),
            "type",
            owner_by_entity,
        )
        if source_id is None or target_id is None:
            continue
        occurrences.append(
            RelationOccurrence(
                source_id=source_id,
                target_id=target_id,
                kind=kind,
                parser_fact_ids=_parser_fact_ids(relation),
                span=_span(relation),
            )
        )
    return tuple(sorted(occurrences, key=_occurrence_sort_key))


def structural_relation_counts(
    ordered_type_ids: Sequence[str],
    relations: Iterable[object],
    *,
    owner_by_entity: Mapping[str, str] | None = None,
    allowed_kinds: Collection[str] | None = RLDEC_STRUCTURAL_KINDS,
) -> NDArray[np.float64]:
    occurrences = local_structural_occurrences(
        relations,
        owner_by_entity=owner_by_entity,
        allowed_kinds=allowed_kinds,
    )
    return directed_counts(ordered_type_ids, occurrences)


def combined_interaction_counts(
    ordered_type_ids: Sequence[str],
    invocations: Iterable[object],
    structural_relations: Iterable[object],
    *,
    owner_by_entity: Mapping[str, str] | None = None,
    invocation_kinds: Collection[str] | None = frozenset({"METHOD_CALL", "METHOD_INVOCATION"}),
    structural_kinds: Collection[str] | None = RLDEC_STRUCTURAL_KINDS,
) -> NDArray[np.float64]:
    """Aggregate the frozen RLDec call and structural relation families."""

    calls = invocation_count_matrix(
        ordered_type_ids,
        invocations,
        endpoint_level="type",
        owner_by_entity=owner_by_entity,
        allowed_kinds=invocation_kinds,
    )
    structural = structural_relation_counts(
        ordered_type_ids,
        structural_relations,
        owner_by_entity=owner_by_entity,
        allowed_kinds=structural_kinds,
    )
    return np.ascontiguousarray(calls + structural, dtype=np.float64)


def aggregate_relation_counts(
    ordered_ids: Sequence[str],
    *occurrence_groups: Iterable[object],
) -> NDArray[np.float64]:
    """Aggregate already-projected occurrence groups into one count matrix."""

    entity_ids = _validated_order(ordered_ids)
    matrix = np.zeros((len(entity_ids), len(entity_ids)), dtype=np.float64, order="C")
    for occurrences in occurrence_groups:
        matrix += directed_counts(entity_ids, occurrences)
    return np.ascontiguousarray(matrix, dtype=np.float64)
