"""Additive v2 consumer erratum; v1 producer/verifier semantics remain frozen."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .contracts import EMITTED, UNSUPPORTED
from .intake import binding, read

VERSION = "GO_CONSUMER_TRANSFORMATION_CLARIFICATION_V2"
CALLS = "Aggregate admitted direct/local and interface-declaration/local raw CALL sites into file C, retaining diagonal and multiplicity."
TEXT = "Assemble admitted identifier and physical-comment corpus once; split identifier components, lowercase, no stopwords."
TFIDF = (
    "Raw TF; IDF=log((1+N)/(1+DF))+1; multiply TF by IDF; row L2 normalize; retain zero rows and ordered vocabulary."
)
DOCS = "Preserve exact UTF-8 full-file documents and native file-unit order; no truncation."


def description(method: str, terminal: str) -> dict[str, Any]:
    if method == "data-centric":
        if terminal != UNSUPPORTED:
            raise ValueError("This erratum describes only original native-only DCP non-emissions")
        applied = [
            "Inventory raw persistence tags, imports and source-literal candidates; evaluate native-only mandatory database and mapping gates."
        ]
        pending = [
            "Structured database model and table-to-file mapping",
            "Usable DCP input",
            "Consumer bridge",
            "Database/source features and clustering",
        ]
    else:
        if terminal != EMITTED:
            raise ValueError("Unknown method/terminal combination")
        applied, pending = {
            "rldec": (
                [
                    CALLS,
                    "Aggregate admitted TYPE_USE sites into T; collapse IMPLEMENTS witnesses by declaration pair into I; file aggregation; R=C+T+I with unit weights.",
                    TEXT,
                    TFIDF,
                    "Retain DF<=floor(N/2) columns for similarity without renormalizing rows; compute filtered TF-IDF dot-product similarity.",
                ],
                ["Environment", "Reward", "Training", "Clustering"],
            ),
            "msextractor": (
                [CALLS, TEXT, TFIDF],
                ["Incoming-call normalization", "Semantic dot-product similarity", "Clustering"],
            ),
            "hierdec": (
                [CALLS, TEXT, TFIDF],
                ["Incoming-call normalization / call similarity", "Additional semantic similarity", "Clustering"],
            ),
            "mo2om": (
                [CALLS, DOCS],
                [
                    "S and directed upper-triangle adjacency recipe",
                    "Encoder",
                    "Model normalization and truncation",
                    "NOCD and clustering",
                ],
            ),
            "magnet": (
                [
                    "Admit callable plus initializer operations from admitted authored production files; retain operation order.",
                    "Record admitted directed CALL sites and multiplicity; project nonself pairs to binary symmetric zero-diagonal adjacency, retaining isolated nodes.",
                    "Assemble exact operation source segments and attached comments outside primary spans in source order with explicit LF separators; disclose nested overlap.",
                ],
                ["Learned features", "KDM", "Feature model selection", "Graph learning and clustering"],
            ),
            "monoembed": (
                [DOCS],
                [
                    "Embedding model and instructions",
                    "Model normalization",
                    "Model token counts",
                    "Token truncation",
                    "Pooling and embeddings",
                    "Clustering",
                ],
            ),
        }[method]
    return {
        "version": VERSION,
        "transformations_already_applied": applied,
        "transformations_not_applied": pending,
        "method_execution": "NOT_RUN",
        "model_execution": "NOT_RUN",
        "native_equivalence": "NOT_ESTABLISHED",
    }


def ref(path: Path) -> dict[str, Any]:
    return {"path": str(path.resolve()), **binding(path)}


def generate(index_path: Path) -> dict[str, Any]:
    index = read(index_path)
    corrections = []
    for cell in index["cells"]:
        root = Path(cell["path"])
        fields = []
        names = ["consumer-input-contract.json"]
        if cell["method"] in {"mo2om", "hierdec", "magnet", "monoembed"}:
            names.append(f"{cell['method']}-input.json")
        for name in names:
            p = root / name
            actual = ref(p)
            expected = cell["scientific_members"][name]
            if actual != expected or read(p)["data"]["transformations_already_applied"] != []:
                raise ValueError(f"Original metadata binding changed: {p}")
            fields.append(
                {"artifact": actual, "pointer": "/data/transformations_already_applied", "original_value": []}
            )
        corrections.append(
            {
                "subject": cell["subject"],
                "method": cell["method"],
                "terminal": cell["terminal"],
                "original_package": str(root),
                "original_producer_sha256": cell["implementation_sha256"],
                "original_manifest": ref(root / "run-manifest.json"),
                "original_package_checksum": ref(root / "package-checksums.sha256"),
                "original_scientific_checksum": ref(root / "checksums.sha256"),
                "fields": fields,
                "corrected_inventory": description(cell["method"], cell["terminal"]),
            }
        )
    return {
        "format": VERSION,
        "issue": "GO-REVIEW-01",
        "status": "EXTERNAL_ERRATUM_ONLY",
        "scientific_reverification": False,
        "original_packages_modified": False,
        "original_index": ref(index_path),
        "corrections": corrections,
    }


def effective_reference(index_path: Path, clarification_path: Path) -> dict[str, Any]:
    return {
        "format": "GO_EFFECTIVE_CONSUMPTION_REFERENCE_V2",
        "original_index": ref(index_path),
        "external_erratum": ref(clarification_path),
        "rule": "Resolve original artifact paths/hashes from the unchanged index; overlay only the erratum's explicitly bound metadata fields. No new scientific acceptance or consumer readiness.",
        "cells": [
            {
                "subject": c["subject"],
                "method": c["method"],
                "terminal": c["terminal"],
                "original_package": c["path"],
                "original_consumer_contract": c["consumer_contract"],
                "erratum_pointer": f"/corrections/{i}",
            }
            for i, c in enumerate(read(index_path)["cells"])
        ],
    }
