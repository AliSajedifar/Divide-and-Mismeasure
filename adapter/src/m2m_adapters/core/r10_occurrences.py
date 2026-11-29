"""Pinned r10 annotation-occurrence contract, independent of Adapter treatments.

Origin: Parser 4237f8b8a9e66555856f71f6597d8d8da07df40a,
JavaAnnotationOccurrenceJsonValidator and JavaAnnotationOccurrenceExtension.
The upstream payload schema is unchanged. Its two object placeholders are
composed with Schema 2.1's shared AnnotationValueRecord/ResolutionResult types.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from .contracts import PROFILE_ID, ParserPackageError, SubjectContract
from .neutral_families import _NeutralFamilyCatalog
from .streaming import iter_json_items

NAMESPACE = "org.mono2micro.java.annotationoccurrences"
STATIC_NAMESPACE = "org.mono2micro.java.staticsemantics"
SCHEMA_VERSION = "java-annotation-occurrence-extension-v1"
SCHEMA_FILE = "java-annotation-occurrence-extension-v1.schema.json"
SCHEMA_SHA256 = "b9fedb67d6e213f69c2e2d014b13cd63817c48b7e10a738c56538cba3e748ea4"
CONTRACT = "m2m-r10-annotation-occurrence-validation-v1"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ParserPackageError("r10 annotation occurrences: " + message)


def _decode(raw: bytes, encoding: str) -> str:
    try:
        return raw.decode(encoding)
    except (UnicodeError, LookupError) as error:
        raise ParserPackageError("r10 annotation occurrence source encoding/boundary is invalid") from error


def composed_schema(base: Mapping[str, Any], annotation: Mapping[str, Any]) -> dict[str, Any]:
    """Close only the producer's shared nested types; retain both strict roots."""
    result = deepcopy(dict(annotation))

    def renamed(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                k: (v.replace("#/$defs/", "#/$defs/base_") if k == "$ref" else renamed(v)) for k, v in value.items()
            }
        if isinstance(value, list):
            return [renamed(v) for v in value]
        return value

    for key, value in base.get("$defs", {}).items():
        result["$defs"]["base_" + key] = renamed(value)
    result["$defs"]["resolution"] = {"$ref": "#/$defs/base_resolution"}
    result["$defs"]["annotation_value"] = {"$ref": "#/$defs/base_annotation_value"}
    return result


def identity(ingredients: Mapping[str, str]) -> tuple[str, str]:
    key = "m2m-id-v1|kind=9:extension" + "".join(
        f"|{name}={len(value.encode('utf8'))}:{value}" for name, value in sorted(ingredients.items())
    )
    return "extension:" + hashlib.sha256(("identity-scheme=m2m-id-v1\n" + key).encode()).hexdigest(), key


def _value_count(value: Mapping[str, Any]) -> int:
    if value["kind"] == "ARRAY":
        return 1 + sum(_value_count(v) for v in value["elements"])
    if value["kind"] == "NESTED_ANNOTATION":
        return 1 + _application_count(value["member_values"])
    return 1


def _application_count(values: list[dict[str, Any]]) -> int:
    return sum(1 + _value_count(v["normalized_value"]) for v in values if v.get("origin") == "EXPLICIT")


def _flat_target(value: Mapping[str, Any]) -> str | None:
    tag = value["reference_kind"]
    if tag == "LOCAL":
        return str(value["stable_id"])
    if tag == "EXTERNAL":
        return f"{value['external_id']}|{value['descriptor']}|origin={value['origin']}"
    if tag == "PROJECT_EXCLUDED":
        return f"{value['stable_id']}|{value['descriptor']}|scope_root={value['scope_root_id']}"
    return value.get("descriptor")


def _module_visibility(units: list[dict[str, Any]]) -> dict[str, set[str]]:
    aliases: dict[str, str] = {}
    direct: dict[str, set[str]] = {u["id"]: set() for u in units}
    for unit in units:
        for alias in (unit["id"], unit["module_path"]):
            require(alias not in aliases or aliases[alias] == unit["id"], "ambiguous module alias")
            aliases[alias] = unit["id"]
    for unit in units:
        for edge in unit["dependency_edges"]:
            parts = [part.strip() for part in edge.split("->")]
            require(len(parts) in (1, 2) and all(part in aliases for part in parts), "unknown module dependency")
            source = unit["id"] if len(parts) == 1 else aliases[parts[0]]
            direct[source].add(aliases[parts[-1]])
    reachable = {}
    for module in direct:
        seen: set[str] = set()
        pending = [module]
        while pending:
            item = pending.pop()
            if item not in seen:
                seen.add(item)
                pending.extend(direct[item])
        reachable[module] = seen
    return reachable


