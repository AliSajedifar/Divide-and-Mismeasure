"""The authorized Go file/operation profile, not Java compatibility aliases."""

from __future__ import annotations

from typing import Any

PROFILE = "M2M_GO_ADAPTER_V1"
METHODS = ("rldec", "mo2om", "msextractor", "hierdec", "magnet", "data-centric", "monoembed")
SUBJECTS = ("hammond", "homebox", "ezbookkeeping", "subtrackr", "seatsurfing")
TREATMENTS = dict(
    zip(
        METHODS,
        (
            "RLDEC_GO_FILE_TYPED_STATIC_V1",
            "MO2OM_GO_FILE_STATIC_SOURCE_V1",
            "MSEX_GO_FILE_CALL_TFIDF_V1",
            "HIERDEC_GO_FILE_CALL_TFIDF_V1",
            "MAGNET_GO_OPERATION_STATIC_ABLATION_V1",
            "DCP_GO_FILE_EXPLICIT_DATABASE_V1",
            "MONOEMBED_GO_FILE_SOURCE_V1",
        ),
        strict=True,
    )
)
NUMERIC = {"rldec", "msextractor", "hierdec"}
CALLABLE = {"FUNCTION", "METHOD", "INTERFACE_METHOD", "INIT_FUNCTION", "CLOSURE"}
OPERATIONS = CALLABLE | {"INITIALIZER"}
MEMBERS = ("input.json", "native.json", "validation.json", "complete.json")
EMITTED = "EMITTED_EXPLICIT_ADAPTED_INPUT"
UNSUPPORTED = "UNSUPPORTED_MANDATORY_EVIDENCE"
COMMON = (
    "run-manifest.json",
    "execution-record.json",
    "units.json",
    "entity-order-manifest.json",
    "entity-to-unit.jsonl",
    "fact-dispositions.jsonl",
    "parser-native-mapping-ledger.json",
    "adapter-loss-ledger.json",
    "coverage-summary.json",
    "requirement-status.json",
    "transformation-manifest.json",
    "consumer-input-contract.json",
    "checksums.sha256",
    "package-checksums.sha256",
)
ARTIFACTS = {
    "rldec": (
        "file_interactions.parquet",
        "file_tfidf.parquet",
        "file_semantic_similarity.parquet",
        "relation-contributions.jsonl",
        "vocabulary-manifest.json",
    ),
    "mo2om": ("file_calls.parquet", "unit-documents.jsonl", "call-contributions.jsonl", "mo2om-input.json"),
    "msextractor": ("file_calls.parquet", "file_tfidf.parquet", "vocabulary-manifest.json", "call-contributions.jsonl"),
    "hierdec": (
        "structural/file_calls.npy",
        "structural/file_names.json",
        "semantic/file_tfidf.npy",
        "semantic/file_names.json",
        "vocabulary-manifest.json",
        "hierdec-input.json",
        "call-contributions.jsonl",
    ),
    "magnet": ("nodes.csv", "occurrences.csv", "operation-documents.jsonl", "adjacency.npz", "magnet-input.json"),
    "data-centric": ("dcp-evidence-inventory.json",),
    "monoembed": ("unit-documents.jsonl", "monoembed-input.json"),
}
SETTINGS = {
    "scope": "AUTHORED_PRODUCTION_ACTIVE_SELECTED_OK_NONBLANK_PHYSICAL_FILE",
    "calls": "DIRECT_STATIC_DECLARATION_OR_INTERFACE_UNKNOWN_BOUND_LOCAL",
    "rldec": "R=C+T+I;IMPLEMENTS_DECLARATION_PAIR_COLLAPSE;WEIGHTS=1",
    "text": "IDENTIFIER_EXCEPT_PACKAGE_LABEL_BLANK_PLUS_ALL_PHYSICAL_COMMENTS_ONCE",
    "tokenizer": "identifier_components_lowercase_no_stopwords",
    "tfidf": "RAW_TF;LOG((1+N)/(1+DF))+1;ROW_L2;ZERO_ROWS_RETAINED",
    "rldec_similarity": "DF<=FLOOR(N/2);NO_RENORMALIZATION;DOT",
    "magnet": "CALLABLE_PLUS_INITIALIZER;BINARY_SYMMETRIC;ZERO_DIAGONAL",
    "source": "EXACT_UTF8_BYTES;FULL_FILES_OR_OPERATION_SEGMENTS;NO_TRUNCATION",
    "database_mode": "NATIVE_ONLY;SUPPLEMENT_DISABLED_NOT_IMPLEMENTED",
    "float_comparison": "GO_FLOAT64_RECONSTRUCTION_V1;ATOL=1e-12;RTOL=1e-12",
}


class InputError(ValueError):
    """A byte-bound native contract violation, not scientific uncertainty."""


class VerificationError(ValueError):
    """A submitted artifact disagrees with independently reconstructed evidence."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise InputError(message)


def check(condition: object, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def envelope(role: str, subject: str, method: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": f"m2m-go-{role}-v1",
        "profile_id": PROFILE,
        "subject_id": subject,
        "method": method,
        "treatment_id": TREATMENTS[method],
        "data": data,
    }
