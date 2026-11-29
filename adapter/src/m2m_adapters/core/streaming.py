from __future__ import annotations

from collections.abc import Iterable, Iterator, MutableMapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import ijson  # type: ignore[import-untyped]
from ijson.common import JSONError, ObjectBuilder  # type: ignore[import-untyped]

from .contracts import ParserPackageError

EventKind = Literal["start_array", "item", "end_array", "value"]


@dataclass(frozen=True)
class TopLevelEvent:
    """One bounded-memory event for a top-level JSON member.

    Arrays emit a boundary, one item event at a time, and a closing boundary.
    Object and scalar members emit one value event.  The abstraction is small on
    purpose: callers can validate a large bundle in one pass without ever
    materialising a top-level array.
    """

    family: str
    kind: EventKind
    value: Any = None
    index: int | None = None
    count: int | None = None


class _NoDuplicateMap(dict[str, Any]):
    """Mapping used by ijson's ObjectBuilder to reject duplicate JSON keys."""

    def __setitem__(self, key: str, value: Any) -> None:
        if key in self:
            raise ParserPackageError(f"duplicate JSON object key: {key!r}")
        super().__setitem__(key, value)


def _build_container(first: tuple[str, str, Any], events: Iterator[tuple[str, str, Any]]) -> Any:
    _, first_event, first_value = first
    if first_event not in {"start_map", "start_array"}:
        raise ParserPackageError(f"internal streaming error: {first_event!r} is not a container")

    builder = ObjectBuilder(map_type=_NoDuplicateMap)
    builder.event(first_event, first_value)
    depth = 1
    while depth:
        try:
            _, event, value = next(events)
        except StopIteration as exc:
            raise ParserPackageError("truncated JSON container") from exc
        builder.event(event, value)
        if event in {"start_map", "start_array"}:
            depth += 1
        elif event in {"end_map", "end_array"}:
            depth -= 1
    return builder.value


def _skip_container(first_event: str, events: Iterator[tuple[str, str, Any]]) -> None:
    if first_event not in {"start_map", "start_array"}:
        return
    depth = 1
    while depth:
        try:
            _, event, _ = next(events)
        except StopIteration as exc:
            raise ParserPackageError("truncated JSON container") from exc
        if event in {"start_map", "start_array"}:
            depth += 1
        elif event in {"end_map", "end_array"}:
            depth -= 1


def stream_top_level(
    path: Path,
    selected: Iterable[str] | None = None,
) -> Iterator[TopLevelEvent]:
    """Stream selected top-level members of *path* with ijson.

    Unselected members are still parsed (so malformed trailing JSON cannot be
    hidden), but their nested values are discarded immediately.  Root and
    nested duplicate keys are rejected rather than silently overwritten.
    """

    selected_set = None if selected is None else frozenset(selected)
    from .operational import check_stop

    try:
        with path.open("rb") as handle:
            events = iter(ijson.parse(handle))
            try:
                first = next(events)
            except StopIteration as exc:
                raise ParserPackageError(f"empty JSON document: {path}") from exc
            if first[:2] != ("", "start_map"):
                raise ParserPackageError(f"top-level JSON value must be an object: {path}")

            root_keys: set[str] = set()
            root_closed = False
            while True:
                check_stop()
                try:
                    prefix, event, value = next(events)
                except StopIteration:
                    break

                if prefix == "" and event == "end_map":
                    root_closed = True
                    break
                if prefix != "" or event != "map_key" or not isinstance(value, str):
                    raise ParserPackageError(f"invalid top-level JSON event in {path}: {(prefix, event)!r}")
                if value in root_keys:
                    raise ParserPackageError(f"duplicate top-level JSON key {value!r} in {path}")
                root_keys.add(value)
                family = value

                try:
                    first_value = next(events)
                except StopIteration as exc:
                    raise ParserPackageError(f"missing value for top-level key {family!r}") from exc
                value_prefix, value_event, scalar = first_value
                if value_prefix != family:
                    raise ParserPackageError(f"invalid prefix for top-level key {family!r}: {value_prefix!r}")
                wanted = selected_set is None or family in selected_set

                if value_event == "start_array":
                    if wanted:
                        yield TopLevelEvent(family=family, kind="start_array", count=0)
                    count = 0
                    while True:
                        check_stop()
                        try:
                            item_prefix, item_event, item_value = next(events)
                        except StopIteration as exc:
                            raise ParserPackageError(f"truncated top-level array {family!r} in {path}") from exc
                        if item_prefix == family and item_event == "end_array":
                            break
                        if item_prefix != f"{family}.item":
                            raise ParserPackageError(
                                f"invalid item prefix in top-level array {family!r}: {item_prefix!r}"
                            )
                        if item_event in {"start_map", "start_array"}:
                            if wanted:
                                built = _build_container((item_prefix, item_event, item_value), events)
                                yield TopLevelEvent(family=family, kind="item", value=built, index=count)
                            else:
                                _skip_container(item_event, events)
                        elif item_event in {"null", "boolean", "integer", "double", "number", "string"}:
                            if wanted:
                                yield TopLevelEvent(family=family, kind="item", value=item_value, index=count)
                        else:
                            raise ParserPackageError(f"invalid JSON array item event {item_event!r} in {family!r}")
                        count += 1
                    if wanted:
                        yield TopLevelEvent(family=family, kind="end_array", count=count)
                elif value_event in {"start_map", "start_array"}:
                    if wanted:
                        built = _build_container(first_value, events)
                        yield TopLevelEvent(family=family, kind="value", value=built)
                    else:
                        _skip_container(value_event, events)
                elif value_event in {"null", "boolean", "integer", "double", "number", "string"}:
                    if wanted:
                        yield TopLevelEvent(family=family, kind="value", value=scalar)
                else:
                    raise ParserPackageError(f"invalid value event {value_event!r} for top-level key {family!r}")

            if not root_closed:
                raise ParserPackageError(f"truncated top-level JSON object: {path}")
            try:
                trailing = next(events)
            except StopIteration:
                trailing = None
            if trailing is not None:
                raise ParserPackageError(f"trailing JSON value or data in {path}")
    except ParserPackageError:
        raise
    except (JSONError, OSError, UnicodeError, ValueError) as exc:
        raise ParserPackageError(f"cannot stream JSON document {path}: {exc}") from exc


