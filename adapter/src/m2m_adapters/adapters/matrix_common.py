from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np
from numpy.typing import NDArray

from ..core.contracts import EntityRecord, MappingError, MethodSpec, Terminal
from ..core.stopwords import STOPWORD_RESOURCE_SHA256
from ..core.text import (
    TfidfResult,
    build_tfidf,
    lexical_documents,
    map_lexical_facts_to_owners,
)
from .base import SubjectIndexLike, loss_entry, mapping_entry


def ordered_types(index: SubjectIndexLike) -> list[EntityRecord]:
    entities = list(index.types())
    entities.sort(
        key=lambda row: (
            row.path.encode("utf-8"),
            row.start_utf8_byte,
            row.semantic_key.encode("utf-8"),
            row.canonical_id.encode("utf-8"),
        )
    )
    return entities


def matrix_types(index: SubjectIndexLike) -> list[EntityRecord]:
    """Keep canonical order; reserve reversible UTF-8 hex aliases for unnamed TYPEs."""
    entities = [
        replace(row, native_alias="m2m-anonymous:" + row.canonical_id.encode("utf-8").hex())
        if not row.qualified_name
        else row
        for row in ordered_types(index)
    ]
    native_aliases(entities)  # Includes collisions with explicitly named types.
    return entities


def ordered_executables(index: SubjectIndexLike) -> list[EntityRecord]:
    entities = list(index.executables())
    entities.sort(
        key=lambda row: (
            row.path.encode("utf-8"),
            row.start_utf8_byte,
            row.semantic_key.encode("utf-8"),
            row.canonical_id.encode("utf-8"),
        )
    )
    return entities


def native_aliases(entities: Iterable[EntityRecord]) -> list[str]:
    aliases = [row.native_alias for row in entities]
    if any(not alias for alias in aliases):
        raise MappingError("matrix entity has an empty native alias")
    if len(aliases) != len(set(aliases)):
        duplicates = sorted(
            {alias for alias in aliases if aliases.count(alias) > 1}, key=lambda value: value.encode("utf-8")
        )
        raise MappingError(f"matrix native aliases are not bijective: {duplicates[:10]}")
    return aliases


def owner_map(index: SubjectIndexLike, facts: Iterable[dict[str, Any]] = ()) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for entity in [*index.types(), *index.executables(), *index.fields()]:
        owner_id = index.owner_type_id(entity.canonical_id)
        if owner_id is not None and owner_id != entity.canonical_id:
            mapping[entity.canonical_id] = owner_id
    for fact in facts:
        for name in (
            "target_id",
            "source_id",
            "source_declaration_id",
            "resolved_target",
            "containment_owner_id",
            "doc_target_id",
        ):
            value = fact.get(name)
            if isinstance(value, str) and value and value not in mapping:
                owner_id = index.owner_type_id(value)
                if owner_id is not None and owner_id != value:
                    mapping[value] = owner_id
    return mapping


def class_tfidf(index: SubjectIndexLike, entities: list[EntityRecord]) -> tuple[TfidfResult, list[dict[str, Any]]]:
    lexical_facts = list(index.lexical())
    ids = [row.canonical_id for row in entities]
    documents = lexical_documents(ids, lexical_facts, owner_map(index, lexical_facts))
    return build_tfidf(ids, documents), lexical_facts


def lexical_manifest(
    index: SubjectIndexLike, entities: list[EntityRecord], tfidf: TfidfResult, facts: list[dict[str, Any]]
) -> dict[str, Any]:
    ids = [e.canonical_id for e in entities]
    grouped = map_lexical_facts_to_owners(ids, facts, owner_map(index, facts))
    positions = {str(f["id"]): n for n, f in enumerate(facts)}
    if len(positions) != len(facts):
        raise MappingError("duplicate lexical fact identity")
    used: set[str] = set()

    def contributor(fact: Any) -> dict[str, Any]:
        return {
            "fact_id": fact["id"],
            "target_id": fact.get("target_id"),
            "source_pointer": f"/lexical_facts/{positions[fact['id']]}",
            "source_file_id": fact.get("file_id", (fact.get("span") or {}).get("file_id")),
            "span": fact.get("span"),
            "fragment": fact.get("raw_text") or fact.get("exact_source_slice") or "",
        }

    documents = []
    for n, entity in enumerate(entities):
        contributors = [contributor(f) for f in grouped[entity.canonical_id]]
        used.update(c["fact_id"] for c in contributors)
        document = "\n".join(c["fragment"] for c in contributors if c["fragment"])
        documents.append(
            {
                "canonical_id": entity.canonical_id,
                "native_row": n,
                "native_alias": entity.native_alias,
                "contributors": contributors,
                "document": document,
                "document_sha256": hashlib.sha256(document.encode("utf-8")).hexdigest(),
                "measurement_state": "MEASURED",
            }
        )
    return {
        "schema_version": "m2m-matrix-lexical-provenance-v1",
        "source_document": index.contract.canonical_path.relative_to(index.contract.root).as_posix(),
        "source_sha256": index.contract.semantic["canonical_sha256"],
        "composition": "ORDERED_NONEMPTY_RAW_TEXT_OR_EXACT_SOURCE_SLICE_LF_JOIN",
        "encoding": "UTF-8",
        "stemming": "NONE",
        "comments": "NOT_CONSUMED",
        "fact_order": "FILE_ID_UTF8_START_END_FACT_ID_UTF8_SOURCE_UTF8",
        "vocabulary_settings": vocabulary_manifest(tfidf, len(facts)),
        "documents": documents,
        "excluded": [{**contributor(f), "reason": "NO_ADMITTED_TYPE_OWNER"} for f in facts if f["id"] not in used],
    }


