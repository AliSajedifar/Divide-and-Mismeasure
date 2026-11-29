"""Independent loss measurements and closed static V3 consequence policy.

Policy literals declare the permitted claim wording. Populations and fact IDs
come from raw Parser records and previously checked native evidence.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_STATIC: dict[str, dict[str, Any]] = {
    "RL-C23": {
        "native_target": "class_word_count.parquet",
        "evidence_basis": "MEASURED",
        "information_preserved": "The pre-filter TF-IDF matrix and vocabulary remain separate governed artifacts.",
        "information_missing": "Features above floor(N/2) document frequency do not contribute to semantic similarity.",
        "method_consequence": "Similarity follows the controlled RLDec column filter without renormalization.",
        "study_consequence": "Filtered vocabulary loss is measured independently of call/structural resolution.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MO2OM-OMITTED-DECLARATION-KINDS": {
        "native_target": "native simple-name rows",
        "evidence_basis": "MEASURED",
        "information_preserved": "Excluded canonical declarations remain explicit in mapping and loss evidence.",
        "information_missing": "The pinned loader's admitted top-level/static class and interface row.",
        "method_consequence": "Nested, anonymous, enum, annotation, and other "
        "rejected declarations do not become native rows.",
        "study_consequence": "Adapter entity coverage is partial whenever the "
        "Parser type universe contains rejected "
        "declaration kinds.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MO2OM-GOVERNED-COMBINED-SOURCE": {
        "native_target": "OneFileSource.java",
        "evidence_basis": "MEASURED",
        "information_preserved": "Canonical file identity, source order, "
        "qualified entity identity, exact original-line "
        "hashes, and each transformed contribution hash "
        "remain explicit in governed evidence.",
        "information_missing": "Java package declaration lines are not carried in the combined native source payload.",
        "study_consequence": "The emitted source is explicitly Parser-adapted and is not native-equivalent.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MO2OM-SCOPE-DOCUMENT-MERGE": {
        "native_target": "OneFileSource.java",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every source contribution retains its canonical "
        "file ID, safe path, hash, and exact half-open "
        "output byte range; every inserted LF gap has its "
        "own half-open output range.",
        "information_missing": "Per-file compilation-unit and document boundaries in "
        "the single combined source payload.",
        "method_consequence": "The emitted payload contains one governed document; "
        "source/file scope can be recovered only from the "
        "byte-range evidence sidecar.",
        "study_consequence": "File-local document identity must not be inferred from the combined payload alone.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MO2OM-NESTED-DECLARATION-ABSORPTION": {
        "native_target": "OneFileSource.java/native declaration rows",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every nested declaration remains "
        "byte-preserved in its governed source "
        "contribution and keeps canonical "
        "identity, nesting evidence, span, and "
        "admission/omission mapping.",
        "information_missing": "An independent top-level compilation-unit/document scope for nested declarations.",
        "method_consequence": "Nested declarations are interpreted inside "
        "the enclosing combined-source document and "
        "only the pinned loader's admitted subset can "
        "become native rows.",
        "study_consequence": "Nested rows must not be interpreted as independent source documents or packages.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MO2OM-NATIVE-ALIAS-BIJECTION": {
        "native_target": "native simple-name rows",
        "evidence_basis": "MEASURED",
        "information_preserved": "All canonical source text, canonical IDs, source "
        "order, and collision groups are retained.",
        "information_missing": "The current native loader keys top-level nodes by "
        "simple name and may overwrite a colliding entity.",
        "method_consequence": "Later loader probe must compare observed rows to "
        "this ledger and reject non-bijective mapping.",
        "study_consequence": "Canonical entity identity and preflight alias collisions remain explicit. Alias groups "
        "predict native simple-name compatibility; actual native entity parity remains unverified "
        "until a loader probe reconciles observed rows.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MSE-CURRENT-PUBLIC-INTERFACE": {
        "native_target": "future adapted runner",
        "severity": "S3_HIGH",
        "evidence_basis": "STRUCTURALLY_IMPLIED",
        "null_reason": "Current all-ones public/interface behavior has no Parser-entity denominator.",
        "information_preserved": "The current-repository adapted input boundary is named explicitly.",
        "information_missing": "Equivalence to the paper-era public/interface behavior.",
        "method_consequence": "The runner must use the registered current treatment only.",
        "study_consequence": "Do not conflate current-repository and paper-era conditions.",
        "mapping_status": "UNVERIFIED",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "HD-16": {
        "native_target": "dynamic HierDec modality",
        "severity": "S0_NONE",
        "evidence_basis": "STRUCTURALLY_IMPLIED",
        "null_reason": "The frozen Parser profile contains no runtime-trace universe.",
        "information_preserved": "The static structural and semantic modalities are explicit and aligned.",
        "information_missing": "Dynamic invocation evidence required for a native full-modality condition.",
        "method_consequence": "Only the registered static HierDec treatment can be executed.",
        "study_consequence": "No full dynamic HierDec equivalence may be claimed.",
        "mapping_status": "UNSUPPORTED",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-CARRIER-KIND-EXCLUSION": {
        "native_target": "occurrences.csv/adjacency.npz",
        "evidence_basis": "MEASURED",
        "information_preserved": "Exact reference carriers remain available with explicit kind-exclusion mappings.",
        "information_missing": "Method and constructor references do not represent selected invocation occurrences.",
        "method_consequence": "Only the declared method/constructor invocation kinds enter the graph.",
        "study_consequence": "Kind exclusions are separate from nonlocal resolution and endpoint exclusions.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-ENDPOINT-REJECTION-UNIVERSE": {
        "native_target": "occurrences.csv/adjacency.npz",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every accepted occurrence has two endpoints in the exact admitted node universe.",
        "information_missing": "Occurrences touching excluded implicit METHOD pseudo-initializers are rejected.",
        "method_consequence": "No dangling or out-of-universe endpoint reaches adjacency construction.",
        "study_consequence": "Endpoint rejection is measured separately from resolution-state exclusion.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-INITIALIZER-EXCLUSION": {
        "native_target": "nodes.csv/method-documents.jsonl/adjacency.npz",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every explicit method and every explicit or implicit constructor remains admitted.",
        "information_missing": "Language-implicit METHOD pseudo-initializers are "
        "intentionally outside the MAGNET node universe.",
        "method_consequence": "Excluded pseudo-initializers cannot become nodes, "
        "documents, occurrence endpoints, or adjacency axes.",
        "study_consequence": "Coverage reports the exact executable-universe contraction.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-DIRECTION-MULTIPLICITY-COLLAPSE": {
        "native_target": "adjacency.npz",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every directed occurrence, Parser "
        "fact, occurrence ordinal, endpoint "
        "axis ordinal, and repeated occurrence "
        "remains in occurrences.csv.",
        "information_missing": "Directed multiplicity in the binary symmetric adjacency projection.",
        "study_consequence": "MAGNET projection loss is S3_HIGH as required by the controlling closure.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-IMPLICIT-CHAIN-ABSENCE": {
        "native_target": "occurrences.csv",
        "severity": "S3_HIGH",
        "evidence_basis": "STRUCTURALLY_IMPLIED",
        "null_reason": "The Parser carrier has no separately authoritative "
        "complete implicit-constructor-chain universe.",
        "information_preserved": "Explicit resolved invocation occurrences and "
        "implicit constructor nodes are retained.",
        "information_missing": "Completeness of implicit constructor-chain edges.",
        "method_consequence": "The graph must not infer missing implicit edges.",
        "study_consequence": "Static graph completeness remains bounded by explicit Parser carriers.",
        "mapping_status": "UNVERIFIED",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-SELF-OCCURRENCE-POLICY": {
        "native_target": "adjacency.npz diagonal",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every directed self occurrence and its complete "
        "Parser provenance remains in occurrences.csv.",
        "information_missing": "Self pairs are deliberately removed from the adapted adjacency diagonal.",
        "study_consequence": "Zero-diagonal graph topology and self-call evidence remain explicitly separable.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "MAGNET-DOCUMENT-NATIVE-EMBEDDING-PARITY": {
        "native_target": "adjacency.npz and method-documents.jsonl",
        "severity": "S3_HIGH",
        "evidence_basis": "NATIVE_PARITY_UNVERIFIED",
        "information_preserved": "Canonical executable nodes, explicit "
        "directed occurrences, source spans, "
        "documents, and isolates.",
        "information_missing": "KDM/XMI semantics and the "
        "native/model-derived feature matrix; "
        "empty documents are measured "
        "explicitly.",
        "study_consequence": "Results belong only to the named "
        "Parser-FRDG static ablation and cannot be "
        "claimed as KDM-equivalent MAGNET.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-ORM-DEFAULTS": {
        "native_target": "data.json",
        "evidence_basis": "MEASURED",
        "information_preserved": "Exact explicit name members and complete contributor identities are retained.",
        "information_missing": "Provider defaults and non-name ORM members are not projected into the table document.",
        "method_consequence": "Only exact explicit table/column/key names feed data.json.",
        "study_consequence": "Provider-default semantics must not be inferred from this treatment.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-DATABASE-RELATIONSHIPS": {
        "native_target": "data.json foreignKeys",
        "severity": "S4_CRITICAL",
        "evidence_basis": "UNKNOWN",
        "null_reason": "Explicit JoinColumn tokens do not establish an authoritative "
        "runtime database relationship universe, so affected and "
        "denominator counts are unknown.",
        "information_missing": "Foreign-key target table/key, direction, constraint, "
        "multiplicity, and runtime semantics.",
        "method_consequence": "Foreign keys remain name-only Parser evidence, never inferred database edges.",
        "study_consequence": "No database-relationship equivalence or empty-relation claim may be reported.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-UNMAPPED-DATABASE-OBJECTS": {
        "native_target": "data.json",
        "severity": "S4_CRITICAL",
        "evidence_basis": "UNKNOWN",
        "null_reason": "The frozen Parser profile has no authoritative runtime database-object universe.",
        "information_preserved": "Exact explicit ORM-derived table-document evidence.",
        "information_missing": "Database objects absent from Java annotation evidence.",
        "method_consequence": "Unmapped database objects cannot be counted or invented.",
        "study_consequence": "Database completeness remains unknown.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-DATABASE-AUTHORITY": {
        "native_target": "native Data-Centric condition",
        "severity": "S4_CRITICAL",
        "evidence_basis": "UNKNOWN",
        "null_reason": "No authoritative database schema/runtime snapshot is present in the Parser export.",
        "information_preserved": "The exact Parser-derived feasibility boundary is explicit.",
        "information_missing": "Authority and completeness parity with the native database condition.",
        "method_consequence": "The artifact remains a feasibility projection.",
        "study_consequence": "Do not report it as a native database condition.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-PK-NAME-COLLISION": {
        "native_target": "data.json primaryKey",
        "evidence_basis": "MEASURED",
        "information_preserved": "Every table-scoped primary-key name and its direct Parser mapping are retained.",
        "information_missing": "A repeated primary-key name is not a globally unique database-object identity.",
        "method_consequence": "Primary keys remain table-scoped even when their names repeat globally.",
        "study_consequence": "Global identity must not be inferred from primary-key name equality.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-SAME-TABLE-ALIAS-AGGREGATION": {
        "native_target": "data.json columns/foreignKeys",
        "evidence_basis": "MEASURED",
        "information_preserved": "Column and JoinColumn occurrences retain separate ordered roles and direct mappings.",
        "information_missing": "Equal names in the same table do not establish "
        "distinct authoritative database identities.",
        "method_consequence": "Downstream name aggregation can conflate Column and JoinColumn roles.",
        "study_consequence": "Role-qualified mappings are required when interpreting equal aliases.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "DCP-NATIVE-INSERTION-ORDER": {
        "native_target": "data.json object/list insertion order",
        "severity": "S4_CRITICAL",
        "evidence_basis": "UNKNOWN",
        "null_reason": "The Parser export preserves Java semantic/source order but "
        "contains no authoritative native database insertion order "
        "for comparison.",
        "information_preserved": "One deterministic Parser-derived table and field order drives JSON and mappings.",
        "information_missing": "Authoritative native database insertion order.",
        "method_consequence": "The adapted order is reproducible but not native-order equivalent.",
        "study_consequence": "Order-sensitive downstream documents remain an explicit feasibility treatment.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "ME-R01": {
        "evidence_basis": "MEASURED",
        "information_preserved": "Every omitted canonical ID, kind, nesting state, path, and span remains mapped.",
        "information_missing": "A non-null canonical qualified name required by the native composite identity.",
        "method_consequence": "Unnamed or anonymous declarations cannot form a native record.",
        "study_consequence": "The exclusion is S3_HIGH and remains in the Parser-type coverage denominator.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "ME-R02": {
        "severity": "S0_NONE",
        "evidence_basis": "MEASURED",
        "information_preserved": "The serviceName/fullName composite is unique for every emitted row.",
        "information_missing": "No identity information is lost after the explicit qualified-name gate.",
        "method_consequence": "Each row has a bijective native composite identity.",
        "study_consequence": "Rows can be joined back to one canonical type.",
        "mapping_status": "FULL",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "ME-R03": {
        "severity": "S0_NONE",
        "evidence_basis": "MEASURED",
        "information_preserved": "Exact nonempty Parser declaration bytes, byte count, and SHA-256 are mapped per row.",
        "information_missing": "No admitted type document content is omitted.",
        "method_consequence": "A named type with absent content fails instead of being silently omitted.",
        "study_consequence": "Successful rows contain exact Parser declaration slices.",
        "mapping_status": "FULL",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "ME-R08": {
        "severity": "S0_NONE",
        "evidence_basis": "MEASURED",
        "information_preserved": "The controlled canonical type order is reused for native rows and mapping pointers.",
        "information_missing": "No row-order identity is discarded.",
        "method_consequence": "Native row ordinals are deterministic.",
        "study_consequence": "Repeated adaptation yields the same row-to-type assignment.",
        "mapping_status": "FULL",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "ME-R10": {
        "severity": "S2_MEDIUM",
        "evidence_basis": "STRUCTURALLY_IMPLIED",
        "information_preserved": "The constant NO_NAME_FOUND_0 value is explicit and schema-enforced.",
        "information_missing": "Native or learned service membership is not available at Adapter time.",
        "method_consequence": "serviceName is a treatment sentinel, not a decomposition label.",
        "study_consequence": "Do not interpret the sentinel as recovered architecture.",
        "mapping_status": "PARTIAL",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "ME-R11": {
        "native_target": "native MonoEmbed condition",
        "severity": "S3_HIGH",
        "evidence_basis": "NATIVE_PARITY_UNVERIFIED",
        "null_reason": "The native tokenizer/model condition was not executed and has no comparable "
        "Adapter-row denominator.",
        "information_preserved": "Exact documents supplied to the future adapted runner.",
        "information_missing": "Tokenizer, model asset, and embedding parity with the pinned native producer.",
        "method_consequence": "The Adapter validates documents, not model embeddings.",
        "study_consequence": "Model-facing parity remains unverified.",
        "mapping_status": "UNVERIFIED",
        "loss_scope": "NATIVE_CONDITION_FIDELITY_GAP",
    },
    "WEAK_OR_NONLOCAL_RESOLUTION_EXCLUDED": {
        "evidence_basis": "MEASURED",
        "information_missing": "A pair of canonical RESOLVED_LOCAL endpoints of the required entity kind.",
        "method_consequence": "Only exact local carrier facts can contribute to the declared numeric artifact.",
        "study_consequence": "The stated ratio applies only to this artifact's consumed fact family.",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
    "LOCAL-ENDPOINTS-ONLY": {
        "severity": "S2_MEDIUM",
        "evidence_basis": "MEASURED",
        "information_missing": "A pair of admitted RESOLVED_LOCAL endpoints for numeric contribution.",
        "method_consequence": "Weak, excluded, external, and unresolved evidence does not become a local edge.",
        "study_consequence": "The adapted matrix/graph represents explicit local static evidence only.",
    },
    "CONTROLLED_REQUIREMENT_PRESERVED": {
        "severity": "S0_NONE",
        "evidence_basis": "MEASURED",
        "information_missing": "No loss was measured for this atomic requirement.",
        "method_consequence": "The corresponding identity/order/granularity contract remains explicit.",
        "study_consequence": "This row is an atomic S0 observation, not an omission from the loss inventory.",
        "mapping_status": "FULL",
        "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
    },
}


def verify_loss_measurements(root: Path, manifest: Mapping[str, Any], oracle: Any) -> None:
    from .requirements import _ContractView
    from .scientific import native_gap_policy
    from .semantic_verification import (
        _INVOCATION_KINDS,
        _calls,
        _dcp_name,
        _fail,
        _load_object,
        _loss_rows,
        _mo2om_admitted,
        _structural,
        _utf8,
    )

    method = str(manifest["method"])
    terminal = str(manifest["terminal"])
    invalid = terminal == "INVALID_PARSER_PACKAGE"
    emitted = terminal == "EMITTED_EXPLICIT_ADAPTED_INPUT"
    generic_failure = not emitted and method != "data-centric"
    rows = _loss_rows(root)
    contract_view = _ContractView.open()
    expected_facts: dict[str, list[str]] = {}
    conditional_severity: dict[str, str] = {}
    conditional_status: dict[str, tuple[str, str]] = {}
    counts: dict[str, tuple[int | None, int | None]] = {}
    carrier_map: dict[str, list[dict[str, Any]]] = {}
    populations = {}
    if emitted and method in {"rldec", "msextractor", "hierdec"}:
        from .semantic_verification import _matrix_loss_populations

        populations = _matrix_loss_populations(oracle, method)
    if not generic_failure:
        if method in {"rldec", "msextractor", "hierdec", "magnet"}:
            calls, carriers = _calls(oracle)
            if method == "magnet":
                carrier_map["MAGNET-ENDPOINT-REJECTION-WEAK"] = carriers
                entities = [
                    e for e in oracle.entities("EXECUTABLE") if not (e.implicit and e.executable_kind == "METHOD")
                ]
                entities.sort(key=lambda e: _utf8(e.canonical_id))
                admitted_ids = {e.canonical_id for e in entities}
                accepted = [
                    c
                    for c in calls
                    if c.kind in _INVOCATION_KINDS and c.source_id in admitted_ids and c.target_id in admitted_ids
                ]
                expected_facts["MAGNET-ENDPOINT-REJECTION-UNIVERSE"] = [
                    c.relation_id
                    for c in sorted(calls, key=lambda c: _utf8(c.relation_id))
                    if c.kind in _INVOCATION_KINDS
                    and (c.source_id not in admitted_ids or c.target_id not in admitted_ids)
                ]
                expected_facts["MAGNET-CARRIER-KIND-EXCLUSION"] = [
                    c.relation_id
                    for c in sorted(calls, key=lambda c: _utf8(c.relation_id))
                    if c.kind not in _INVOCATION_KINDS
                ]
                expected_facts["MAGNET-INITIALIZER-EXCLUSION"] = [
                    e.canonical_id for e in oracle.entities("EXECUTABLE") if e.canonical_id not in admitted_ids
                ]
                expected_facts["MAGNET-DIRECTION-MULTIPLICITY-COLLAPSE"] = sorted(
                    {f for c in accepted for f in c.parser_fact_ids}, key=_utf8
                )
                expected_facts["MAGNET-SELF-OCCURRENCE-POLICY"] = sorted(
                    {f for c in accepted if c.source_id == c.target_id for f in c.parser_fact_ids}, key=_utf8
                )
                from .semantic_verification import _magnet_documents

                documents, _, _ = _magnet_documents(oracle, entities)
                expected_facts["MAGNET-DOCUMENT-NATIVE-EMBEDDING-PARITY"] = [
                    str(d["canonical_id"]) for d in documents if not d["document"]
                ]
                for req in (
                    "MAGNET-ENDPOINT-REJECTION-UNIVERSE",
                    "MAGNET-CARRIER-KIND-EXCLUSION",
                    "MAGNET-INITIALIZER-EXCLUSION",
                ):
                    conditional_severity[req] = "S3_HIGH"
                    conditional_status[req] = ("OMITTED", "FULL")
                for req in ("MAGNET-DIRECTION-MULTIPLICITY-COLLAPSE", "MAGNET-SELF-OCCURRENCE-POLICY"):
                    conditional_severity[req] = "S3_HIGH"
                    conditional_status[req] = ("PARTIAL", "FULL")
            else:
                req = {"rldec": "RL-C16-INVOCATION-CARRIER", "msextractor": "MSE-C13", "hierdec": "HD-06"}[method]
                carrier_map[req] = [r for r in carriers if r["carrier_kind"] == "METHOD_CALL"]
                if method == "rldec":
                    _, structural = _structural(oracle)
                    carrier_map["RL-C16-STRUCTURAL-CARRIER"] = structural
                    conditional_severity["RL-C23"] = "S2_MEDIUM"
                    conditional_status["RL-C23"] = ("PARTIAL", "FULL")
        elif method == "mo2om":
            types = oracle.entities("TYPE")
            admitted = _mo2om_admitted(oracle, types)
            ids = {e.canonical_id for e in admitted}
            source = _load_object(root, "source-transformation-evidence.json")["files"]
            groups = Counter(e.simple_name for e in admitted)
            expected_facts["MO2OM-OMITTED-DECLARATION-KINDS"] = [
                e.canonical_id for e in types if e.canonical_id not in ids
            ]
            expected_facts["MO2OM-SCOPE-DOCUMENT-MERGE"] = (
                [str(r["parser_file_id"]) for r in source] if len(source) > 1 else []
            )
            expected_facts["MO2OM-NESTED-DECLARATION-ABSORPTION"] = [
                e.canonical_id
                for e in types
                if oracle.details("TYPE")[e.canonical_id].get("nesting_kind") != "TOP_LEVEL"
            ]
            expected_facts["MO2OM-NATIVE-ALIAS-BIJECTION"] = sorted(
                e.canonical_id for e in admitted if groups[e.simple_name] > 1
            )
            for req in (
                "MO2OM-OMITTED-DECLARATION-KINDS",
                "MO2OM-SCOPE-DOCUMENT-MERGE",
                "MO2OM-NESTED-DECLARATION-ABSORPTION",
                "MO2OM-NATIVE-ALIAS-BIJECTION",
            ):
                conditional_severity[req] = "S3_HIGH"
                conditional_status[req] = ("PARTIAL", "FULL")
            conditional_status["MO2OM-OMITTED-DECLARATION-KINDS"] = ("OMITTED", "FULL")
            conditional_status["MO2OM-NATIVE-ALIAS-BIJECTION"] = ("COLLISION", "FULL")
            conditional_severity["MO2OM-GOVERNED-COMBINED-SOURCE"] = "S1_LOW"
            conditional_status["MO2OM-GOVERNED-COMBINED-SOURCE"] = ("PARTIAL", "FULL")
        elif method == "monoembed":
            expected_facts["ME-R01"] = [
                e.canonical_id for e in oracle.entities("TYPE") if not e.qualified_name or not e.qualified_name.strip()
            ]
            conditional_severity["ME-R01"] = "S3_HIGH"
            conditional_status["ME-R01"] = ("OMITTED", "FULL")
        elif method == "data-centric":
            inventory = _load_object(root, "dcp-evidence-inventory.json")
            annotations = {r["id"]: r for r in oracle.family("annotation_facts")}
            evaluated: list[str] = []
            joins: list[str] = []
            primary = []
            primary_names = []
            for gate in inventory["gates"]:
                evaluated.extend(
                    r["annotation_id"] for key in ("entity_annotations", "table_annotations") for r in gate[key]
                )
                for field in gate["fields"]:
                    evaluated.extend(
                        r["annotation_id"]
                        for key in ("column_annotations", "join_column_annotations", "id_annotations")
                        for r in field[key]
                    )
                    columns = [
                        r for r in field["column_annotations"] if _dcp_name(annotations[r["annotation_id"]]) is not None
                    ]
                    joins.extend(
                        r["annotation_id"]
                        for r in field["join_column_annotations"]
                        if _dcp_name(annotations[r["annotation_id"]]) is not None
                    )
                    if len(columns) == 1 and len(field["id_annotations"]) == 1:
                        primary.extend([field["id_annotations"][0]["annotation_id"], columns[0]["annotation_id"]])
                        pair = _dcp_name(annotations[columns[0]["annotation_id"]])
                        assert pair is not None
                        primary_names.append(pair[0])
            unique = list(dict.fromkeys(evaluated))
            suppressed = []
            affected = 0
            total = 0
            for identifier in unique:
                members = annotations[identifier].get("member_values", [])
                total += len(members)
                n = sum(r.get("origin") == "DEFAULT" or r.get("member_name") != "name" for r in members)
                if n:
                    suppressed.append(identifier)
                    affected += n
            expected_facts.update(
                {
                    "DCP-ORM-DEFAULTS": suppressed,
                    "DCP-DATABASE-RELATIONSHIPS": joins,
                    "DCP-PK-NAME-COLLISION": primary,
                    "DCP-SAME-TABLE-ALIAS-AGGREGATION": joins,
                }
            )
            counts["DCP-ORM-DEFAULTS"] = (affected, total)
            for req in ("DCP-ORM-DEFAULTS", "DCP-PK-NAME-COLLISION", "DCP-SAME-TABLE-ALIAS-AGGREGATION"):
                conditional_severity[req] = "S2_MEDIUM" if req == "DCP-ORM-DEFAULTS" else "S3_HIGH"
                conditional_status[req] = (
                    "PARTIAL" if emitted else "UNSUPPORTED",
                    "FULL" if emitted else "UNSUPPORTED",
                )
    for req, carriers in carrier_map.items():
        excluded = [r for r in carriers if r["resolution_status"] != "RESOLVED_LOCAL"]
        expected_facts[req] = [str(r["id"]) for r in carriers if r["resolution_status"] != "RESOLVED_LOCAL"]
        counts[req] = (len(excluded), len(carriers))
    for row in rows:
        req = str(row["native_requirement_id"])
        kind = str(row["loss_type"])
        expected = dict(_STATIC.get(req, _STATIC.get(kind, {})))
        affected = row["affected_count"]
        denominator = row["denominator"]
        native = kind == "NATIVE_CONDITION_FIDELITY_GAP"
        if native:
            policy = native_gap_policy(method, terminal)
            expected = {
                "affected_count": None,
                "denominator": None,
                "parser_fact_ids": [],
                "severity": policy.severity,
                "evidence_basis": policy.evidence_basis,
                "loss_scope": "NATIVE_CONDITION_FIDELITY_GAP",
                "mapping_status": "UNSUPPORTED" if terminal == "UNSUPPORTED_MANDATORY_EVIDENCE" else "UNVERIFIED",
                "native_target": "pinned current-repository native scientific input condition",
                "null_reason": "The native producer universe was not generated and compared; affected and denominator counts are therefore unknown and must remain null.",
                "information_missing": policy.reason,
            }
        elif generic_failure or invalid:
            atom = contract_view.atom_for_loss(method, req, kind)
            expected = {
                "affected_count": None,
                "denominator": None,
                "parser_fact_ids": [],
                "severity": atom["severity_rule"],
                "evidence_basis": "UNKNOWN",
                "mapping_status": "UNSUPPORTED",
                "loss_scope": "PARSER_TO_TREATMENT_PROJECTION",
                "native_target": f"unmaterialized native requirement {req}",
                "null_reason": "The invalid Parser package prevented establishment of this requirement's affected and denominator counts."
                if invalid
                else "The governed terminal occurred before this requirement's affected and denominator counts could be established.",
            }
        else:
            expected["parser_fact_ids"] = expected_facts.get(req, [])
            expected.setdefault("mapping_status", "PARTIAL")
            expected.setdefault("loss_scope", "PARSER_TO_TREATMENT_PROJECTION")
            if req in counts:
                expected["affected_count"], expected["denominator"] = counts[req]
            if req in carrier_map:
                assert isinstance(affected, int) and isinstance(denominator, int)
                expected["severity"] = (
                    "S0_NONE" if affected == 0 else contract_view.atom_for_loss(method, req, kind)["severity_rule"]
                )
                expected["mapping_status"] = "PARTIAL" if affected else "FULL"
                expected["native_target"] = {
                    "rldec": "class_interactions.parquet",
                    "msextractor": "class_calls.parquet",
                    "hierdec": "structural/class_calls.npy",
                    "magnet": "occurrences.csv/adjacency.npz",
                }[method]
            if req in conditional_severity:
                expected["severity"] = conditional_severity[req] if affected else "S0_NONE"
            if req in conditional_status:
                expected["mapping_status"] = conditional_status[req][0 if affected else 1]
            if kind in {
                "CONTROLLED_REQUIREMENT_PRESERVED",
                "NATIVE_DOCUMENT_CORPUS_UNVERIFIED",
                "METHOD_CALL_COVERAGE",
            }:
                selector = str(contract_view.atom_for_loss(method, req, kind)["evidence_selector"])
                count, population, source_ids = populations[selector]
                unknown = population is None
                expected.update(
                    {
                        "affected_count": count,
                        "denominator": population,
                        "parser_fact_ids": sorted(set(source_ids), key=_utf8),
                        "severity": "S3_HIGH" if unknown or count else "S0_NONE",
                        "evidence_basis": "NATIVE_PARITY_UNVERIFIED" if unknown else "MEASURED",
                        "mapping_status": "UNVERIFIED" if unknown else "PARTIAL" if count else "FULL",
                        "loss_scope": "NATIVE_CONDITION_FIDELITY_GAP" if unknown else "PARSER_TO_TREATMENT_PROJECTION",
                        "null_reason": "The native document corpus was not generated or compared; its population and losses are unknown."
                        if unknown
                        else None,
                        "information_preserved": f"Bound population {selector}; source identities and adapted values are independently checked.",
                        "information_missing": "Native document-composition parity is unknown."
                        if unknown
                        else "Nonlocal or weak METHOD_CALL carriers."
                        if count
                        else "No loss measured in this bound population.",
                        "method_consequence": "Counts describe the declared population only.",
                        "study_consequence": "Adapted projection quality and native-condition fidelity remain separate.",
                    }
                )
                expected["native_target"] = {
                    "rldec": "RLDec adapted matrices",
                    "msextractor": "MSExtractor adapted matrices",
                    "hierdec": "HierDec static modalities",
                }[method]
            if method == "monoembed" and req != "ME-R11":
                expected["native_target"] = str(Path("analysis") / manifest["subject"]["subject_id"] / "typeData.json")
            if method == "data-centric" and req not in conditional_status:
                expected["mapping_status"] = "PARTIAL" if emitted else "UNSUPPORTED"
            if expected.get("null_reason") is not None:
                expected["affected_count"] = None
                expected["denominator"] = None
            else:
                expected["null_reason"] = None
        for field, value in expected.items():
            if row.get(field) != value:
                _fail(f"loss {req} {field} contradicts independent measurement/policy: {row.get(field)!r} != {value!r}")