def iter_json_items(path: Path, family: str) -> Iterator[Any]:
    """Yield one item at a time from a declared top-level array.

    Object/scalar families yield their single value.  Missing families and a
    type mismatch are package errors, which prevents a missing fact family from
    being mistaken for a scientifically meaningful empty array.
    """

    seen = False
    is_array = False
    for event in stream_top_level(path, {family}):
        if event.family != family:
            continue
        seen = True
        if event.kind == "start_array":
            is_array = True
        elif event.kind == "item":
            yield event.value
        elif event.kind == "value":
            if is_array:
                raise ParserPackageError(f"mixed container types for family {family!r} in {path}")
            yield event.value
    if not seen:
        raise ParserPackageError(f"missing top-level family {family!r} in {path}")


def iter_selected_families(path: Path, families: Iterable[str]) -> Iterator[tuple[str, Any]]:
    """Yield ``(family, value)`` records for several families in one file pass."""

    requested = frozenset(families)
    seen: set[str] = set()
    for event in stream_top_level(path, requested):
        if event.kind in {"start_array", "value"}:
            seen.add(event.family)
        if event.kind in {"item", "value"}:
            yield event.family, event.value
    missing = requested - seen
    if missing:
        missing_text = ", ".join(sorted(missing, key=lambda value: value.encode("utf-8")))
        raise ParserPackageError(f"missing top-level families in {path}: {missing_text}")


def iter_extension_payloads(path: Path) -> Iterator[dict[str, Any]]:
    """Yield Java-extension wrappers one by one from the declared wrapper file."""

    for value in iter_json_items(path, "extensions"):
        if not isinstance(value, MutableMapping):
            raise ParserPackageError(f"extension wrapper item is not an object in {path}")
        yield dict(value)


def iter_extension_family_items(path: Path, family: str) -> Iterator[Any]:
    """Stream one nested Java-extension array without materializing its payload wrapper.

    The export is schema- and duplicate-key-validated during custody.  This
    targeted replay keeps large families such as ``declarations`` bounded to
    one item at a time for Adapter indexing.
    """

    prefix = f"extensions.item.payload.{family}.item"
    try:
        with path.open("rb") as handle:
            yield from ijson.items(handle, prefix, use_float=True)
    except (JSONError, OSError, UnicodeError, ValueError) as exc:
        raise ParserPackageError(f"cannot stream Java extension family {family!r} in {path}: {exc}") from exc