def vocabulary_manifest(tfidf: TfidfResult, source_fact_count: int) -> dict[str, Any]:
    return {
        "schema_version": "m2m-vocabulary-manifest-v1",
        "tokenizer_version": "m2m-unicode-identifier-java-keywords-nltk-stopwords-v1",
        "tf_scheme": "RAW_TERM_FREQUENCY",
        "idf_scheme": "LN((1+N)/(1+DF))+1",
        "normalization": "ROW_L2_BEFORE_ANY_METHOD_SPECIFIC_COLUMN_FILTER",
        "entity_count": len(tfidf.entity_ids),
        "vocabulary": list(tfidf.vocabulary),
        "document_frequency": list(tfidf.document_frequencies),
        "source_fact_count": source_fact_count,
        "stopwords_sha256": STOPWORD_RESOURCE_SHA256,
    }


def matrix_entity_mappings(entities: list[EntityRecord], artifacts: Iterable[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for artifact in artifacts:
        for ordinal, entity in enumerate(entities):
            entries.append(
                mapping_entry(
                    [entity.canonical_id],
                    [entity.canonical_id],
                    artifact,
                    f"row:{ordinal};alias:{entity.native_alias}",
                    spans=[entity.span],
                    canonical_kinds=["TYPE"],
                    native_pointer=f"/matrix/{ordinal}",
                    roles=["ENTITY_AXIS"],
                )
            )
    return entries


def resolution_losses(
    spec: MethodSpec,
    subject_id: str,
    counts: dict[str, int],
    native_target: str,
) -> list[dict[str, Any]]:
    weak = {key: value for key, value in counts.items() if key != "RESOLVED_LOCAL" and value > 0}
    if not weak:
        return []
    affected = sum(weak.values())
    denominator = sum(counts.values())
    states = ", ".join(f"{key}={weak[key]}" for key in sorted(weak, key=lambda value: value.encode("utf-8")))
    return [
        loss_entry(
            spec,
            subject_id,
            "LOCAL-ENDPOINTS-ONLY",
            "invocation_sites/relations/structural_relations",
            native_target,
            "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED",
            "S2_MEDIUM",
            "MEASURED",
            Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            affected=affected,
            denominator=denominator,
            preserved=f"All Parser resolution states remain governed; excluded terminal counts: {states}.",
            missing="A pair of admitted RESOLVED_LOCAL endpoints for numeric contribution.",
            method_consequence="Weak, excluded, external, and unresolved evidence does not become a local edge.",
            study_consequence="The adapted matrix/graph represents explicit local static evidence only.",
        )
    ]


def carrier_resolution_loss(
    spec: MethodSpec,
    subject_id: str,
    facts: Sequence[Mapping[str, Any]],
    *,
    requirement: str,
    source_family: str,
    native_target: str,
) -> dict[str, Any]:
    """Build one loss row from the exact carrier iterator feeding an artifact."""

    from ..core.requirements import requirement_for_loss

    counts: Counter[str] = Counter()
    excluded_ids: list[str] = []
    for fact in facts:
        status = fact.get("resolution_status", fact.get("status"))
        if not isinstance(status, str) or not status:
            raise ValueError("carrier fact is missing a resolution status")
        counts[status] += 1
        if status != "RESOLVED_LOCAL":
            identifier = fact.get("id")
            if not isinstance(identifier, str) or not identifier:
                raise ValueError("excluded carrier fact is missing its Parser identity")
            excluded_ids.append(identifier)
    affected = len(excluded_ids)
    denominator = len(facts)
    states = ", ".join(f"{state}={counts[state]}" for state in sorted(counts, key=lambda value: value.encode("utf-8")))
    return loss_entry(
        spec,
        subject_id,
        requirement,
        source_family,
        native_target,
        "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED",
        str(requirement_for_loss(spec.key, requirement, "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED")["severity_rule"])
        if affected
        else "S0_NONE",
        "MEASURED",
        Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
        fact_ids=excluded_ids,
        affected=affected,
        denominator=denominator,
        preserved=f"Exact carrier resolution inventory: {states or 'empty carrier'}.",
        missing="A pair of canonical RESOLVED_LOCAL endpoints of the required entity kind.",
        method_consequence="Only exact local carrier facts can contribute to the declared numeric artifact.",
        study_consequence="The stated ratio applies only to this artifact's consumed fact family.",
        mapping_status="FULL" if affected == 0 else "PARTIAL",
        loss_scope="PARSER_TO_TREATMENT_PROJECTION",
    )


def preserved_requirement_rows(
    spec: MethodSpec,
    subject_id: str,
    requirements: Iterable[str],
    *,
    source_family: str,
    native_target: str,
    entities: list[EntityRecord],
    tfidf: TfidfResult,
    calls: Sequence[Mapping[str, Any]],
    carriers: Sequence[Mapping[str, Any]],
    isolate_ids: list[str],
    lexical_facts: list[dict[str, Any]],
    index: SubjectIndexLike,
) -> list[dict[str, Any]]:
    """Measure each bound population; native-corpus uncertainty is a separate scope."""
    from ..core.requirements import get_method_contract, requirement_for_loss

    bindings = {b["legacy_requirement_id"]: b for b in get_method_contract(spec.key)["legacy_requirement_bindings"]}
    result = []
    for requirement in requirements:
        kind = bindings[requirement]["loss_type"]
        atom = requirement_for_loss(spec.key, requirement, kind)
        selector = atom["evidence_selector"]
        fact_ids = [e.canonical_id for e in entities]
        affected: int | None = 0
        denominator: int | None = len(entities)
        if selector == "adapter.type_isolates":
            fact_ids, denominator = isolate_ids, len(isolate_ids)
        elif selector in {"adapter.relation_direction", "adapter.relation_multiplicity"}:
            fact_ids = [str(c["id"]) for c in calls]
            denominator = len(calls)
        elif selector == "parser.method_call_occurrences":
            fact_ids = [str(c["id"]) for c in carriers if c.get("resolution_status") != "RESOLVED_LOCAL"]
            affected, denominator = len(fact_ids), len(carriers)
        elif selector == "adapter.tfidf":
            grouped = map_lexical_facts_to_owners(
                [e.canonical_id for e in entities], lexical_facts, owner_map(index, lexical_facts)
            )
            fact_ids = [str(f["id"]) for group in grouped.values() for f in group]  # type: ignore[index]
            denominator = int(tfidf.matrix.size)
        elif selector == "native.document_corpus_gap":
            affected, denominator, fact_ids = None, None, []
        elif selector not in {"adapter.type_identity", "adapter.type_order", "adapter.matrix_axes"}:
            raise ValueError(f"unmeasured matrix loss population: {selector}")
        unknown = denominator is None
        row = loss_entry(
            spec,
            subject_id,
            requirement,
            source_family,
            native_target,
            kind,
            "S3_HIGH" if unknown or affected else "S0_NONE",
            "NATIVE_PARITY_UNVERIFIED" if unknown else "MEASURED",
            Terminal.EMITTED_EXPLICIT_ADAPTED_INPUT,
            fact_ids=sorted(set(fact_ids), key=lambda value: value.encode("utf-8")),
            affected=affected,
            denominator=denominator,
            null_reason="The native document corpus was not generated or compared; its population and losses are unknown."
            if unknown
            else None,
            preserved=f"Bound population {selector}; source identities and adapted values are independently checked.",
            missing="Native document-composition parity is unknown."
            if unknown
            else "Nonlocal or weak METHOD_CALL carriers."
            if affected
            else "No loss measured in this bound population.",
            method_consequence="Counts describe the declared population only.",
            study_consequence="Adapted projection quality and native-condition fidelity remain separate.",
            mapping_status="UNVERIFIED" if unknown else "PARTIAL" if affected else "FULL",
            loss_scope="NATIVE_CONDITION_FIDELITY_GAP" if unknown else "PARSER_TO_TREATMENT_PROJECTION",
        )
        result.append(row)
    return result


def carrier_facts(
    index: SubjectIndexLike,
    *,
    family: str,
    allowed_kinds: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Obtain exact carriers, retaining a fixture-only fallback for protocol fakes."""

    if family == "invocation":
        getter = getattr(index, "invocation_resolution_facts", None)
        if callable(getter):
            facts = tuple(getter(None))
            if allowed_kinds is None:
                return facts
            selected = frozenset(allowed_kinds)
            return tuple(fact for fact in facts if invocation_carrier_kind(fact) in selected)
    elif family == "structural":
        getter = getattr(index, "structural_resolution_facts", None)
        if callable(getter):
            return tuple(getter(set(allowed_kinds or ())))
        return tuple(index.structural_relations(local_only=False, kinds=set(allowed_kinds or ())))
    counts = index.resolution_counts()
    synthetic: list[dict[str, Any]] = []
    for status, count in counts.items():
        for ordinal in range(count):
            synthetic.append({"id": f"fixture:{family}:{status}:{ordinal}", "resolution_status": status})
    return tuple(synthetic)


def invocation_carrier_kind(fact: Mapping[str, Any]) -> str | None:
    """Return the Parser high-level invocation-site carrier kind."""

    carrier = fact.get("carrier_kind")
    if isinstance(carrier, str) and carrier:
        return carrier
    site = fact.get("site")
    if isinstance(site, Mapping):
        site_kind = site.get("kind")
        if isinstance(site_kind, str) and site_kind:
            return site_kind
    fallback = fact.get("kind")
    return fallback if isinstance(fallback, str) and fallback else None


def select_invocation_carriers(
    facts: Iterable[Mapping[str, Any]],
    allowed_kinds: Iterable[str],
) -> list[dict[str, Any]]:
    """Select one exact high-level invocation carrier inventory."""

    selected = frozenset(allowed_kinds)
    return [dict(fact) for fact in facts if invocation_carrier_kind(fact) in selected]


def relation_contribution_mappings(
    entities: Sequence[EntityRecord],
    facts: Iterable[Mapping[str, Any]],
    artifact: str,
    *,
    endpoint_level: str,
) -> list[dict[str, Any]]:
    """Trace every consumed local occurrence to its exact native matrix cell."""

    positions = {entity.canonical_id: ordinal for ordinal, entity in enumerate(entities)}
    entries: list[dict[str, Any]] = []
    for ordinal, fact in enumerate(facts):
        source_name = "source_type_id" if endpoint_level == "type" else "source_id"
        target_name = "target_type_id" if endpoint_level == "type" else "target_id"
        source = fact.get(source_name)
        target = fact.get(target_name)
        if not isinstance(source, str) or not isinstance(target, str):
            continue
        if source not in positions or target not in positions:
            continue
        supplied = fact.get("parser_fact_ids")
        parser_fact_ids = (
            [str(value) for value in supplied if isinstance(value, str) and value]
            if isinstance(supplied, Sequence) and not isinstance(supplied, (str, bytes))
            else [str(fact["id"])]
        )
        kind = str(fact.get("kind", fact.get("invocation_kind", "UNKNOWN")))
        entries.append(
            mapping_entry(
                [source, target],
                parser_fact_ids,
                artifact,
                f"cell:{positions[source]},{positions[target]};contributor:{kind};occurrence:{ordinal}",
                spans=[dict(fact["span"])] if isinstance(fact.get("span"), Mapping) else [],
                canonical_kinds=["TYPE", "TYPE"] if endpoint_level == "type" else ["EXECUTABLE", "EXECUTABLE"],
                native_pointer=f"/matrix/{positions[source]}/{positions[target]}",
                roles=["CONSUMED_RELATION", kind],
            )
        )
    return entries


def isolated_count(matrix: NDArray[np.float64]) -> int:
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise ValueError("isolate count requires a square matrix")
    return int(np.count_nonzero((np.abs(matrix).sum(axis=0) + np.abs(matrix).sum(axis=1)) == 0.0))


def isolated_entity_ids(matrix: NDArray[np.float64], entities: list[EntityRecord]) -> list[str]:
    if matrix.ndim != 2 or matrix.shape != (len(entities), len(entities)):
        raise ValueError("isolate identity requires a square matrix aligned to entities")
    mask = (np.abs(matrix).sum(axis=0) + np.abs(matrix).sum(axis=1)) == 0.0
    return [entity.canonical_id for entity, isolated in zip(entities, mask, strict=True) if bool(isolated)]
