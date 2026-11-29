from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.contracts import AdapterResult, EntityRecord, NativeShapeError, ParserPackageError, Terminal
from ..core.profile import SCIENTIFIC_PROFILE_ID, SOURCE_TRANSFORMATION_CONTRACT
from ..core.serialization import write_json
from .base import BaseAdapter, SubjectIndexLike, loss_entry, mapping_entry, operation


def _remove_native_package_lines_v1(text: str) -> tuple[str, int]:
    """Preserve the archived V1 ``line.startswith('package')`` behavior."""

    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    removed = 0
    for line in lines:
        if line.startswith("package"):
            removed += 1
        else:
            kept.append(line)
    return "".join(kept), removed


# Backward-compatible internal name used by the archived V1 tests and evidence.
_remove_native_package_lines = _remove_native_package_lines_v1


_INDENTED_PACKAGE_DECLARATION = re.compile(
    r"^[\t ]+package[\t ]+[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*[\t ]*;[\t ]*(?://.*)?$"
)

_PACKAGE_DECLARATION_V2 = re.compile(
    r"^[\t ]*package[\t ]+"
    r"(?P<qualified_name>[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)*)"
    r"[\t ]*;[\t ]*(?://[^\r\n]*)?(?:\r\n|\n|\r)?$"
)
_JAVA_RESERVED_IDENTIFIERS = frozenset(
    {
        "abstract",
        "assert",
        "boolean",
        "break",
        "byte",
        "case",
        "catch",
        "char",
        "class",
        "const",
        "continue",
        "default",
        "do",
        "double",
        "else",
        "enum",
        "extends",
        "false",
        "final",
        "finally",
        "float",
        "for",
        "goto",
        "if",
        "implements",
        "import",
        "instanceof",
        "int",
        "interface",
        "long",
        "native",
        "new",
        "null",
        "package",
        "private",
        "protected",
        "public",
        "return",
        "short",
        "static",
        "strictfp",
        "super",
        "switch",
        "synchronized",
        "this",
        "throw",
        "throws",
        "transient",
        "true",
        "try",
        "void",
        "volatile",
        "while",
        "_",
    }
)
_PACKAGE_DECLARATION_RULE_VERSION = "MO2OM_PACKAGE_DECLARATION_REMOVAL_V2"
_PACKAGE_DECLARATION_REMOVAL_REASON = "MATCHED_QUALIFIED_PACKAGE_DECLARATION_OUTSIDE_COMMENT_OR_LITERAL"
_LEX_NORMAL = "NORMAL"
_LEX_BLOCK_COMMENT = "BLOCK_COMMENT"
_LEX_TEXT_BLOCK = "TEXT_BLOCK"


def _java_lines(text: str) -> list[str]:
    """Keep Java CRLF/CR/LF terminators; other Unicode separators are source text."""
    return [match.group(0) for match in re.finditer(r"[^\r\n]*(?:\r\n|\r|\n|$)", text) if match.group(0)]


@dataclass(frozen=True)
class _RemovedPackageDeclaration:
    original_line_number: int
    input_start_utf8_byte: int
    input_end_utf8_byte: int
    original_line_utf8_byte_count: int
    original_line_utf8_sha256: str


def _persistent_lexical_state_after_line(line: str, initial_state: str) -> str:
    """Track only Java lexical constructs that can continue onto another line.

    This is deliberately not a Java parser. Ordinary strings and character
    literals are handled only so comment/text-block delimiters inside them do
    not affect the persistent block-comment or text-block state.
    """

    state = initial_state
    in_string = False
    in_character = False
    index = 0
    while index < len(line):
        if state == _LEX_BLOCK_COMMENT:
            if line.startswith("*/", index):
                state = _LEX_NORMAL
                index += 2
            else:
                index += 1
            continue
        if state == _LEX_TEXT_BLOCK:
            if line.startswith('"""', index):
                state = _LEX_NORMAL
                index += 3
            else:
                index += 1
            continue

        character = line[index]
        if in_string:
            if character == "\\":
                index += 2
            else:
                if character == '"':
                    in_string = False
                index += 1
            continue
        if in_character:
            if character == "\\":
                index += 2
            else:
                if character == "'":
                    in_character = False
                index += 1
            continue

        if line.startswith("//", index):
            break
        if line.startswith("/*", index):
            state = _LEX_BLOCK_COMMENT
            index += 2
            continue
        if line.startswith('"""', index):
            state = _LEX_TEXT_BLOCK
            index += 3
            continue
        if character == '"':
            in_string = True
        elif character == "'":
            in_character = True
        index += 1
    return state


