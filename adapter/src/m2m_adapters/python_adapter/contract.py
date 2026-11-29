"""Adopted Python treatment, with no changes to native Parser semantics."""

from .bindings import KEYWORDS_314

METHODS = ("rldec", "mo2om", "msextractor", "hierdec", "magnet", "data-centric", "monoembed")
SUBJECTS = ("inventree", "ralph", "bytedeck", "llemr", "lms")
TREATMENTS = dict(
    zip(
        METHODS,
        (
            "PY046_RLDEC_MODULE_CBI_V1",
            "PY046_MO2OM_MODULE_DOCUMENT_CALL_BRIDGE_V1",
            "PY046_MSEX_MODULE_STATIC_V1",
            "PY046_HIERDEC_MODULE_STATIC_V1",
            "PY046_MAGNET_EXECUTABLE_STATIC_ABLATION_V1",
            "PY046_DCP_DECLARED_SCHEMA_ENDPOINTS_V1",
            "PY046_MONOEMBED_MODULE_FULLSOURCE_V1",
        ),
        strict=True,
    )
)
ATOL = RTOL = 1e-12  # Existing Adapter float64 reconstruction tolerance.
POLICY = {
    "id": "python046-adopted-input-v1",
    "scope": "AVAILABLE native MODULE / PARSED APPLICATION; original roles preserved",
    "module_order": ["path UTF-8 bytes", "native ID UTF-8 bytes"],
    "operation_order": ["path UTF-8 bytes", "span start", "span end", "native ID UTF-8 bytes"],
    "documents": "exact original UTF-8 bytes; full modules, native spans for operations",
    "lexical": "Unicode alphanumeric and camel/acronym split; lowercase; pinned English stopwords plus Python hard keywords; raw TF, smoothed IDF, row L2",
    "python_hard_keywords": KEYWORDS_314,
    "strong": {
        "status": "RESOLVED_LOCAL",
        "completeness": "COMPLETE_WITHIN_CONTEXT",
        "unknown_remainder": False,
        "type_purpose": "RUNTIME",
        "guard": ["UNCONDITIONAL", "CONDITIONAL", "RUNTIME_BRANCH"],
        "import_extra": "route_complete=true; PROVIDER or DIRECT_SUBMODULE",
    },
    "layers": "C=call sites, B=base sites, I=distinct(site,endpoint module), H=C+B+I; retain self counts and all supporting requests",
    "magnet": "EXECUTABLE evaluation owner and target; undirected binary adjacency, zero diagonal; no fabricated features",
    "dcp": "source-declared current logical ORM model schema; no deployment or migration union",
    "float64_tolerance": {"atol": ATOL, "rtol": RTOL},
}


def consumer_contract(method):
    changes = {
        "rldec": [
            "MODULE axes in legacy class files; disable Java Parser fallback",
            "class_word_count is square similarity after df<=floor(N/2), no renormalization",
        ],
        "mo2om": [
            "replace Java frontend and name-rebinding with exact ordered module source/calls",
            "consumer alone applies incoming normalization and pinned upper-triangle structural behavior",
            "UniXcoder 512-token truncation/assets remain pending",
        ],
        "msextractor": [
            "accept MODULE; validate axes before .values",
            "consumer alone normalizes incoming calls; native all-ones visibility is not a Python fact",
        ],
        "hierdec": [
            "accept MODULE and static paths/atoms",
            "consumer normalizes incoming calls once and mean/cosine semantic aggregation",
            "define zero-norm cosine as zero including empty self pairs; reject NaN/Inf; retain empty units",
        ],
        "magnet": [
            "adapted adjacency-only interface; native loader additionally requires features",
            "Word2Vec/KDM/FRDG parity and DMoN deferred; no N-by-100 placeholder",
        ],
        "data-centric": [
            "replace ParseJava; use explicit ordered FK endpoints, not spelling heuristics",
            "module directly seeded only if every owned table has same known label; conflicts/no direct owners stay on remaining-code path",
            "labels, conflicts, constraints and embeddings NOT_EXECUTED/null",
        ],
        "monoembed": [
            "MODULE records in legacy typeData slot; unassigned service sentinel is not ground truth",
            "preserve empties and order; model/tokenizer/512-token truncation/mean-pooling deferred",
        ],
    }
    return {
        "method": method,
        "treatment": TREATMENTS[method],
        "adopted_from": TREATMENTS[method] + "_PROPOSED",
        "policy": POLICY,
        "unit_kind": "EXECUTABLE" if method == "magnet" else "MODULE",
        "required_consumer_changes": changes[method],
        "consumer_implementation": "NOT_IMPLEMENTED_IN_METHOD_REPOSITORY",
        "method_execution": False,
        "model_execution": False,
        "native_equivalence": "NOT_ESTABLISHED",
        "engineering_disposition": "READY_WITH_LIMITS",
        "scientific_disposition": "ADDITIONAL_MEASUREMENT_NEEDED",
        "essential_channel_adequacy": "NOT_ESTABLISHED; admission fractions are not runtime coverage or precision/recall",
    }
