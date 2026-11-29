from __future__ import annotations

import hashlib
import math
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from .contracts import EntityRecord
from .stopwords import STOPWORD_RESOURCE_SHA256 as STOPWORD_RESOURCE_SHA256
from .stopwords import english_stopwords

STOPWORD_SET_VERSION = "m2m-adapters-stopwords-en-nltk-3.9.1-v1"

# Java language, literal, module, and current contextual keywords.  Keeping this
# list local is intentional: text construction must never depend on a JDK or a
# network corpus installed on the execution host.
JAVA_KEYWORDS = frozenset(
    {
        "_",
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
        "exports",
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
        "module",
        "native",
        "new",
        "non",
        "null",
        "open",
        "opens",
        "package",
        "permits",
        "private",
        "protected",
        "provides",
        "public",
        "record",
        "requires",
        "return",
        "sealed",
        "short",
        "static",
        "strictfp",
        "super",
        "switch",
        "synchronized",
        "this",
        "throw",
        "throws",
        "to",
        "transient",
        "transitive",
        "true",
        "try",
        "uses",
        "var",
        "void",
        "volatile",
        "while",
        "with",
        "yield",
    }
)


def default_excluded_tokens() -> frozenset[str]:
    return JAVA_KEYWORDS | english_stopwords()


def __getattr__(name: str) -> frozenset[str]:
    # Keep the former module attributes lazy for callers using this module directly.
    if name == "ENGLISH_STOPWORDS":
        return english_stopwords()
    if name == "DEFAULT_EXCLUDED_TOKENS":
        return default_excluded_tokens()
    raise AttributeError(name)


def utf8_sort_key(value: str) -> bytes:
    """Return the canonical bytewise ordering key used by text artifacts."""

    return value.encode("utf-8")


def _camel_components(component: str) -> Iterable[str]:
    start = 0
    for index in range(1, len(component)):
        previous = component[index - 1]
        current = component[index]
        following = component[index + 1] if index + 1 < len(component) else ""
        lower_to_upper = (previous.islower() or previous.isdigit()) and current.isupper()
        acronym_to_word = previous.isupper() and current.isupper() and bool(following) and following.islower()
        if lower_to_upper or acronym_to_word:
            yield component[start:index]
            start = index
    yield component[start:]


def identifier_components(text: str) -> tuple[str, ...]:
    """Split Unicode text at non-alphanumerics and camel/snake boundaries."""

    alphanumeric_runs: list[str] = []
    current: list[str] = []
    for character in text:
        if character.isalnum():
            current.append(character)
        elif current:
            alphanumeric_runs.append("".join(current))
            current.clear()
    if current:
        alphanumeric_runs.append("".join(current))

    return tuple(part for run in alphanumeric_runs for part in _camel_components(run) if part)


def tokenize(text: str, *, excluded_tokens: Collection[str] | None = None) -> tuple[str, ...]:
    """Tokenize locally and deterministically without stemming or network data."""

    if excluded_tokens is None:
        excluded_tokens = default_excluded_tokens()
    tokens = (component.lower() for component in identifier_components(text))
    return tuple(token for token in tokens if token and token not in excluded_tokens)


def _validated_order(ordered_ids: Sequence[str]) -> tuple[str, ...]:
    result = tuple(ordered_ids)
    if any(not isinstance(entity_id, str) or not entity_id for entity_id in result):
        raise ValueError("entity order must contain only non-empty strings")
    if len(result) != len(set(result)):
        raise ValueError("entity order contains duplicate identifiers")
    return result


def _document_tokens(document: str | Iterable[str], excluded: Collection[str]) -> tuple[str, ...]:
    if isinstance(document, str):
        return tokenize(document, excluded_tokens=excluded)
    return tuple(token for fragment in document for token in tokenize(fragment, excluded_tokens=excluded))


@dataclass(frozen=True)
class TfidfResult:
    entity_ids: tuple[str, ...]
    vocabulary: tuple[str, ...]
    matrix: NDArray[np.float64]
    document_frequencies: tuple[int, ...]
    inverse_document_frequencies: tuple[float, ...]