def _remove_native_package_lines_v2(
    text: str,
) -> tuple[str, list[_RemovedPackageDeclaration]]:
    """Remove only lexically isolated, syntactically shaped package lines."""

    kept: list[str] = []
    removed: list[_RemovedPackageDeclaration] = []
    state = _LEX_NORMAL
    input_cursor = 0
    for line_number, line in enumerate(_java_lines(text), start=1):
        declaration = _PACKAGE_DECLARATION_V2.fullmatch(line) if state == _LEX_NORMAL else None
        qualified_name = declaration.group("qualified_name") if declaration is not None else ""
        remove = declaration is not None and all(
            component not in _JAVA_RESERVED_IDENTIFIERS for component in qualified_name.split(".")
        )
        next_state = _persistent_lexical_state_after_line(line, state)
        if remove:
            original_bytes = line.encode("utf-8")
            removed.append(
                _RemovedPackageDeclaration(
                    original_line_number=line_number,
                    input_start_utf8_byte=input_cursor,
                    input_end_utf8_byte=input_cursor + len(original_bytes),
                    original_line_utf8_byte_count=len(original_bytes),
                    original_line_utf8_sha256=hashlib.sha256(original_bytes).hexdigest(),
                )
            )
        else:
            kept.append(line)
        input_cursor += len(line.encode("utf-8"))
        state = next_state
    return "".join(kept), removed


class RetainedIndentedPackageDeclarationError(NativeShapeError):
    code = "MO2OM_RETAINED_INDENTED_PACKAGE_DECLARATION"


def _retained_indented_package_lines(text: str) -> list[int]:
    return [
        line_number
        for line_number, line in enumerate(text.splitlines(), start=1)
        if _INDENTED_PACKAGE_DECLARATION.fullmatch(line)
    ]


def _native_loader_admits(detail: dict[str, Any], extension_modifiers: tuple[str, ...] = ()) -> bool:
    """Mirror pinned ``ClassOrInterfaceDeclaration && !isInnerClass()``.

    A bounded JavaParser probe admits top-level class/interfaces, explicit
    static member classes, member interfaces, and local classes. It excludes
    non-static member classes and every non-class/interface declaration.
    """

    declaration_kind = detail.get("declaration_kind")
    nesting_kind = detail.get("nesting_kind")
    raw_modifiers = detail.get("modifiers", [])
    modifiers = {
        str(modifier).casefold()
        for modifier in [*(raw_modifiers if isinstance(raw_modifiers, list) else []), *extension_modifiers]
    }
    if declaration_kind not in {"CLASS", "INTERFACE"}:
        return False
    if nesting_kind == "TOP_LEVEL":
        return True
    if declaration_kind == "INTERFACE" and nesting_kind == "MEMBER":
        return True
    if declaration_kind == "CLASS" and nesting_kind == "LOCAL":
        return True
    return declaration_kind == "CLASS" and nesting_kind == "MEMBER" and "static" in modifiers


def _extension_type_modifiers(index: SubjectIndexLike) -> dict[str, tuple[str, ...]]:
    iterator = getattr(index, "iter_extension_family", None)
    if not callable(iterator):
        return {}
    by_entity: dict[str, tuple[str, ...]] = {}
    for row in iterator("declarations"):
        if not isinstance(row, dict) or row.get("kind") != "TYPE_DETAIL":
            continue
        entity_id = row.get("base_entity_id")
        modifiers = row.get("modifiers")
        if not isinstance(entity_id, str) or not isinstance(modifiers, list):
            continue
        by_entity[entity_id] = tuple(str(modifier) for modifier in modifiers)
    return by_entity


