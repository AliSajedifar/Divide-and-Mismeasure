"""One-subject, exact-byte relocated Java intake using existing core validators.

The producer selection is read through its explicit relocation map. No historical
cache fallback, new extraction, method writer, or seven-method registry is used.
"""

from ..resources import DATA
from pathlib import Path

from ..core import custody
from ..core.contracts import BASE_SCHEMA_SHA256, EXTENSION_SCHEMA_SHA256, PROFILE_ID
from ..core.producer_snapshot import file_identity
from ..core.r10_occurrences import SCHEMA_FILE, SCHEMA_SHA256, composed_schema
from ..core.streaming import stream_top_level
from .consumer import require


def unique(rows, key, *, mirrors=False):
    result = {}
    for row in rows:
        ident = row.get(key)
        require(isinstance(ident, str) and ident, "missing identity: " + key)
        if ident in result:
            require(mirrors and result[ident] == row, "duplicate/conflicting identity: " + ident)
        else:
            result[ident] = row
    return result


class Intake:
    def __init__(self, input_dir, profile, controls):
        self.root = Path(input_dir).resolve(strict=True)
        self.dependencies = {}
        self.profile = profile
        delivery = Path(controls["delivery_root"]).resolve(strict=True)
        relocation = self.checked(Path(controls["relocation_map"]), controls["relocation_map_sha256"])
        records = list(relocation["files"].values())

        def relocated(original, expected):
            rows = [
                r for r in records if r["original_locator"] == original and r["original_identity"]["sha256"] == expected
            ]
            require(len(rows) == 1, "ambiguous/missing exact relocation: " + original)
            row = rows[0]
            path = custody.safe_declared_path(delivery, row["destination_relative_path"])
            require(file_identity(path) == row["original_identity"], "relocated bytes changed: " + str(path))
            self.dependencies[path] = file_identity(path)
            return path

        index = self.checked(Path(controls["index"]), controls["index_sha256"])
        selected = self.checked(Path(controls["selected_packages"]), controls["selected_packages_sha256"])
        repeat = self.checked(Path(controls["repeatability"]), controls["repeatability_sha256"])
        require(index["status"] == "PASS" and index["profile_id"] == PROFILE_ID, "unaccepted Java selection")
        require(index["implementation"] == profile["producer"], "producer identity conflict")
        row = unique(index["subjects"], "subject_id")[profile["subject_id"]]
        require((row["revision"], row["tree"]) == (profile["commit"], profile["tree"]), "subject revision/tree")
        package = unique(row["packages"], "execution_id")[row["selected_predecessor"]["execution_id"]]
        require(package["execution_id"] == profile["execution_id"], "wrong selected execution")
        require(
            package["ledger_terminal_state"] == "PUBLISHED" and row["silent_loss"] == 0, "unpublished/lossy package"
        )
        for key in ("package_root", "package_manifest_sha256", "package_integrity_sha256"):
            require(package[key] == row["selected_predecessor"][key], "selection disagreement: " + key)
        repeated = unique(repeat["subjects"], "subject_id")[profile["subject_id"]]
        require(
            repeated["canonical_repeatability"] == "BYTE_IDENTICAL" and not repeated["unexpected_differing_members"],
            "repeatability control",
        )
        for key in ("canonical_bundle_sha256", "java_extension_sha256"):
            require(package[key] == row[key] == repeated[key] == profile[key], "selected payload disagreement")
        resources = {}
        resource_paths = {}
        for role, spec in selected["resources"].items():
            p = relocated(spec["path"], spec["sha256"])
            resources[role] = self.checked(p, spec["sha256"])
            resource_paths[role] = str(p)
        require(selected["resources"]["base_schema"]["sha256"] == BASE_SCHEMA_SHA256, "base schema pin")
        require(selected["resources"]["extension_schema"]["sha256"] == EXTENSION_SCHEMA_SHA256, "extension schema pin")
        authority, approval = resources["authority"], resources["approval"]
        require(authority["implementation"]["commit"] == profile["producer"]["commit"], "authority producer")
        subject = unique(authority["subjects"], "subject_id")[profile["subject_id"]]
        require(subject["revision"] == profile["commit"] and subject["tree"] == profile["tree"], "authority subject")
        require(
            approval["decision"] == "APPROVE_FINALIZED_CAMPAIGN_AUTHORITY_FOR_DECLARED_EXECUTION_PLAN",
            "approval decision",
        )
        require(approval["authority_file_sha256"] == selected["resources"]["authority"]["sha256"], "authority approval")
        self.manifest = self.checked(self.root / "package-manifest.json", package["package_manifest_sha256"])
        integrity = self.checked(self.root / "package-integrity.json", package["package_integrity_sha256"])
        require(self.manifest["digest_policy"] == custody._PACKAGE_DIGEST_POLICY, "package digest policy")
        require(integrity["manifest_digest"] == package["package_manifest_sha256"], "package manifest binding")
        require(
            integrity["manifest_digest_policy"] == custody._PACKAGE_MANIFEST_POLICY
            and integrity["package_set_digest_policy"] == custody._PACKAGE_SET_POLICY,
            "outer digest policy",
        )
        members = unique(self.manifest["members"], "path")
        require(len({n.casefold() for n in members}) == len(members), "case-colliding members")
        names = set(members) | {"package-manifest.json", "package-integrity.json"}
        require({p.name for p in self.root.iterdir()} == names, "package membership mismatch")
        for name in names:
            expected = (
                members[name]["sha256"]
                if name in members
                else package[
                    "package_manifest_sha256" if name == "package-manifest.json" else "package_integrity_sha256"
                ]
            )
            original = str(Path(package["package_root"]) / name)
            p = relocated(original, expected)
            require(p.resolve() == (self.root / name).resolve(), "relocation selected a different input")
            if name in members:
                require(file_identity(p) == {k: members[name][k] for k in ("bytes", "sha256")}, "payload size/hash")
        require(
            len(names) == package["package_member_count"]
            and sum((self.root / n).stat().st_size for n in names) == package["package_bytes"],
            "package totals",
        )
        require(all(v == "PASS" for v in integrity["validator_results"].values()), "retained producer validators")
        require(
            integrity["source_classpath_runtime_pre_digest"] == integrity["source_classpath_runtime_post_digest"],
            "source seal drift",
        )
        required_roles = {"CANONICAL_SCIENTIFIC_PAYLOAD", "JAVA_STATIC_SEMANTICS_EXTENSION"}
        roles = unique([m for m in self.manifest["members"] if m["role"] in required_roles], "role")
        self.canonical = self.root / roles["CANONICAL_SCIENTIFIC_PAYLOAD"]["path"]
        self.extension = self.root / roles["JAVA_STATIC_SEMANTICS_EXTENSION"]["path"]
        execution = custody.load_json_strict(self.root / "execution-manifest.json")
        record = custody.load_json_strict(self.root / "execution-record.json")
        require(
            execution["repetition"] == 1
            and execution["executionId"] == package["execution_id"]
            and record["execution_id"] == package["execution_id"],
            "run-1 identity",
        )
        require(
            execution["executionControls"]["subjectCommit"] == profile["commit"]
            and record["create_once_root"] == package["package_root"],
            "subject/custody root binding",
        )
        require(
            record["lifecycle_state_at_publication"] == "PUBLISHED"
            and record["final_result"] == "VALIDATED_FOR_ATOMIC_PUBLICATION",
            "publication state",
        )
        for role in ("authority", "approval", "registry"):
            require(
                record[role + "_sha256"] == integrity[role + "_sha256"] == selected["resources"][role]["sha256"],
                "control binding",
            )
        self.base = resources["base_schema"]
        annotation_path = DATA / "schemas" / SCHEMA_FILE
        annotation = self.checked(annotation_path, SCHEMA_SHA256)
        self.validators = custody._ValidatorBundle(
            self.base,
            resources["extension_schema"],
            authenticated_sha256=(BASE_SCHEMA_SHA256, EXTENSION_SCHEMA_SHA256),
            annotation_schema=composed_schema(self.base, annotation),
        )
        self.binding = dict(
            subject_id=profile["subject_id"],
            commit=profile["commit"],
            tree=profile["tree"],
            root=profile["source_root"],
            producer=index["implementation"],
            package=package,
            actual_input_directory=str(self.root),
            schemas={"canonical": "2.1", "java_extension": "schema-r2"},
            relocation="exact original locator/size/SHA-256; no original-cache fallback",
            resource_paths=resource_paths,
            opaque_producer_seals="retained, hash-authenticated; not re-signed/rederived",
        )

    def checked(self, path, expected):
        path = path.resolve(strict=True)
        identity = file_identity(path)
        require(identity["sha256"] == expected, "dependency SHA-256 mismatch: " + str(path))
        self.dependencies[path] = identity
        return custody.load_json_strict(path)

    def check_current(self):
        for path, expected in self.dependencies.items():
            require(file_identity(path) == expected, "input changed during adaptation: " + str(path))

    def read(self):
        """Validate and retain raw families in a single canonical decoding pass."""
        raw, ids, keys, extension_records, source_ids = {}, set(), set(), [], set()
        wrapper, payload = self.validators.extension_validators()
        props = self.base["properties"]
        for event in stream_top_level(self.canonical):
            family, value = event.family, event.value
            require(family in props, "unknown canonical family")
            if event.kind == "start_array":
                require(family not in raw, "duplicate family")
                raw[family] = []
                continue
            if event.kind == "end_array":
                require(len(raw[family]) >= props[family].get("minItems", 0), "family below minItems")
                continue
            schema = props[family]
            custody._validate_with(
                self.validators.subschema(schema["items"] if event.kind == "item" else schema), value, family
            )
            if event.kind == "item":
                raw[family].append(value)
            else:
                raw[family] = value
            ident = custody._defined_id(family, value)
            if ident:
                require(ident not in ids, "duplicate canonical ID: " + ident)
                ids.add(ident)
            key = value.get("semantic_key")
            if key:
                require(key not in keys, "duplicate semantic key")
                keys.add(key)
            if family == "source_files":
                source_ids.add(value["id"])
            if family == "extensions":
                eid, fid, h, pids, pkeys = custody._validate_extension_item(
                    value,
                    wrapper,
                    payload,
                    analysis_id=raw["analysis"]["analysis_id"],
                    label="Java extension",
                    annotation_validator=self.validators.annotation_validator(),
                )
                require(not ids.intersection(pids) and not keys.intersection(pkeys), "duplicate extension identities")
                ids.update(pids)
                keys.update(pkeys)
                extension_records.append((eid, fid, h))
        require(set(self.base["required"]) <= set(raw) <= set(props), "canonical family set")
        require(
            raw["analysis"]["schema_version"] == "2.1" and PROFILE_ID in raw["analysis"]["active_profiles"],
            "canonical profile",
        )
        require(
            len(raw["repository_snapshots"]) == 1
            and raw["repository_snapshots"][0]["revision"] == self.profile["commit"],
            "canonical subject revision",
        )
        for namespace in ("org.mono2micro.java.staticsemantics", "org.mono2micro.java.annotationoccurrences"):
            fids = [e["payload"]["source_file_id"] for e in raw["extensions"] if e["namespace"] == namespace]
            require(len(fids) == len(set(fids)) and set(fids) == source_ids, "extension/source coverage")
        report = dict(
            analysis_id=raw["analysis"]["analysis_id"],
            extension_records=extension_records,
            extension_count=len(extension_records),
        )
        ext_report = custody._validate_extension_wrapper_streaming(
            self.extension,
            self.base,
            {},
            {"semantic": {"canonical_sha256": self.profile["canonical_bundle_sha256"]}},
            report,
            bundle=self.validators,
        )
        self.binding["validation"] = dict(
            status="PASS",
            canonical_families={k: len(v) for k, v in raw.items() if isinstance(v, list)},
            external_extension=ext_report,
            unique_defined_ids=len(ids),
        )
        self.binding["dependencies"] = {str(p): r for p, r in self.dependencies.items()}
        self.check_current()
        return raw
