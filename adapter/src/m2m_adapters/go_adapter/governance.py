"""Declarative formatting of already measured observations; no Go collectors.

Writer and verifier supply separately calculated observations. Sharing this
schema/registry rendering does not share scope, facts, formulas or documents.
"""

from __future__ import annotations

import sysconfig
from pathlib import Path
from typing import Any

from .contracts import ARTIFACTS, EMITTED, PROFILE, SETTINGS, TREATMENTS
from .intake import read

PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
SOURCE_LAYOUT = PACKAGE.parent.name == "src" and (REPO / "pyproject.toml").is_file()
DATA = REPO if SOURCE_LAYOUT else Path(sysconfig.get_path("data"))


def implementation_file(name: str) -> Path:
    """Resolve a logical manifest path against the executing installation."""
    prefix = "src/m2m_adapters/"
    if name.startswith(prefix):
        return PACKAGE / name.removeprefix(prefix)
    return DATA / name


def registry() -> dict[str, Any]:
    return read(DATA / "configs/go-adapter-v1.json")  # type: ignore[no-any-return]


def native_gaps(method: str) -> list[str]:
    result = ["NATIVE_ENTITY_AND_FULL_CONDITION_PARITY_UNVERIFIED", "SELECTED_BUILD_CONTEXT_ONLY"]
    result += {
        "rldec": ["GO_TYPED_RELATIONS_REPLACE_JAVA_RELATION_CATEGORIES"],
        "mo2om": ["JAVA_FRONTEND_REPLACEMENT_REQUIRED", "ENCODER_AND_TRUNCATION_NOT_RUN"],
        "msextractor": ["FILE_UNITS_HAVE_NO_PUBLIC_CLASS_PROPERTY"],
        "hierdec": ["DYNAMIC_MODALITY_UNAVAILABLE"],
        "magnet": ["KDM_UNAVAILABLE", "LEARNED_FEATURES_NOT_SUPPLIED", "OPERATION_CALL_GRAPH_ABLATION"],
        "data-centric": ["DATABASE_MODEL_NOT_ESTABLISHED", "GO_TABLE_TO_FILE_MAPPING_NOT_ESTABLISHED"],
        "monoembed": ["FILE_DOCUMENT_GRANULARITY", "ENCODER_AND_TRUNCATION_NOT_RUN"],
    }[method]
    return result