class Mo2oMAdapter(BaseAdapter):
    def adapt(self, index: SubjectIndexLike, staging: Path, config: dict[str, Any]) -> AdapterResult:
        staging.mkdir(parents=True, exist_ok=True)
        subject_id = index.contract.subject_id
        type_kind = {str(row["entity_id"]): row for row in index.iter_family("java_types")}
        extension_modifiers = _extension_type_modifiers(index)
        parser_types = list(index.types())
        raw_entities = list(index.iter_family("entities"))
        entity_pointers = (
            {str(raw.get("id")): f"/entities/{ordinal}" for ordinal, raw in enumerate(raw_entities)}
            if raw_entities
            else {row.canonical_id: f"/entities/{ordinal}" for ordinal, row in enumerate(parser_types)}
        )
        type_pointers = {
            str(raw.get("entity_id")): f"/java_types/{ordinal}"
            for ordinal, raw in enumerate(index.iter_family("java_types"))
        }
        extension_pointers: dict[str, list[dict[str, Any]]] = defaultdict(list)
        payload_iterator = getattr(index, "iter_extension_payloads", None)
        if callable(payload_iterator):
            for wrapper_ordinal, wrapper in enumerate(payload_iterator()):
                for declaration_ordinal, raw in enumerate(wrapper.get("payload", {}).get("declarations", [])):
                    if raw.get("kind") == "TYPE_DETAIL" and isinstance(raw.get("base_entity_id"), str):
                        extension_pointers[raw["base_entity_id"]].append(
                            {
                                "parser_fact_id": raw.get("id"),
                                "source_pointer": f"/extensions/{wrapper_ordinal}/payload/declarations/{declaration_ordinal}",
                                "role": "NATIVE_DECLARATION_MODIFIER_EVIDENCE",
                                "modifiers": raw.get("modifiers", []),
                            }
                        )
        raw_sources = list(index.iter_family("source_files"))
        source_pointer_rows = raw_sources or list(index.source_files(include_content=False))
        source_pointers = {
            str(raw["id"]): f"/source_files/{ordinal}" for ordinal, raw in enumerate(source_pointer_rows)
        }
        entities = [
            row
            for row in parser_types
            if _native_loader_admits(
                type_kind.get(row.canonical_id, {}),
                extension_modifiers.get(row.canonical_id, ()),
            )
        ]
        entities.sort(
            key=lambda row: (
                row.path.encode("utf-8"),
                row.start_utf8_byte,
                row.semantic_key.encode("utf-8"),
                row.canonical_id,
            )
        )
        groups: dict[str, list[EntityRecord]] = defaultdict(list)
        for entity in entities:
            groups[entity.simple_name].append(entity)
        collisions = {alias: rows for alias, rows in groups.items() if len(rows) > 1}

        source_iterator = getattr(index, "iter_source_file_contents", None)
        if callable(source_iterator):
            ordered_sources = source_iterator(content="canonical_utf8", staging_root=staging)
        else:
            fallback_files = list(index.source_files(include_content=True))
            fallback_files.sort(key=lambda row: str(row["path"]).encode("utf-8"))
            ordered_sources = ((row, str(row["canonical_utf8_text"]).encode("utf-8")) for row in fallback_files)
        evidence_files: list[dict[str, Any]] = []
        mappings: list[dict[str, Any]] = []
        source_order: list[str] = []
        inserted_separator_gaps: list[dict[str, int]] = []
        output_cursor = 0
        removed_package_line_count = 0
        affected_source_file_count = 0
        with (staging / "OneFileSource.java").open("xb") as combined:
            for ordinal, (row, canonical_bytes) in enumerate(ordered_sources):
                canonical_text = canonical_bytes.decode("utf-8")
                transformed, removed = _remove_native_package_lines_v2(canonical_text)
                removed_package_line_count += len(removed)
                affected_source_file_count += int(bool(removed))
                transformed_bytes = transformed.encode("utf-8")
                contribution_sha256 = hashlib.sha256(transformed_bytes).hexdigest()
                parser_file_id = str(row["id"])
                safe_relative_path = str(row["path"])
                if parser_file_id not in source_pointers:
                    raise ParserPackageError(f"Mo2oM source file is absent from raw source_files: {parser_file_id}")
                source_pointer = source_pointers[parser_file_id]
                separator_range: dict[str, int] | None = None
                if ordinal:
                    gap_start = output_cursor
                    combined.write(b"\n")
                    output_cursor += 1
                    inserted_separator_gaps.append(
                        {
                            "before_file_ordinal": ordinal,
                            "output_start_utf8_byte": gap_start,
                            "output_end_utf8_byte": output_cursor,
                        }
                    )
                    separator_range = {
                        "start_utf8_byte": gap_start,
                        "end_utf8_byte": output_cursor,
                    }
                output_start = output_cursor
                combined.write(transformed_bytes)
                output_cursor += len(transformed_bytes)
                output_end = output_cursor
                source_order.append(safe_relative_path)
                evidence_files.append(
                    {
                        "ordinal": ordinal,
                        "parser_file_id": parser_file_id,
                        "safe_relative_path": safe_relative_path,
                        "source_pointer": source_pointer,
                        "input_utf8_byte_count": len(canonical_bytes),
                        "input_utf8_sha256": hashlib.sha256(canonical_bytes).hexdigest(),
                        "output_utf8_byte_count": len(transformed_bytes),
                        "output_range": {
                            "start_utf8_byte": output_start,
                            "end_utf8_byte": output_end,
                        },
                        "separator_output_range": separator_range,
                        "resulting_contribution_sha256": contribution_sha256,
                        "removed_lines": [
                            {
                                "parser_file_id": parser_file_id,
                                "safe_relative_path": safe_relative_path,
                                "original_line_number": item.original_line_number,
                                "input_range": {
                                    "start_utf8_byte": item.input_start_utf8_byte,
                                    "end_utf8_byte": item.input_end_utf8_byte,
                                },
                                "original_line_utf8_byte_count": item.original_line_utf8_byte_count,
                                "original_line_utf8_sha256": item.original_line_utf8_sha256,
                                "transformation_rule_version": _PACKAGE_DECLARATION_RULE_VERSION,
                                "reason": _PACKAGE_DECLARATION_REMOVAL_REASON,
                                "resulting_contribution_sha256": contribution_sha256,
                            }
                            for item in removed
                        ],
                    }
                )
                mappings.append(
                    mapping_entry(
                        [str(row["id"])],
                        [str(row["id"])],
                        "OneFileSource.java",
                        f"file-contribution:{ordinal}",
                        canonical_kinds=["FILE"],
                        roles=["SOURCE_FILE_CONTRIBUTION"],
                        transformation_ids=["MO2OM-SOURCE-001"],
                        source_pointer=f"{source_pointer}/canonical_utf8_text",
                        semantic_keys=[str(row["semantic_key"])] if row.get("semantic_key") else [],
                        contributors=[
                            {
                                "canonical_id": parser_file_id,
                                "entity_kind": "FILE",
                                "path": safe_relative_path,
                                "semantic_key": row.get("semantic_key"),
                                "source_pointer": source_pointer,
                                "role": "GOVERNED_SOURCE_BYTE_CONTRIBUTION",
                                "contributor_ordinal": 0,
                                "source_file_ordinal": ordinal,
                                "output_start_utf8_byte": output_start,
                                "output_end_utf8_byte": output_end,
                                "range_semantics": "HALF_OPEN_UTF8_BYTES",
                            }
                        ],
                        parser_family="source_files",
                        source_files=[safe_relative_path],
                        output_ordinal=ordinal,
                        output_identity=parser_file_id,
                        content_sha256=hashlib.sha256(canonical_bytes).hexdigest(),
                        source_slice_sha256=contribution_sha256,
                        content_utf8_byte_count=len(canonical_bytes),
                    )
                )
        final_combined_source_sha256 = hashlib.sha256((staging / "OneFileSource.java").read_bytes()).hexdigest()
        for record in evidence_files:
            record["final_combined_source_sha256"] = final_combined_source_sha256
        source_evidence = {
            "schema_version": SOURCE_TRANSFORMATION_CONTRACT,
            "scientific_profile_id": SCIENTIFIC_PROFILE_ID,
            "subject_id": subject_id,
            "source_order": source_order,
            "transformation_rule_version": _PACKAGE_DECLARATION_RULE_VERSION,
            "rule": (
                "remove only a complete qualified Java package declaration line whose first token after optional "
                "horizontal whitespace is exactly 'package', whose semicolon is followed only by whitespace or a "
                "line comment, and which is outside comments and literals"
            ),
            "canonical_utf8_source": True,
            "separator": "LF",
            "separator_policy": "EXACTLY_ONE_INSERTED_LF_BETWEEN_CONTRIBUTIONS",
            "inserted_separator_count": max(0, len(source_order) - 1),
            "inserted_separator_gaps": inserted_separator_gaps,
            "output_utf8_byte_count": output_cursor,
            "final_combined_source_sha256": final_combined_source_sha256,
            "files": evidence_files,
        }
        write_json(staging / "source-transformation-evidence.json", source_evidence)
        collision_rows = [
            {
                "native_alias": alias,
                "canonical_ids": [row.canonical_id for row in rows],
                "source_paths": [row.path for row in rows],
                "expected_exposure": "NATIVE_SIMPLE_NAME_OVERWRITE_OR_AMBIGUITY",
            }
            for alias, rows in sorted(collisions.items(), key=lambda item: item[0].encode("utf-8"))
        ]
        affected = sum(len(rows) for rows in collisions.values())
        ledger = {
            "schema_version": "m2m-native-alias-collision-ledger-v1",
            "subject_id": subject_id,
            "source_order": source_order,
            "collisions": collision_rows,
            "affected_entity_count": affected,
            "potentially_dropped_entity_count": sum(len(rows) - 1 for rows in collisions.values()),
        }
        write_json(staging / "native-alias-collision-ledger.json", ledger)
        collision_ids = {row.canonical_id for rows in collisions.values() for row in rows}
        for ordinal, row in enumerate(entities):
            mappings.append(
                mapping_entry(
                    [row.canonical_id],
                    [row.canonical_id],
                    "OneFileSource.java",
                    f"native-alias:{row.simple_name}",
                    "COLLISION" if row.canonical_id in collision_ids else "PARTIAL",
                    spans=[row.span],
                    canonical_kinds=["TYPE"],
                    roles=["NATIVE_SIMPLE_NAME_ENTITY"],
                    transformation_ids=["MO2OM-COLLISION-001"],
                    source_pointer=entity_pointers[row.canonical_id],
                    semantic_keys=[row.semantic_key],
                    parser_family="entities/java_types/declarations",
                    source_files=[row.path],
                    output_identity=row.canonical_id,
                    contributors=[
                        {
                            "canonical_id": row.canonical_id,
                            "entity_kind": "TYPE",
                            "semantic_key": row.semantic_key,
                            "source_pointer": entity_pointers[row.canonical_id],
                            "span": row.span,
                            "path": row.path,
                            "role": "NATIVE_DECLARATION_ADMITTED",
                            "adapter_candidate_ordinal": ordinal,
                            "native_record_ordinal": None,
                            "native_alias": row.simple_name,
                            "declaration_kind": type_kind.get(row.canonical_id, {}).get("declaration_kind"),
                            "nesting_kind": type_kind.get(row.canonical_id, {}).get("nesting_kind"),
                        },
                        {
                            "canonical_id": row.canonical_id,
                            "source_pointer": type_pointers.get(row.canonical_id),
                            "role": "NATIVE_DECLARATION_KIND_EVIDENCE",
                        },
                        *extension_pointers.get(row.canonical_id, []),
                    ],
                )
            )
        admitted_ids = {row.canonical_id for row in entities}
        omitted_entities = [row for row in parser_types if row.canonical_id not in admitted_ids]
        for row in omitted_entities:
            mappings.append(
                mapping_entry(
                    [row.canonical_id],
                    [row.canonical_id],
                    "OneFileSource.java",
                    "OMITTED_NATIVE_DECLARATION_KIND",
                    "OMITTED",
                    spans=[row.span],
                    canonical_kinds=["TYPE"],
                    roles=["OMITTED_DECLARATION_KIND"],
                    transformation_ids=["MO2OM-COLLISION-001"],
                    source_pointer=entity_pointers[row.canonical_id],
                    semantic_keys=[row.semantic_key],
                    parser_family="entities/java_types/declarations",
                    source_files=[row.path],
                    output_identity=row.canonical_id,
                    candidate_denominator=len(parser_types),
                    omission_reason="PINNED_CLASS_OR_INTERFACE_AND_NOT_INNER_CLASS_PREDICATE_REJECTED",
                    omission_severity="S3_HIGH",
                    contributors=[
                        {
                            "canonical_id": row.canonical_id,
                            "entity_kind": "TYPE",
                            "semantic_key": row.semantic_key,
                            "source_pointer": entity_pointers[row.canonical_id],
                            "span": row.span,
                            "path": row.path,
                            "role": "NATIVE_DECLARATION_OMITTED",
                            "native_record_ordinal": None,
                            "native_alias": row.simple_name,
                            "declaration_kind": type_kind.get(row.canonical_id, {}).get("declaration_kind"),
                            "nesting_kind": type_kind.get(row.canonical_id, {}).get("nesting_kind"),
                        },
                        {
                            "canonical_id": row.canonical_id,
                            "source_pointer": type_pointers.get(row.canonical_id),
                            "role": "NATIVE_DECLARATION_KIND_EVIDENCE",
                        },
                        *extension_pointers.get(row.canonical_id, []),
                    ],
                )
            )
        for mapping in mappings:
            mapping.setdefault("native_pointer", None)
            mapping.setdefault("output_ordinal", None)
            for contributor_ordinal, contributor in enumerate(mapping.get("contributors", [])):
                contributor["contributor_ordinal"] = contributor_ordinal
        losses = [
            loss_entry(
                self.spec,
                subject_id,
                "MO2OM-OMITTED-DECLARATION-KINDS",
                "entities/java_types/declarations",
                "native simple-name rows",
                "NATIVE_DECLARATION_KIND_EXCLUDED",
                "S3_HIGH" if omitted_entities else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[row.canonical_id for row in omitted_entities],
                affected=len(omitted_entities),
                denominator=len(parser_types),
                preserved="Excluded canonical declarations remain explicit in mapping and loss evidence.",
                missing="The pinned loader's admitted top-level/static class and interface row.",
                method_consequence="Nested, anonymous, enum, annotation, and other rejected declarations do not become native rows.",
                study_consequence="Adapter entity coverage is partial whenever the Parser type universe contains rejected declaration kinds.",
                mapping_status="OMITTED" if omitted_entities else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "MO2OM-GOVERNED-COMBINED-SOURCE",
                "source_files",
                "OneFileSource.java",
                "PACKAGE_DECLARATION_REMOVAL",
                "S1_LOW" if removed_package_line_count else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                affected=affected_source_file_count,
                denominator=len(source_order),
                preserved=(
                    "Canonical file identity, source order, qualified entity identity, exact original-line hashes, "
                    "and each transformed contribution hash remain explicit in governed evidence."
                ),
                missing="Java package declaration lines are not carried in the combined native source payload.",
                method_consequence=(
                    "The compatibility projection supplies the package-free single-file shape required by the "
                    f"pinned current loader while keeping namespace identity in mapping evidence; "
                    f"{removed_package_line_count} declaration line(s) were removed from "
                    f"{affected_source_file_count} source file(s)."
                ),
                study_consequence="The emitted source is explicitly Parser-adapted and is not native-equivalent.",
                mapping_status="PARTIAL" if removed_package_line_count else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "MO2OM-SCOPE-DOCUMENT-MERGE",
                "source_files",
                "OneFileSource.java",
                "SCOPE_AND_DOCUMENT_MERGE",
                "S3_HIGH" if len(source_order) > 1 else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[str(row["parser_file_id"]) for row in evidence_files] if len(source_order) > 1 else [],
                affected=len(source_order) if len(source_order) > 1 else 0,
                denominator=len(source_order),
                preserved=(
                    "Every source contribution retains its canonical file ID, safe path, hash, and exact half-open "
                    "output byte range; every inserted LF gap has its own half-open output range."
                ),
                missing="Per-file compilation-unit and document boundaries in the single combined source payload.",
                method_consequence=(
                    "The emitted payload contains one governed document; source/file scope can be recovered only from the "
                    "byte-range evidence sidecar."
                ),
                study_consequence="File-local document identity must not be inferred from the combined payload alone.",
                mapping_status="PARTIAL" if len(source_order) > 1 else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "MO2OM-NESTED-DECLARATION-ABSORPTION",
                "entities/java_types/declarations",
                "OneFileSource.java/native declaration rows",
                "NESTED_DECLARATION_ABSORPTION",
                "S3_HIGH"
                if any(type_kind.get(row.canonical_id, {}).get("nesting_kind") != "TOP_LEVEL" for row in parser_types)
                else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=[
                    row.canonical_id
                    for row in parser_types
                    if type_kind.get(row.canonical_id, {}).get("nesting_kind") != "TOP_LEVEL"
                ],
                affected=sum(
                    type_kind.get(row.canonical_id, {}).get("nesting_kind") != "TOP_LEVEL" for row in parser_types
                ),
                denominator=len(parser_types),
                preserved=(
                    "Every nested declaration remains byte-preserved in its governed source contribution and keeps "
                    "canonical identity, nesting evidence, span, and admission/omission mapping."
                ),
                missing="An independent top-level compilation-unit/document scope for nested declarations.",
                method_consequence=(
                    "Nested declarations are interpreted inside the enclosing combined-source document and only the "
                    "pinned loader's admitted subset can become native rows."
                ),
                study_consequence="Nested rows must not be interpreted as independent source documents or packages.",
                mapping_status=(
                    "PARTIAL"
                    if any(
                        type_kind.get(row.canonical_id, {}).get("nesting_kind") != "TOP_LEVEL" for row in parser_types
                    )
                    else "FULL"
                ),
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
            loss_entry(
                self.spec,
                subject_id,
                "MO2OM-NATIVE-ALIAS-BIJECTION",
                "entities/source_files",
                "native simple-name rows",
                "DUPLICATE_COLLISION",
                "S3_HIGH" if affected else "S0_NONE",
                "MEASURED",
                Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
                fact_ids=sorted(collision_ids),
                affected=affected,
                denominator=len(entities),
                preserved="All canonical source text, canonical IDs, source order, and collision groups are retained.",
                missing="The current native loader keys top-level nodes by simple name and may overwrite a colliding entity.",
                method_consequence="Later loader probe must compare observed rows to this ledger and reject non-bijective mapping.",
                study_consequence=(
                    "Canonical entity identity and preflight alias collisions remain explicit. Alias groups "
                    "predict native simple-name compatibility; actual native entity parity remains unverified "
                    "until a loader probe reconciles observed rows."
                ),
                mapping_status="COLLISION" if affected else "FULL",
                loss_scope="PARSER_TO_TREATMENT_PROJECTION",
            ),
        ]
        return AdapterResult(
            terminal=Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            entity_kind="TYPE",
            entities=entities,
            native_artifacts=[
                "OneFileSource.java",
                "source-transformation-evidence.json",
                "native-alias-collision-ledger.json",
            ],
            mapping_entries=mappings,
            loss_entries=losses,
            operations=[
                operation(
                    "MO2OM-SOURCE-001",
                    "SOURCE_TRANSFORMATION",
                    ["source_files"],
                    "deterministic path order and versioned lexical package-declaration-line removal",
                    "OneFileSource.java",
                ),
                operation(
                    "MO2OM-COLLISION-001",
                    "COLLISION_ACCOUNTING",
                    ["entities", "java_types"],
                    "group pinned-loader-admitted class/interface simple-name aliases without renaming",
                    "native-alias-collision-ledger.json",
                ),
            ],
            coverage_overrides={
                "collision_affected_entities": affected,
                "native_row_expectations": len(groups),
            },
            limitations=["Pinned native parsing remains METHOD_NATIVE and is not executed by this source Adapter."],
            collision_affected_ids=sorted(collision_ids),
        )