def build_tfidf(
    ordered_ids: Sequence[str],
    documents_by_id: Mapping[str, str | Iterable[str]],
    *,
    token_counts_by_id: Mapping[str, Mapping[str, int]] | None = None,
) -> TfidfResult:
    """Build raw-TF, smoothed-IDF, row-L2-normalized vectors.

    Missing documents are represented by all-zero rows, preserving admitted
    isolates. Extra mapping keys are deliberately ignored because the supplied
    order is the authoritative universe.
    """

    entity_ids = _validated_order(ordered_ids)
    if token_counts_by_id is None:
        excluded = default_excluded_tokens()
        token_counts = [Counter(_document_tokens(documents_by_id.get(entity_id, ""), excluded)) for entity_id in entity_ids]
    else:
        if documents_by_id:
            raise ValueError("supply documents or explicit token counts, not both")
        token_counts = [Counter(token_counts_by_id.get(entity_id, {})) for entity_id in entity_ids]
        for counts in token_counts:
            for token, count in counts.items():
                if not isinstance(token, str) or not token or type(count) is not int or not 0 < count <= 2**53:
                    raise ValueError("explicit token counts require nonempty tokens and positive safe integers")
                token.encode("utf-8")
    vocabulary = tuple(sorted({token for counts in token_counts for token in counts}, key=utf8_sort_key))
    vocabulary_index = {token: index for index, token in enumerate(vocabulary)}

    matrix = np.zeros((len(entity_ids), len(vocabulary)), dtype=np.float64, order="C")
    document_frequencies = np.zeros(len(vocabulary), dtype=np.int64)
    for row_index, counts in enumerate(token_counts):
        for token, count in counts.items():
            column_index = vocabulary_index[token]
            matrix[row_index, column_index] = float(count)
            document_frequencies[column_index] += 1

    document_count = len(entity_ids)
    if vocabulary:
        idf = np.log((1.0 + document_count) / (1.0 + document_frequencies.astype(np.float64))) + 1.0
        matrix *= idf[np.newaxis, :]
        norms = np.linalg.norm(matrix, axis=1)
        nonzero_rows = norms != 0.0
        matrix[nonzero_rows] /= norms[nonzero_rows, np.newaxis]
    else:
        idf = np.empty(0, dtype=np.float64)

    return TfidfResult(
        entity_ids=entity_ids,
        vocabulary=vocabulary,
        matrix=np.ascontiguousarray(matrix, dtype=np.float64),
        document_frequencies=tuple(int(value) for value in document_frequencies),
        inverse_document_frequencies=tuple(float(value) for value in idf),
    )


def rldec_retained_columns(document_count: int, document_frequencies: Sequence[int]) -> tuple[int, ...]:
    """Return columns not classified as frequent by the frozen RLDec rule."""

    if document_count < 0:
        raise ValueError("document_count must be non-negative")
    threshold = document_count // 2
    frequencies = tuple(document_frequencies)
    if any(frequency < 0 or frequency > document_count for frequency in frequencies):
        raise ValueError("document frequencies must be between zero and the document count")
    return tuple(index for index, frequency in enumerate(frequencies) if frequency <= threshold)


def rldec_similarity(
    tfidf: TfidfResult | NDArray[np.float64],
    document_frequencies: Sequence[int] | None = None,
) -> NDArray[np.float64]:
    """Build RLDec semantic similarity without post-filter renormalization."""

    if isinstance(tfidf, TfidfResult):
        if document_frequencies is not None:
            raise ValueError("document_frequencies must be omitted for a TfidfResult")
        matrix = tfidf.matrix
        frequencies = tfidf.document_frequencies
    else:
        matrix = np.asarray(tfidf, dtype=np.float64)
        if document_frequencies is None:
            raise ValueError("document_frequencies are required for a matrix")
        frequencies = tuple(document_frequencies)

    if matrix.ndim != 2:
        raise ValueError("TF-IDF matrix must be two-dimensional")
    if matrix.shape[1] != len(frequencies):
        raise ValueError("document-frequency count does not match TF-IDF columns")
    if not np.isfinite(matrix).all():
        raise ValueError("TF-IDF matrix contains a non-finite value")

    retained = rldec_retained_columns(matrix.shape[0], frequencies)
    filtered = matrix[:, retained]
    # Deliberately do not normalize `filtered`: the selected current contract
    # removes frequent terms from the already-normalized TF-IDF matrix.
    similarity = filtered @ filtered.T
    return np.ascontiguousarray(similarity, dtype=np.float64)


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


def _span_value(record: object) -> Mapping[str, Any] | None:
    for name in ("span", "declaration_span", "name_span"):
        value = _record_value(record, name)
        if isinstance(value, Mapping):
            return dict(value)
    return None