def validate_occurrences(contract: SubjectContract) -> dict[str, Any]:
    """Replay source-supported relationships from original bytes in each intake.

    Reuse the existing private neutral spool for source text and wrappers. Only
    compact identities/scope metadata remain resident; no writer verdict is read.
    """
    analysis = next(iter_json_items(contract.canonical_path, "analysis"))
    if PROFILE_ID not in analysis.get("active_profiles", []):
        # Historical/synthetic inactive profiles may not claim this extension.
        require(
            not any(w.get("namespace") == NAMESPACE for w in iter_json_items(contract.extension_path, "extensions")),
            "inactive profile has occurrence payloads",
        )
        return {"status": "NOT_APPLICABLE", "reason": "PROFILE_INACTIVE"}
    catalog = _NeutralFamilyCatalog(contract, frozenset({"source_files", "extensions"}), CONTRACT, {}, indexed=True)
    try:
        sources = catalog.sequence("source_files")
        wrappers = catalog.sequence("extensions")
        files: dict[str, dict[str, Any]] = {
            v["id"]: {k: v.get(k) for k in ("id", "inclusion_state", "source_root_id", "parse_status")} | {"ordinal": i}
            for i, v in enumerate(sources)
        }
        roots = {r["id"]: r for r in iter_json_items(contract.canonical_path, "source_roots")}
        entities: dict[str, dict[str, Any]] = {
            r["id"]: {k: r.get(k) for k in ("file_id", "kind", "inclusion_state", "owner_id", "name")}
            for r in iter_json_items(contract.canonical_path, "entities")
        }
        declarations = {key: (value["file_id"], value["kind"]) for key, value in entities.items()}
        diagnostics = {r["diagnostic_id"] for r in iter_json_items(contract.canonical_path, "diagnostics")}
        scope: dict[tuple[str, str], list[str]] = {}
        for r in iter_json_items(contract.canonical_path, "scope_decisions"):
            scope.setdefault((r["subject_kind"], r["subject_id"]), []).append(r["inclusion_state"])
        reachable = _module_visibility(list(iter_json_items(contract.canonical_path, "build_units")))
        ownership = {}
        for key, file in files.items():
            require(file["source_root_id"] in roots, "source root is absent")
            ownership[key] = roots[file["source_root_id"]]["build_unit_id"]
            require(ownership[key] in reachable, "source module is absent")
        annotations = {}
        positions: dict[str, int] = {}
        base_counts: Counter[str] = Counter()
        for r in iter_json_items(contract.canonical_path, "annotation_facts"):
            base_counts[r["file_id"]] += _application_count(r["member_values"])
        for i, wrapper in enumerate(wrappers):
            payload = wrapper["payload"]
            file_id = payload["source_file_id"]
            if wrapper["namespace"] == NAMESPACE:
                require(file_id not in positions, "duplicate source occurrence payload")
                positions[file_id] = i
            elif wrapper["namespace"] == STATIC_NAMESPACE:
                for r in payload["declarations"]:
                    require(r["id"] not in declarations, "non-unique occurrence declaration")
                    declarations[r["id"]] = (file_id, r["kind"])
                for r in payload["annotation_targets"]:
                    require(r["id"] not in annotations, "non-unique static annotation")
                    annotations[r["id"]] = (file_id, r)
        parsed = {key for key, value in files.items() if value["parse_status"] != "NOT_ATTEMPTED"}
        require(set(positions) == parsed, "parsed source occurrence coverage differs")
        counts: Counter[str] = Counter()
        for file_id, ordinal in positions.items():
            wrapper = wrappers[ordinal]
            payload = wrapper["payload"]
            file = sources[files[file_id]["ordinal"]]
            source = file["canonical_utf8_text"].encode("utf8")
            try:
                original = base64.b64decode(file["original_content_base64"], validate=True)
            except ValueError as error:
                raise ParserPackageError("r10 annotation occurrence original source base64 is invalid") from error
            require(
                len(original) == file["original_byte_length"]
                and hashlib.sha256(original).hexdigest() == file["original_hash"],
                "original source bytes differ",
            )
            require(len(source) == file["canonical_utf8_length"], "canonical source length differs")
            require(
                wrapper.get("provenance") == "INDEPENDENT_JDT_SOURCE_OCCURRENCE_ASSURANCE", "wrapper provenance differs"
            )
            require(
                wrapper["id"]
                == identity({"analysis": payload["base_analysis_id"], "file": file_id, "schema": SCHEMA_VERSION})[0],
                "wrapper identity differs",
            )

            def declaration(identifier: str, kind: str | None = None, file_id: str = file_id) -> None:
                require(
                    identifier in declarations and declarations[identifier][0] == file_id,
                    "occurrence declaration absent or outside source: " + identifier,
                )
                require(kind is None or declarations[identifier][1] == kind, "occurrence declaration kind differs")

            def span(
                value: Mapping[str, Any],
                text: str,
                file_id: str = file_id,
                source: bytes = source,
                original: bytes = original,
                encoding: str = file["encoding"],
            ) -> None:
                a, b = value["start_utf8_byte"], value["end_utf8_byte"]
                require(
                    value["file_id"] == file_id and 0 <= a <= b <= len(source), "occurrence span/source binding differs"
                )
                require(_decode(source[a:b], "utf8") == text, "occurrence source slice differs")
                oa, ob = value["start_original_byte"], value["end_original_byte"]
                require(0 <= oa <= ob <= len(original), "original occurrence span bounds differ")
                require(_decode(original[oa:ob], encoding) == text, "original occurrence slice differs")

            def reference(value: Mapping[str, Any] | None, kind: str | None, file_id: str = file_id) -> None:
                if value is None:
                    return
                tag = value["reference_kind"]
                if tag == "LOCAL":
                    target = entities.get(value["stable_id"])
                    require(target is not None, "local occurrence endpoint absent")
                    assert target is not None
                    require(kind is None or target["kind"] == kind, "local occurrence endpoint kind differs")
                    target_file = files.get(target["file_id"])
                    require(target_file is not None, "local occurrence source absent")
                    assert target_file is not None
                    root_id = target_file["source_root_id"]
                    require(
                        target["inclusion_state"]
                        == target_file["inclusion_state"]
                        == roots[root_id]["inclusion_state"]
                        == "INCLUDED",
                        "local occurrence endpoint excluded",
                    )
                    require(
                        scope.get(("SOURCE_FILE", target["file_id"])) == ["INCLUDED"]
                        and scope.get(("SOURCE_ROOT", root_id)) == ["INCLUDED"],
                        "local occurrence scope evidence differs",
                    )
                    require(
                        ownership[target["file_id"]] in reachable[ownership[file_id]],
                        "local occurrence endpoint invisible",
                    )
                elif tag == "PROJECT_EXCLUDED":
                    root_id = value["scope_root_id"]
                    require(
                        value["stable_id"] not in entities
                        and root_id in roots
                        and roots[root_id]["inclusion_state"] == "EXCLUDED"
                        and "EXCLUDED" in scope.get(("SOURCE_ROOT", root_id), []),
                        "project-excluded occurrence evidence differs",
                    )
                elif tag == "EXTERNAL":
                    require(value["external_id"] not in entities, "external occurrence collides with entity")
                    origin = value["origin"]
                    require(
                        (origin == "java.base" or re.fullmatch(r".+@sha256:[0-9a-f]{64}", origin) is not None)
                        and re.fullmatch(r"jdt-source-binding@sha256:[0-9a-f]{64}", origin) is None,
                        "external occurrence origin is not publishable",
                    )
                elif tag == "CANDIDATES":
                    for child in value["values"]:
                        reference(child, kind)

            def resolution(value: Mapping[str, Any], kind: str | None) -> None:
                reference(value.get("target"), kind)
                reference(value.get("declaring_type_reference"), "TYPE")
                reference(value.get("receiver_type_reference"), "TYPE")
                for child in value["candidates"]:
                    reference(child, kind)
                require(set(value["diagnostic_ids"]) <= diagnostics, "occurrence diagnostic absent")

            def normalized(value: Mapping[str, Any]) -> None:
                kind = value["kind"]
                for key, target_kind in (
                    ("enum_type", "TYPE"),
                    ("type_reference", "TYPE"),
                    ("annotation_type", "TYPE"),
                    ("constant_reference", "FIELD"),
                ):
                    if key in value:
                        reference(value[key], target_kind)
                if kind == "ARRAY":
                    for child in value["elements"]:
                        normalized(child)
                elif kind == "NESTED_ANNOTATION":
                    for child in value["member_values"]:
                        annotation_value(child)
                elif kind == "CONSTANT":
                    normalized(value["value"])

            def annotation_value(value: Mapping[str, Any]) -> None:
                norm = value["normalized_value"]
                resolution(
                    value["resolution"],
                    {"CONSTANT": "FIELD", "CLASS_LITERAL": "TYPE", "NESTED_ANNOTATION": "TYPE"}.get(norm["kind"]),
                )
                normalized(norm)
                target = value["resolution"].get("target")
                expected = next(
                    (
                        norm[key]
                        for key in ("type_reference", "constant_reference", "annotation_type", "enum_type")
                        if key in norm
                    ),
                    None,
                )
                if target and expected:
                    equal = target == expected
                    if norm["kind"] == "ENUM_CONSTANT" and not equal:
                        if target["reference_kind"] == expected["reference_kind"] == "LOCAL":
                            entity = entities.get(target["stable_id"], {})
                            equal = (
                                entity.get("kind") == "FIELD"
                                and entity.get("owner_id") == expected["stable_id"]
                                and entity.get("name") == norm["constant_name"]
                            )
                        elif target["reference_kind"] == expected["reference_kind"] and target["reference_kind"] in {
                            "EXTERNAL",
                            "PROJECT_EXCLUDED",
                        }:
                            binding = "origin" if target["reference_kind"] == "EXTERNAL" else "scope_root_id"
                            equal = (
                                target.get(binding) == expected.get(binding)
                                and target.get("descriptor")
                                == expected.get("descriptor", "") + "." + norm["constant_name"]
                            )
                    require(equal, "annotation normalized/resolution references differ")

            applications: Counter[str] = Counter()
            expected_terminals = base_counts[file_id]
            for fact in payload["application_values"]:
                declaration(fact["target_id"], fact["target_kind"])
                annotation_id = fact["annotation_target_fact_id"]
                require(
                    annotation_id in annotations and annotations[annotation_id][0] == file_id,
                    "occurrence annotation reference absent",
                )
                flat = annotations[annotation_id][1]
                require(
                    all(
                        fact[key] == flat[key]
                        for key in ("target_id", "target_kind", "annotation_type", "span", "exact_source_slice")
                    ),
                    "static annotation projection differs",
                )
                resolution(fact["type_resolution"], "TYPE")
                require(
                    fact["type_resolution"]["status"] == flat["resolution_status"],
                    "static annotation resolution status differs",
                )
                target = fact["type_resolution"].get("target")
                candidates = fact["type_resolution"]["candidates"]
                expected_target = (
                    _flat_target(target)
                    if target
                    else "|".join(sorted(_flat_target(c) or "" for c in candidates))
                    if candidates
                    else None
                )
                require(flat.get("resolved_target") == expected_target, "static annotation resolution target differs")
                span(fact["span"], fact["exact_source_slice"])
                require(
                    (fact["id"], fact["semantic_key"])
                    == identity({"annotation-target-fact": annotation_id, "extension": SCHEMA_VERSION}),
                    "application identity differs",
                )
                for value in fact["member_values"]:
                    annotation_value(value)
                applications[annotation_id] += 1
                expected_terminals += _application_count(fact["member_values"])
            require(
                set(applications) == {key for key, (source_id, _) in annotations.items() if source_id == file_id}
                and all(v == 1 for v in applications.values()),
                "static annotation application coverage differs",
            )
            for fact in payload["default_values"]:
                declaration(fact["declaration_id"])
                annotation_value(fact["value"])
                for key, text_key in (
                    ("member_name_span", "exact_member_name"),
                    ("value_span", "exact_value_slice"),
                    ("declaration_span", "exact_declaration_slice"),
                ):
                    span(fact[key], fact[text_key])
                value_span = fact["value_span"]
                require(
                    (fact["id"], fact["semantic_key"])
                    == identity(
                        {
                            "declaration": fact["declaration_id"],
                            "extension": SCHEMA_VERSION,
                            "member": fact["member_name"],
                            "span": f"{value_span['start_utf8_byte']}:{value_span['end_utf8_byte']}",
                        }
                    ),
                    "default identity differs",
                )
                expected_terminals += 1 + _value_count(fact["value"]["normalized_value"])
            terminals: set[str] = set()
            for fact in payload["occurrence_terminals"]:
                declaration(fact["target_id"])
                if "span" in fact:
                    span(fact["span"], fact["exact_source_slice"])
                key = json.dumps(fact, sort_keys=True)
                require(key not in terminals, "duplicate occurrence terminal")
                terminals.add(key)
            require(expected_terminals == len(terminals), "occurrence terminal projection does not close")
            assurance = payload["assurance"]
            require(
                assurance["census_occurrences"] == assurance["terminal_occurrences"],
                "occurrence assurance does not close",
            )
            counts.update(
                {key: len(payload[key]) for key in ("application_values", "default_values", "occurrence_terminals")}
            )
        catalog.check_current()
        return {
            "status": "PASS",
            "contract": CONTRACT,
            "source_count": len(positions),
            "counts": dict(counts),
            "source": "PINNED_PRODUCER_JSON_VALIDATOR; NO_JAVA_REPARSE",
        }
    finally:
        catalog.close()
