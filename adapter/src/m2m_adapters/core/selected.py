"""Explicit r10 run-1 intake; never an emulated ten-subject export.

The two pinned producer indexes are discovery/custody inputs, not semantic
receipts. Every load replays selected bytes and the existing streaming schema
validators. No path from an unselected package or historical lineage is opened.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .contracts import BASE_SCHEMA_SHA256, EXTENSION_SCHEMA_SHA256, PROFILE_ID, ParserPackageError, SubjectContract

INPUT_MODE = "r10-selected-packages-v1"
PROVENANCE_CONTRACT = "m2m-r10-selected-parser-provenance-v2"
INDEX_SHA256 = "5b49d1dd6c778f6f4d5e6a9aa491ee58cbe8ff62b11e96f171828ea688547a80"
REPEATABILITY_SHA256 = "e7141e3d31396ca0fd89f558b5ff17f72356e29cd745550b289d6dd50ea35e8c"
PARSER_GATE = "JAVA_TEN_SUBJECT_VALIDATED_PARSER_V2_COMPLETE"
CAMPAIGN_GATE = "JAVA_PARSER_V2_R10_SEMANTIC_CAMPAIGN_COMPLETE_READY_FOR_DERIVATION_AUTHORIZATION"
IMPLEMENTATION = {
    "commit": "4237f8b8a9e66555856f71f6597d8d8da07df40a",
    "tree": "22f5bebaadf8297b4e23ea429a23bc194e5bc212",
    "runtime_artifact_set_sha256": "d8d71b34ff684971041980508cdd8e484353d0da31cdc9ae77f8332c8bd3e9ec",
}
REQUIRED_ROLES = {
    "CANONICAL_SCIENTIFIC_PAYLOAD": "canonical_bundle_path",
    "JAVA_STATIC_SEMANTICS_EXTENSION": "java_extension_path",
    "EVIDENCE_SIDECAR": "evidence_sidecar_path",
    "JAVA_PATH_SCOPE_LEDGER": "path_scope_ledger_path",
    "NATIVE_COVERAGE_LOSS_RECORD": "coverage_loss_record_path",
    "IMMUTABLE_EXECUTION_RECORD": "execution_record_path",
    "EXECUTION_TELEMETRY": "execution_telemetry_path",
    "SEMANTIC_REFERENTIAL_INTEGRITY_REPORT": "referential_integrity_path",
}


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise ParserPackageError(f"selected r10 intake: {message}")


def _hash(path: Path) -> tuple[int, str]:
    from .custody import assert_no_reparse_ancestors

    assert_no_reparse_ancestors(path)
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            size += len(block)
            digest.update(block)
    return size, digest.hexdigest()


def _one(rows: list[dict[str, Any]], key: str, value: str) -> dict[str, Any]:
    found = [row for row in rows if row.get(key) == value]
    _check(len(found) == 1, f"not unique: {key}={value}")
    return found[0]


class SelectedPackageContext:
    """One selection, one active subject; independently instantiated by verifier."""

    def __init__(self, root: Path) -> None:
        from .custody import EXPECTED_MONOLITHS, _ValidatorBundle, assert_no_reparse_ancestors, load_json_strict, safe_declared_path
        from .profile import _data_path
        from .r10_occurrences import SCHEMA_FILE, SCHEMA_SHA256, composed_schema

        assert_no_reparse_ancestors(root)
        self.root = root.resolve(strict=True)
        self.dependencies: dict[Path, tuple[int, str]] = {}
        binding_path = safe_declared_path(self.root, "selected-packages.json")
        self.dependencies[binding_path] = _hash(binding_path)
        binding = load_json_strict(binding_path)
        required = {"schema_version", "role", "subjects", "resources"}
        _check(set(binding) in (required, required | {"package_store"}), "binding fields differ")
        self.package_store = None
        if "package_store" in binding:
            store = Path(binding["package_store"])
            _check(store.is_absolute(), "package_store must be explicit and absolute")
            assert_no_reparse_ancestors(store)
            self.package_store = store.resolve(strict=True)
            _check(self.package_store.is_dir(), "package_store is not a directory")
        _check(binding["schema_version"] == INPUT_MODE, "wrong binding version")
        _check(binding["role"] == "ADAPTER_OWNED_SELECTED_PACKAGE_BINDING", "wrong binding role")
        _check(binding["subjects"] == list(EXPECTED_MONOLITHS), "selection must be the exact five monoliths")
        self.binding = binding
        self.index = self._local_json("index.json", INDEX_SHA256)
        repeatability = self._local_json("repeatability.json", REPEATABILITY_SHA256)
        _check(self.index.get("gate") == PARSER_GATE, "wrong Parser gate")
        _check(self.index.get("campaign_gate") == CAMPAIGN_GATE, "wrong campaign gate")
        _check(self.index.get("status") == "PASS", "index not PASS")
        _check(self.index.get("implementation") == IMPLEMENTATION, "wrong implementation pins")
        self.rows: dict[str, dict[str, Any]] = {}
        for subject_id in EXPECTED_MONOLITHS:
            row = _one(self.index["subjects"], "subject_id", subject_id)
            repeated = _one(repeatability["subjects"], "subject_id", subject_id)
            _check(row.get("route") == "STAGE7_MONOLITH", "selected subject is not a monolith")
            _check(row.get("final_integrity_status") == "PASS" and row.get("silent_loss") == 0, "index integrity")
            selected = row["selected_predecessor"]
            execution = f"execution:{subject_id}-final-r10-1"
            _check(selected.get("execution_id") == execution, "selection is not run 1")
            package = _one(row["packages"], "execution_id", execution)
            _check(package.get("ledger_terminal_state") == "PUBLISHED", "selected package not PUBLISHED")
            for key in ("package_root", "package_manifest_sha256", "package_integrity_sha256"):
                _check(selected.get(key) == package.get(key), f"selection mismatch: {key}")
            _check(repeated.get("canonical_repeatability") == "BYTE_IDENTICAL", "repeatability not established")
            _check(repeated.get("unexpected_differing_members") == [], "unexpected repeatability differences")
            for key in ("canonical_bundle_sha256", "java_extension_sha256"):
                _check(row.get(key) == repeated.get(key) == package.get(key), f"repeatability hash: {key}")
                _check(all(p.get(key) == row[key] for p in row["packages"]), f"indexed repetitions differ: {key}")
            self.rows[subject_id] = row
        resources = binding["resources"]
        _check(
            set(resources) == {"base_schema", "extension_schema", "authority", "approval", "registry"}, "resource roles"
        )
        controls = self.index["immutable_controls"]
        expected = {
            "base_schema": BASE_SCHEMA_SHA256,
            "extension_schema": EXTENSION_SCHEMA_SHA256,
            "authority": controls["semantic_authority_sha256"],
            "approval": controls["semantic_approval_sha256"],
            "registry": controls["registry_sha256"],
        }
        self.resources: dict[str, Path] = {}
        documents = {}
        for role, digest in expected.items():
            resource = resources[role]
            _check(set(resource) == {"path", "sha256"}, "resource fields")
            _check(resource["sha256"] == digest, f"wrong {role} pin")
            path = Path(resource["path"])
            _check(path.is_absolute(), "resource path must be explicit and absolute")
            self._authenticate(path, digest)
            self.resources[role] = path.resolve(strict=True)
            documents[role] = load_json_strict(path)
        authority, approval = documents["authority"], documents["approval"]
        _check(authority.get("campaign_id") == self.index.get("campaign_id"), "authority campaign")
        for key in ("commit", "tree"):
            _check(authority["implementation"].get(key) == IMPLEMENTATION[key], f"authority {key}")
            _check(approval.get(f"implementation_{key}") == IMPLEMENTATION[key], f"approval {key}")
        _check(approval.get("authority_file_sha256") == expected["authority"], "approval authority binding")
        _check(approval.get("registry_sha256") == expected["registry"], "approval registry binding")
        _check(
            approval.get("decision") == "APPROVE_FINALIZED_CAMPAIGN_AUTHORITY_FOR_DECLARED_EXECUTION_PLAN",
            "approval decision",
        )
        for role, digest in (("BASE_SCHEMA", BASE_SCHEMA_SHA256), ("JAVA_EXTENSION", EXTENSION_SCHEMA_SHA256)):
            _check(_one(authority["representations"], "role", role).get("sha256") == digest, "authority schema binding")
        self.authority = authority
        self.base_schema = documents["base_schema"]
        self.extension_schema = documents["extension_schema"]
        annotation_path = _data_path("schemas", SCHEMA_FILE)
        self._authenticate(annotation_path, SCHEMA_SHA256)
        annotation_schema = load_json_strict(annotation_path)
        self.validators = _ValidatorBundle(
            self.base_schema,
            self.extension_schema,
            authenticated_sha256=(BASE_SCHEMA_SHA256, EXTENSION_SCHEMA_SHA256),
            annotation_schema=composed_schema(self.base_schema, annotation_schema),
        )
        self._control_dependencies = dict(self.dependencies)

    @classmethod
    def open(cls, root: str | Path) -> SelectedPackageContext:
        return cls(Path(root))

    def _authenticate(self, path: Path, digest: str, size: int | None = None) -> None:
        from .custody import _require_sha256

        _require_sha256(digest, str(path))
        actual = _hash(path)
        _check(actual[1] == digest and (size is None or actual[0] == size), f"member size/hash mismatch: {path}")
        self.dependencies[path.resolve(strict=True)] = actual

    def _local_json(self, name: str, digest: str) -> dict[str, Any]:
        from .custody import load_json_strict, safe_declared_path

        path = safe_declared_path(self.root, name)
        self._authenticate(path, digest)
        return load_json_strict(path)

    def check_current(self) -> None:
        for path, expected in self.dependencies.items():
            _check(_hash(path) == expected, f"authenticated bytes changed: {path}")

    def load_subject(self, subject_id: str) -> SubjectContract:
        from .custody import EXPECTED_MONOLITHS, _PACKAGE_DIGEST_POLICY, _PACKAGE_MANIFEST_POLICY, _PACKAGE_SET_POLICY, _require_sha256, _validate_canonical_bundle_streaming, _validate_extension_wrapper_streaming, assert_no_reparse_ancestors, load_json_strict, normalize_relative_path, safe_declared_path
        from .r10_occurrences import CONTRACT as OCCURRENCE_CONTRACT, SCHEMA_SHA256, validate_occurrences
        from .serialization import canonical_json_bytes
        from .streaming import iter_json_items

        _check(subject_id in self.rows, "subject outside selected scope")
        self.dependencies = dict(self._control_dependencies)
        self.check_current()
        row = self.rows[subject_id]
        package = _one(row["packages"], "execution_id", f"execution:{subject_id}-final-r10-1")
        recorded_root = Path(package["package_root"])
        _check(recorded_root.is_absolute(), "indexed package root must be absolute")
        root = recorded_root
        if self.package_store is not None:
            root = safe_declared_path(self.package_store, f"{subject_id}/{row['revision']}/execution_{subject_id}-final-r10-1", require_file=False)
        assert_no_reparse_ancestors(root)
        root = root.resolve(strict=True)
        _check(root.name == f"execution_{subject_id}-final-r10-1", "wrong package root")
        _check(root.parent.name == row["revision"] and root.parent.parent.name == subject_id, "root identity")
        manifest_path = safe_declared_path(root, "package-manifest.json")
        integrity_path = safe_declared_path(root, "package-integrity.json")
        self._authenticate(manifest_path, package["package_manifest_sha256"])
        self._authenticate(integrity_path, package["package_integrity_sha256"])
        package_manifest = load_json_strict(manifest_path)
        integrity = load_json_strict(integrity_path)
        _check(package_manifest.get("manifest_version") == "final-scientific-package-v2", "manifest version")
        _check(package_manifest.get("digest_policy") == _PACKAGE_DIGEST_POLICY, "member digest policy")
        semantic: dict[str, Any] = {"primary_repetition": 1}
        paths: set[str] = set()
        roles: dict[str, str] = {}
        total = manifest_path.stat().st_size + integrity_path.stat().st_size
        for member in package_manifest["members"]:
            name = normalize_relative_path(member["path"])
            _check(
                name.casefold() not in paths and name not in {"package-manifest.json", "package-integrity.json"},
                "duplicate/control payload",
            )
            paths.add(name.casefold())
            path = safe_declared_path(root, name)
            self._authenticate(path, member["sha256"], member["bytes"])
            total += member["bytes"]
            role = member.get("role")
            _check(isinstance(role, str) and bool(role), "missing member role")
            if role in REQUIRED_ROLES:
                _check(role not in roles, f"duplicate required role: {role}")
                roles[role] = name
                semantic[REQUIRED_ROLES[role]] = name
        _check(set(roles) == set(REQUIRED_ROLES), "missing required data role")
        observed = {entry.name.casefold() for entry in root.iterdir()}
        _check(observed == paths | {"package-manifest.json", "package-integrity.json"}, "package membership mismatch")
        _check(
            len(paths) + 2 == package["package_member_count"] and total == package["package_bytes"],
            "indexed package count/bytes",
        )
        _check(integrity.get("integrity_version") == "final-scientific-package-v2", "integrity version")
        _check(integrity.get("manifest_digest") == package["package_manifest_sha256"], "manifest digest")
        _check(integrity.get("manifest_digest_policy") == _PACKAGE_MANIFEST_POLICY, "manifest digest policy")
        _check(integrity.get("package_set_digest_policy") == _PACKAGE_SET_POLICY, "set digest policy")
        for key in (
            "package_set_digest",
            "content_seal",
            "custody_seal",
            "source_classpath_runtime_pre_digest",
            "source_classpath_runtime_post_digest",
        ):
            _require_sha256(integrity.get(key), key)
        _check(
            integrity["source_classpath_runtime_pre_digest"] == integrity["source_classpath_runtime_post_digest"],
            "input seal drift",
        )
        validators = integrity.get("validator_results")
        _check(
            isinstance(validators, dict) and bool(validators) and all(v == "PASS" for v in validators.values()),
            "package validators",
        )
        record = load_json_strict(root / semantic["execution_record_path"])
        controls = self.index["immutable_controls"]
        for key, prefix in (
            ("authority", "semantic_authority"),
            ("approval", "semantic_approval"),
            ("registry", "registry"),
        ):
            _check(
                record.get(f"{key}_sha256") == integrity.get(f"{key}_sha256") == controls[f"{prefix}_sha256"],
                f"{key} hash",
            )
            _check(record.get(f"{key}_path") == controls[f"{prefix}_path"], f"{key} path")
        _check(
            record.get("subject_id") == subject_id and record.get("execution_id") == package["execution_id"],
            "execution identity",
        )
        # Both locators are authenticated statements of the original publication.
        # A relocated copy has its own physical directory and the same signed members.
        _check(Path(record.get("create_once_root", "")) == recorded_root, "execution root")
        _check(record.get("lifecycle_state_at_publication") == "PUBLISHED", "execution not PUBLISHED")
        _check(record.get("final_result") == "VALIDATED_FOR_ATOMIC_PUBLICATION", "execution validation state")
        _check(record.get("java_extension_schema_sha256") == EXTENSION_SCHEMA_SHA256, "execution schema pin")
        execution = load_json_strict(safe_declared_path(root, "execution-manifest.json"))
        _check(
            execution.get("executionId") == package["execution_id"] and execution.get("repetition") == 1,
            "execution manifest identity",
        )
        _check(
            execution.get("variantId") == row["revision"]
            and execution["executionControls"].get("subjectCommit") == row["revision"],
            "execution revision",
        )
        subject_authority = _one(self.authority["subjects"], "subject_id", subject_id)
        _check(
            subject_authority.get("revision") == row["revision"] and subject_authority.get("tree") == row["tree"],
            "authority revision/tree",
        )
        canonical = root / semantic["canonical_bundle_path"]
        extension = root / semantic["java_extension_path"]
        for path, key, index_key in (
            (canonical, "canonical_sha256", "canonical_bundle_sha256"),
            (extension, "extension_sha256", "java_extension_sha256"),
        ):
            semantic[key] = self.dependencies[path.resolve()][1]
            _check(semantic[key] == package[index_key], f"payload role/index mismatch: {key}")
        semantic.update(package_manifest_path="package-manifest.json", package_integrity_path="package-integrity.json")
        repositories = list(iter_json_items(canonical, "repository_snapshots"))
        _check(len(repositories) == 1, "canonical repository cardinality")
        repository = repositories[0]
        # Preserve the literal canonical repository key. Authority URLs are a
        # different representation and are never used to repair this identity.
        _check(repository.get("revision") == row["revision"], "canonical repository revision")
        manifest: dict[str, Any] = {
            "contract_version": INPUT_MODE,
            "profile_id": PROFILE_ID,
            "subject_id": subject_id,
            "display_name": subject_id,
            "system_kind": "MONOLITH",
            "repository_identity": repository["repository_key"],
            "repository_revision": row["revision"],
            "repository_tree": row["tree"],
            "semantic": semantic,
            "available_fact_families": sorted(
                set(self.base_schema["required"])
                | {
                    "declarations",
                    "structural_relations",
                    "annotation_targets",
                    "invocation_details",
                    "native_candidate_universe",
                    "generated_source_provenance",
                    "coverage_families",
                    "requirement_refs",
                }
            ),
        }
        canonical_report = _validate_canonical_bundle_streaming(
            canonical, self.base_schema, self.extension_schema, manifest, bundle=self.validators
        )
        extension_report = _validate_extension_wrapper_streaming(
            extension, self.base_schema, self.extension_schema, manifest, canonical_report, bundle=self.validators
        )
        manifest["selected_parser_identity"] = {
            "provenance_contract": PROVENANCE_CONTRACT,
            "input_mode": INPUT_MODE,
            "profile_id": PROFILE_ID,
            "parser_gate": PARSER_GATE,
            "campaign_gate": CAMPAIGN_GATE,
            "historical_comparison": "NOT_APPLICABLE",
            "primary_repetition": 1,
            "execution_id": package["execution_id"],
            "selection_sha256": hashlib.sha256(canonical_json_bytes(list(EXPECTED_MONOLITHS))).hexdigest(),
            "index_sha256": INDEX_SHA256,
            "repeatability_sha256": REPEATABILITY_SHA256,
            "package_manifest_sha256": package["package_manifest_sha256"],
            "package_integrity_sha256": package["package_integrity_sha256"],
            "canonical_sha256": semantic["canonical_sha256"],
            "extension_sha256": semantic["extension_sha256"],
            "base_schema_sha256": BASE_SCHEMA_SHA256,
            "extension_schema_sha256": EXTENSION_SCHEMA_SHA256,
            "annotation_occurrence_schema_sha256": SCHEMA_SHA256,
            "occurrence_validation_contract": OCCURRENCE_CONTRACT,
            "implementation": dict(IMPLEMENTATION),
            "controls": {
                key: self.dependencies[path][1]
                for key, path in self.resources.items()
                if key in {"authority", "approval", "registry"}
            },
        }
        self.check_current()
        contract = SubjectContract(
            root=root,
            catalog={"role": "ADAPTER_OWNED_SELECTED_PACKAGE_BINDING"},
            catalog_entry={"subject_id": subject_id},
            manifest=manifest,
            canonical_path=canonical,
            extension_path=extension,
            package_manifest_path=manifest_path,
            package_integrity_path=integrity_path,
            base_schema_path=self.resources["base_schema"],
            extension_schema_path=self.resources["extension_schema"],
            export_integrity={
                "input_mode": INPUT_MODE,
                "export_status": "NOT_APPLICABLE",
                "canonical_schema_validation": canonical_report,
                "extension_schema_validation": extension_report,
                "opaque_seals_rederived": False,
            },
        )
        contract.export_integrity["annotation_occurrence_validation"] = validate_occurrences(contract)
        self.check_current()
        return contract


def open_input_context(root: str | Path, input_mode: str = "export-v1") -> Any:
    if input_mode == "common-bundle-v1":
        from .common_input import CommonPackageContext

        return CommonPackageContext.open(root)
    if input_mode == INPUT_MODE:
        return SelectedPackageContext.open(root)
    _check(input_mode == "export-v1", "unknown public input mode")
    from .custody import ExportContext

    return ExportContext.open(root)