def resolve_owner_id(
    entity_id: str,
    owner_ids: Collection[str],
    owner_by_entity: Mapping[str, str],
) -> str | None:
    """Resolve an entity through an acyclic-or-cyclic ownership chain."""

    admitted = owner_ids if isinstance(owner_ids, (set, frozenset)) else frozenset(owner_ids)
    current = entity_id
    visited: set[str] = set()
    while current not in visited:
        if current in admitted:
            return current
        visited.add(current)
        parent = owner_by_entity.get(current)
        if not parent:
            return None
        current = parent
    return None


def _fact_sort_key(fact: object) -> tuple[bytes, int, int, bytes, bytes]:
    span = _span_value(fact)
    file_id = _string_value(fact, "file_id")
    if file_id is None and span is not None:
        file_value = span.get("file_id")
        file_id = file_value if isinstance(file_value, str) else ""
    start = span.get("start_utf8_byte", -1) if span is not None else -1
    end = span.get("end_utf8_byte", -1) if span is not None else -1
    fact_id = _string_value(fact, "id", "entity_id", "canonical_id", "semantic_key") or ""
    source = _string_value(fact, "exact_source_slice", "raw_text", "name") or ""
    return (
        utf8_sort_key(file_id or ""),
        int(start) if isinstance(start, int) else -1,
        int(end) if isinstance(end, int) else -1,
        utf8_sort_key(fact_id),
        utf8_sort_key(source),
    )


def _group_facts(
    ordered_owner_ids: Sequence[str],
    facts: Iterable[object],
    owner_by_entity: Mapping[str, str],
    candidate_ids: Any,
) -> dict[str, tuple[object, ...]]:
    owner_order = _validated_order(ordered_owner_ids)
    owner_set = frozenset(owner_order)
    grouped: dict[str, list[object]] = {owner_id: [] for owner_id in owner_order}
    for fact in facts:
        resolved: set[str] = set()
        for candidate_id in candidate_ids(fact):
            owner_id = resolve_owner_id(candidate_id, owner_set, owner_by_entity)
            if owner_id is not None:
                resolved.add(owner_id)
        for owner_id in sorted(resolved, key=utf8_sort_key):
            grouped[owner_id].append(fact)
    return {owner_id: tuple(sorted(grouped[owner_id], key=_fact_sort_key)) for owner_id in owner_order}


def map_lexical_facts_to_owners(
    ordered_owner_ids: Sequence[str],
    lexical_facts: Iterable[object],
    owner_by_entity: Mapping[str, str],
) -> dict[str, tuple[object, ...]]:
    """Map lexical targets transitively to types or executable owners."""

    def candidates(fact: object) -> tuple[str, ...]:
        target_id = _string_value(fact, "target_id")
        return (target_id,) if target_id is not None else ()

    return _group_facts(ordered_owner_ids, lexical_facts, owner_by_entity, candidates)


def map_declarations_to_owners(
    ordered_owner_ids: Sequence[str],
    declarations: Iterable[object],
    owner_by_entity: Mapping[str, str],
) -> dict[str, tuple[object, ...]]:
    """Map extension declarations through base entities and owner chains."""

    def candidates(fact: object) -> tuple[str, ...]:
        values = (
            _string_value(fact, "base_entity_id"),
            _string_value(fact, "owner_id"),
            _string_value(fact, "entity_id", "id"),
        )
        return tuple(value for value in values if value is not None)

    return _group_facts(ordered_owner_ids, declarations, owner_by_entity, candidates)


def map_comment_facts_to_owners(
    ordered_owner_ids: Sequence[str],
    comment_facts: Iterable[object],
    owner_by_entity: Mapping[str, str],
) -> dict[str, tuple[object, ...]]:
    """Map only explicit, non-promoted comment ownership evidence.

    An ambiguous adjacency is not promoted to an executable association. Its
    explicit containment owner remains usable (for example, for a type-level
    document).
    """

    def candidates(fact: object) -> tuple[str, ...]:
        status = _string_value(fact, "association_status")
        if status in {"FILE_OWNED", "UNRESOLVED"}:
            return ()
        values: list[str] = []
        doc_target = _string_value(fact, "doc_target_id")
        containment = _string_value(fact, "containment_owner_id")
        if doc_target is not None:
            values.append(doc_target)
        if containment is not None:
            values.append(containment)
        if status == "OWNED":
            adjacent = _record_value(fact, "adjacency_target_ids", ())
            if isinstance(adjacent, Sequence) and not isinstance(adjacent, (str, bytes)):
                values.extend(value for value in adjacent if isinstance(value, str) and value)
        return tuple(values)

    return _group_facts(ordered_owner_ids, comment_facts, owner_by_entity, candidates)