def consumer(method: str, units: list[str], emitted: bool) -> dict[str, Any]:
    data: dict[str, Any] = {
        "unit_kind": "GO_OPERATION" if method == "magnet" else "GO_SOURCE_FILE",
        "ordered_unit_ids": units if emitted else [],
        "method_input_files": list(ARTIFACTS[method]) if emitted else [],
        "adapter_validation": "INDEPENDENT_CHECK_REQUIRED_BEFORE_PUBLICATION",
        "consumer_readiness": "NOT_IMPLEMENTED",
        "method_execution": "NOT_RUN",
        "model_execution": "NOT_RUN",
        "native_equivalence": "NOT_ESTABLISHED",
        "native_condition_gaps": native_gaps(method),
        "settings": SETTINGS,
        "database_supplement": "DISABLED_NOT_IMPLEMENTED",
        "transformations_already_applied": [],
    }
    if method == "mo2om":
        data["loader_rule"] = "LOAD_C_AND_EXACT_DOCUMENTS;BYPASS_JAVA_PARSER_AND_SIMPLE_NAME_REBINDING"
        data["structural_recipe"] = {
            "incoming": "d_j=sum_i C_ij INCLUDING_DIAGONAL",
            "i_lt_j_both_positive": "0.5*(C_ij/d_j+C_ji/d_i)",
            "one_positive": "ONLY_DEFINED_TERM",
            "both_zero": 0,
            "i_ge_j": 0,
            "adjacency": "S!=0;DO_NOT_SYMMETRIZE",
        }
        data["runner_owned"] = ["STRUCTURAL_RECIPE", "ENCODER", "TOKEN_TRUNCATION", "NOCD", "CLUSTERING"]
    elif method == "hierdec":
        data.update(
            approach="hierDec",
            granularity="file",
            clustering={"atoms": units if emitted else []},
            structural={
                "features_path": "structural/file_calls.npy",
                "atoms_path": "structural/file_names.json",
                "similarity": "call",
            },
            semantic={
                "features_path": "semantic/file_tfidf.npy",
                "atoms_path": "semantic/file_names.json",
                "aggregation": "mean",
            },
            dynamic="UNAVAILABLE_NOT_ENABLED",
            runner_owned=["SIMILARITY", "CLUSTERING"],
        )
    elif method == "magnet":
        data.update(
            loader_rule="LOAD_GRAPH_AND_OPERATION_DOCUMENTS_BY_EXACT_UNIT_ID",
            runner_owned=["FEATURE_MODEL_SELECTION", "ALIGNED_LEARNED_FEATURES", "GRAPH_LEARNING", "CLUSTERING"],
            feature_matrix="NOT_SUPPLIED;NO_ZERO_FILL",
            kdm="NOT_SUPPLIED",
        )
    elif method == "monoembed":
        data.update(
            loader_rule="NEUTRAL_DOCUMENTS_TO_ORDERED_CONTENT_AND_UNIT_ID;NO_FAKE_TYPEDATA",
            runner_owned=["MODEL", "INSTRUCTION", "TOKENIZER", "TRUNCATION", "POOLING", "EMBEDDINGS", "CLUSTERING"],
        )
    elif method == "msextractor":
        data.update(
            loader_rule="DIRECT_PARQUET_PATHS;RESTORE___entity__;GENERIC_FILE_UNITS",
            public_visibility="NOT_APPLICABLE_TO_FILES;ALL_ONES_MASK_NOT_GO_SEMANTICS",
            runner_owned=["CALL_NORMALIZATION", "SEMANTIC_DOT_PRODUCT", "CLUSTERING"],
        )
    elif method == "rldec":
        data.update(
            loader_rule="BIND_INTERACTION_TFIDF_AND_SIMILARITY_ROLES_TO_FILE_ARTIFACTS",
            legacy_role_mapping={
                "class_interactions": "file_interactions.parquet",
                "class_tfidf": "file_tfidf.parquet",
                "class_word_count": "file_semantic_similarity.parquet",
            },
            runner_owned=["ENVIRONMENT", "REWARD", "TRAINING", "CLUSTERING"],
        )
    else:
        data.update(
            loader_rule="NO_INPUT_EMITTED;DATABASE_AND_GO_MAPPING_EVIDENCE_UNMET",
            runner_owned=["DATABASE_ENRICHMENT", "SOURCE_FRONTEND", "CLUSTERING"],
        )
    return data


