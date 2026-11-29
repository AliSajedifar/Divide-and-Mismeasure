"""Version-aware native receiving for the separate full Java profile.

Reuses source/annotation validators only. No method projection or runner imports.
"""

import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import jsonschema

from ..java_additional5.intake import ANNOTATION, STATIC, annotation_semantics, structural
from ..petclinic_c0.intake import validate_common
from .consumer import identity, member, read, require
from .intake import Intake, unique


class FullIntake:
    def __init__(self, selected):
        self.selected = selected
        self.root = Path(selected["input_dir"])
        self.dependencies = {}
        self.original = None

    def checked(self, path, expected=None):
        actual = identity(path)
        if expected:
            require(
                all(actual[k] == expected[k] for k in ("bytes", "sha256") if k in expected),
                "native dependency changed: " + str(path),
            )
        self.dependencies[str(path)] = actual
        return read(path)

    def read(self):
        s = self.selected
        if s["intake_kind"] == "R10_FINAL":
            self.original = Intake(self.root, s, s["controls"])
            raw = self.original.read()
            self.binding = self.original.binding
            self.dependencies.update(self.binding["dependencies"])
            self.binding["selection"] = s
            return raw
        require(s["intake_kind"] == "ADDITIONAL5_NATIVE", "unsupported selected native variant")
        native = s["selected_native"]
        transport = Path(s["transport_root"])
        table = self.root / "SHA256SUMS"
        self.dependencies[str(table)] = identity(table)
        names = {"SHA256SUMS"}
        for line in table.read_text(encoding="utf-8").splitlines():
            expected, name = line.split(maxsplit=1)
            name = name.lstrip("*")
            require(name not in names, "duplicate native checksum member")
            names.add(name)
            path = member(self.root, name)
            actual = identity(path)
            require(actual["sha256"] == expected, "native byte mismatch: " + name)
            self.dependencies[str(path)] = actual
        require(
            names == {p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file()},
            "native membership mismatch",
        )
        package = self.checked(self.root / "analysis-package.json")
        require(
            package["checkpoint"] == "VALIDATED_ANALYSIS_PACKAGE" and package["overall_status"] == "PASS",
            "native publication checkpoint",
        )
        require(
            package["subject_commit"] == s["commit"] and package["subject_git_tree"] == s["tree"],
            "selected source binding",
        )
        require(
            identity(self.root / "authority.yaml")["sha256"] == package["authority_file_sha256"],
            "native authority bytes",
        )
        require(
            self.checked(self.root / "validation/analysis-validation.json")["overall_status"] == "PASS",
            "retained native validation receipt",
        )
        canonical = self.root / package["canonical_bundle"]
        require(identity(canonical) == s["selected_canonical"], "selected canonical identity")
        b = read(canonical)
        require(
            b["analysis"]["schema_version"] == "2.1" and b["analysis"]["identity_version"] == "m2m-id-v1",
            "base schema/identity",
        )
        schema = self.checked(member(transport, native["base_schema"]["path"]), native["base_schema"])
        jsonschema.Draft202012Validator(schema).validate(b)
        files, entities = validate_common(b, "java")
        manifest = self.checked(self.root / "intake/subject-content-manifest.json")
        require(manifest["commit"] == s["commit"] and manifest["gitTree"] == s["tree"], "source manifest binding")
        source_entries = unique(manifest["entries"], "path")
        for f in files.values():
            data = base64.b64decode(f["original_content_base64"], validate=True)
            entry = source_entries[f["path"]]
            require(
                hashlib.sha256(data).hexdigest() == f["original_hash"] == entry["sha256"]
                and len(data) == entry["byteLength"],
                "source original custody",
            )
            require(
                hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() == entry["gitObjectId"],
                "source Git blob binding",
            )
        ext_specs = {x["namespace"]: x for x in native["extensions"]}
        validators = {}
        contracts = {}
        for ns, spec in ext_specs.items():
            binding = spec.get("schema_contract", spec.get("legacy_standalone_schema_only"))
            require(binding is not None, "unbound required schema")
            document = self.checked(member(transport, binding["path"]), binding)
            validators[ns] = jsonschema.Draft202012Validator(document)
            contracts[ns] = binding
            for c in spec.get("semantic_contract_sources", []):
                path = member(transport, c["path"])
                require(identity(path) == {k: c[k] for k in ("bytes", "sha256")}, "annotation semantic contract source")
                self.dependencies[str(path)] = identity(path)
        seen = set()
        declarations = {}
        for ext in b["extensions"]:
            ns = ext["namespace"]
            if ns not in (STATIC, ANNOTATION):
                require(not ext["required_semantics"], "unknown mandatory extension: " + ns)
                continue
            p = ext["payload"]
            fid = p["source_file_id"]
            require(
                ext["subjects"] == [fid] and fid in files and p["base_analysis_id"] == b["analysis"]["analysis_id"],
                "extension identity",
            )
            require((ns, fid) not in seen, "duplicate extension owner")
            seen.add((ns, fid))
            require(ext["version"] in ext_specs[ns]["wrapper_versions"], "selected wrapper version")
            if ns == ANNOTATION and ext["version"] == "1.1.0":
                require(
                    set(p)
                    == set(validators[ns].schema["properties"])
                    | {"representation_contract", "representation_coverage"},
                    "annotation 1.1 field contract",
                )
                validators[ns].validate(
                    {k: v for k, v in p.items() if k not in ("representation_contract", "representation_coverage")}
                )
            else:
                validators[ns].validate(p)
            if ns == STATIC:
                for row in p["declarations"]:
                    require(row["id"] not in declarations, "duplicate declaration")
                    declarations[row["id"]] = row
        require(seen == {(ns, fid) for ns in (STATIC, ANNOTATION) for fid in files}, "extension/source closure")
        for row in declarations.values():
            require(
                not row.get("owner_id") or row["owner_id"] in entities or row["owner_id"] in declarations,
                "dangling declaration owner",
            )
            require(not row.get("base_entity_id") or row["base_entity_id"] in entities, "dangling base/detail link")
        tparams, statuses = structural(b, declarations, entities, files)
        context = SimpleNamespace(bundle=b, selected=s["comparison"], entities=entities, declarations=declarations)
        annotation = annotation_semantics(context, transport)

        # Every stable identity is independently bound to its native semantic key.
        def inspect(value):
            if isinstance(value, list):
                for x in value:
                    inspect(x)
            elif isinstance(value, dict):
                if value.get("semantic_key") and value.get("id"):
                    require(
                        value["id"].split(":")[-1]
                        == hashlib.sha256(("identity-scheme=m2m-id-v1\n" + value["semantic_key"]).encode()).hexdigest(),
                        "native stable identity",
                    )
                if value.get("reference_kind") == "LOCAL":
                    require(value["stable_id"] in entities, "base local reference cannot target extension declaration")
                for x in value.values():
                    inspect(x)

        inspect(b)
        self.binding = dict(
            subject_id=s["subject_id"],
            commit=s["commit"],
            tree=s["tree"],
            producer=s["producer"],
            selection=s,
            actual_input_directory=str(self.root),
            package=package,
            schemas=s["source_schema"],
            dependencies=self.dependencies,
            validation=dict(
                status="PASS_VERSION_AWARE_NATIVE_RECEIVING",
                annotation=annotation,
                type_parameters=list(tparams),
                structural_native_statuses=statuses,
                canonical_families={k: len(v) for k, v in b.items() if isinstance(v, list)},
            ),
            retained_native_mode=b["analysis"]["achieved_mode"],
        )
        self.check_current()
        return b

    def check_current(self):
        for path, expected in self.dependencies.items():
            require(identity(Path(path)) == expected, "input changed during receiving: " + path)