def lexical_documents(
    ordered_owner_ids: Sequence[str],
    lexical_facts: Iterable[object],
    owner_by_entity: Mapping[str, str],
) -> dict[str, str]:
    """Build deterministic LF-joined lexical documents for matrix methods."""

    owner_order = _validated_order(ordered_owner_ids)
    grouped = map_lexical_facts_to_owners(owner_order, lexical_facts, owner_by_entity)
    documents: dict[str, str] = {}
    for owner_id in owner_order:
        fragments = (_string_value(fact, "raw_text", "exact_source_slice") or "" for fact in grouped[owner_id])
        documents[owner_id] = "\n".join(fragment for fragment in fragments if fragment)
    return documents


@dataclass(frozen=True)
class EvidenceComponent:
    family: str
    fact_id: str
    source_slice: str
    span: Mapping[str, Any] | None

    def as_record(self) -> dict[str, object]:
        return {
            "family": self.family,
            "fact_id": self.fact_id,
            "source_slice": self.source_slice,
            "span": dict(self.span) if self.span is not None else None,
        }


@dataclass(frozen=True)
class EvidenceDocument:
    entity_id: str
    source_slice: str
    document: str
    document_hash: str
    components: tuple[EvidenceComponent, ...]

    def as_record(self) -> dict[str, object]:
        return {
            "entity_id": self.entity_id,
            "source_slice": self.source_slice,
            "document": self.document,
            "document_hash": self.document_hash,
            "components": [component.as_record() for component in self.components],
        }


def _evidence_component(family: str, fact: object) -> EvidenceComponent:
    fact_id = _string_value(fact, "id", "entity_id", "canonical_id")
    source_slice = _string_value(fact, "exact_source_slice", "raw_text")
    if fact_id is None or source_slice is None:
        raise ValueError(f"{family} evidence requires a fact ID and a non-empty source slice")
    return EvidenceComponent(family=family, fact_id=fact_id, source_slice=source_slice, span=_span_value(fact))


def build_evidence_document(
    entity: EntityRecord | Mapping[str, Any],
    lexical_facts: Iterable[object] = (),
    comment_facts: Iterable[object] = (),
) -> EvidenceDocument:
    """Build one declaration/lexical/comment document with explicit provenance."""

    declaration = _evidence_component("declaration", entity)
    lexical = tuple(_evidence_component("lexical", fact) for fact in sorted(lexical_facts, key=_fact_sort_key))
    comments = tuple(_evidence_component("comment", fact) for fact in sorted(comment_facts, key=_fact_sort_key))
    components = (declaration, *lexical, *comments)
    document = "\n".join(component.source_slice for component in components)
    return EvidenceDocument(
        entity_id=declaration.fact_id,
        source_slice=declaration.source_slice,
        document=document,
        document_hash=hashlib.sha256(document.encode("utf-8")).hexdigest(),
        components=components,
    )


def build_evidence_documents(
    ordered_entities: Sequence[EntityRecord | Mapping[str, Any]],
    lexical_facts: Iterable[object],
    comment_facts: Iterable[object],
    owner_by_entity: Mapping[str, str],
) -> tuple[EvidenceDocument, ...]:
    """Build executable documents in the supplied authoritative entity order."""

    entities = tuple(ordered_entities)
    entity_ids: list[str] = []
    for entity in entities:
        entity_id = _string_value(entity, "canonical_id", "entity_id", "id")
        if entity_id is None:
            raise ValueError("ordered entity is missing an identifier")
        entity_ids.append(entity_id)
    owner_order = _validated_order(entity_ids)
    lexical_by_owner = map_lexical_facts_to_owners(owner_order, lexical_facts, owner_by_entity)
    comments_by_owner = map_comment_facts_to_owners(owner_order, comment_facts, owner_by_entity)
    return tuple(
        build_evidence_document(entity, lexical_by_owner[entity_id], comments_by_owner[entity_id])
        for entity_id, entity in zip(owner_order, entities, strict=True)
    )


def expected_idf(document_count: int, document_frequency: int) -> float:
    """Expose the frozen formula for compact contract checks and manifests."""

    if document_count < 0 or not 0 <= document_frequency <= document_count:
        raise ValueError("invalid document count/frequency")
    return math.log((1 + document_count) / (1 + document_frequency)) + 1.0