def loss_records(method: str, observations: dict[str, Any], terminal: str) -> list[dict[str, Any]]:
    rows = [
        (
            "GO_SCOPE",
            "S3_HIGH",
            observations["file_count"] - observations["file_unit_count"],
            observations["file_count"],
            "MEASURED",
            "AUTHORED_PRODUCTION_FILE_SCOPE",
            "G-C03",
        ),
        (
            "GO_GRANULARITY",
            "S3_HIGH",
            observations["candidate_unit_count"],
            observations["candidate_unit_count"],
            "MEASURED",
            "EXPLICIT_FILE_OR_OPERATION_UNIT_ADAPTATION",
            "G-C04",
        ),
        (
            "RUNTIME_TARGETS",
            "S3_HIGH",
            None,
            None,
            "UNKNOWN",
            "STATIC_DECLARATION_GRAPH_NOT_RUNTIME_COMPLETENESS",
            "G-C06",
        ),
        (
            "NATIVE_CONDITION",
            "S4_CRITICAL",
            None,
            None,
            "NATIVE_PARITY_UNVERIFIED",
            ";".join(native_gaps(method)),
            "G-C13",
        ),
    ]
    if method not in {"data-centric", "monoembed"}:
        rows.append(
            (
                "CALL_PROJECTION",
                "S3_HIGH",
                observations["raw_call_count"] - observations["method_call_sites"],
                observations["raw_call_count"],
                "MEASURED",
                "KNOWN_EXCLUSIONS_AND_UNCERTAIN_TARGETS_SEPARATE_IN_FACT_LEDGER",
                "G-C06",
            )
        )
    if method in {"rldec", "msextractor", "hierdec"}:
        rows.append(
            (
                "LEXICAL_SCOPE",
                "S2_MEDIUM",
                None,
                None,
                "STRUCTURALLY_IMPLIED",
                "IDENTIFIERS_AND_COMMENTS_ONLY;NO_FULL_TOKEN_CENSUS",
                "G-C07",
            )
        )
    if method == "magnet":
        rows.append(
            (
                "GRAPH_COLLAPSE",
                "S3_HIGH",
                observations["method_call_sites"] - observations["undirected_pair_count"],
                observations["method_call_sites"],
                "MEASURED",
                "SELF_DIRECTION_AND_MULTIPLICITY_COLLAPSE;RAW_SITES_RETAINED",
                "G-M03",
            )
        )
    if method == "data-centric":
        rows.append(
            (
                "DATABASE_EVIDENCE",
                "S4_CRITICAL",
                None,
                None,
                "UNKNOWN",
                "RAW_SOURCE_EXISTS;STRUCTURED_INTERPRETATION_NOT_IMPLEMENTED;NOT_A_PARSER_DEFECT",
                "G-D02",
            )
        )
    return [
        {
            "loss_id": key,
            "requirement_id": atom,
            "severity": severity,
            "affected_count": count,
            "denominator": denom,
            "null_reason": reason if count is None else None,
            "evidence_basis": basis,
            "consequence": reason,
            "terminal": terminal,
        }
        for key, severity, count, denom, basis, reason, atom in rows
    ]


def requirements(method: str, observations: dict[str, Any], terminal: str) -> list[dict[str, Any]]:
    atoms = [*registry()["common_atoms"], *registry()["methods"][method]["atoms"]]
    rows = []
    for atom in atoms:
        metric = atom["metric"]
        disposition = "SATISFIED"
        count = observations.get(metric) if metric else None
        null_reason = None if count is not None else "PROCEDURAL_CONTRACT_CHECK;NO_SCIENTIFIC_POPULATION"
        if atom["boundary"] == "NATIVE_CONDITION":
            disposition, count, null_reason = "UNKNOWN", None, "NATIVE_CONDITION_NOT_ESTABLISHED"
        elif atom["boundary"] == "RUNNER":
            disposition, count, null_reason = "NOT_APPLICABLE", None, "RUNNER_NOT_EXECUTED"
        elif atom["boundary"] == "DATABASE":
            disposition, count, null_reason = "UNSUPPORTED", None, "NO_VALIDATED_STRUCTURED_DATABASE_INTERPRETATION"
        elif terminal != EMITTED and atom.get("requires_emission"):
            disposition, count, null_reason = "NOT_APPLICABLE", None, "TERMINAL_HAS_NO_METHOD_INPUT"
        rows.append(
            {
                "requirement_id": atom["id"],
                "disposition": disposition,
                "adapted_mandatory": atom["adapted_mandatory"],
                "boundary": atom["boundary"],
                "population": metric,
                "numerator": count,
                "denominator": count,
                "null_reason": null_reason,
                "evidence": atom["evidence"],
                "terminal": terminal,
            }
        )
    return rows


def package_manifest(
    subject: str, method: str, terminal: str, inputs: dict[str, Any], identity: dict[str, Any], paths: list[str]
) -> dict[str, Any]:
    return {
        "profile_id": PROFILE,
        "subject_id": subject,
        "method": method,
        "treatment_id": TREATMENTS[method],
        "terminal": terminal,
        "inputs": inputs,
        "implementation": identity,
        "members": sorted(paths),
        "settings": SETTINGS,
        "all_35_runnable_input_goal": "UNMET",
        "native_equivalence": "NOT_ESTABLISHED",
    }
