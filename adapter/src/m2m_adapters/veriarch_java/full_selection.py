"""Current local publication selection, independent of method projections."""

from pathlib import Path

from .consumer import identity, member, read, require

CORE = ("ticket-monster", "foodfrenzy", "personal-finance", "sismics-docs", "apache-roller")
LEGACY = ("jpetstore", "plants", "daytrader", "spring-petclinic", "acemair")
FULL_MODE = "B_FULL_SOURCE_TYPES_V1"
FULL_TREATMENT = "VERIARCH_JAVA_B_FULL_TYPES_DECLARED_STATIC_V2"


def discover(input_root, receiver_root, output_root, consumer_python):
    """Explicit current pointers determine the batch; timestamps are not guessed."""
    root, receiver = Path(input_root), Path(receiver_root)
    dependencies = {}

    def checked(path, expected=None):
        actual = identity(path)
        if expected:
            require(
                all(actual[k] == expected[k] for k in ("bytes", "sha256") if k in expected),
                "selection binding: " + str(path),
            )
        dependencies[str(path)] = actual
        return read(path) if path.suffix.lower() == ".json" else path.read_bytes()

    current = checked(root / "FINAL_INPUT_INDEX.json")
    r10 = root / "java/parser/_release/r10"
    core = checked(r10 / "index.json")
    checked(r10 / "selected-packages.json")
    checked(r10 / "repeatability.json")
    require(core["status"] == "PASS", "Core native selection not finalized")
    controls = dict(
        delivery_root=str(root),
        relocation_map=str(root / "RELOCATION_MAP.json"),
        relocation_map_sha256=identity(root / "RELOCATION_MAP.json")["sha256"],
    )
    dependencies[str(root / "RELOCATION_MAP.json")] = identity(root / "RELOCATION_MAP.json")
    for key, name in [
        ("index", "index.json"),
        ("selected_packages", "selected-packages.json"),
        ("repeatability", "repeatability.json"),
    ]:
        controls[key] = str(r10 / name)
        controls[key + "_sha256"] = identity(r10 / name)["sha256"]
    rows = []
    for subject in CORE:
        found = [r for r in core["subjects"] if r["subject_id"] == subject]
        require(len(found) == 1, "Core subject missing/ambiguous")
        row = found[0]
        root_rel = "java/parser/" + subject
        slots = [s for s in current["slots"] if s["language"] == "java" and s["subject"] == subject]
        require(
            slots and all(s["parser_root"].replace("\\", "/").rstrip("/") == root_rel for s in slots),
            "current Core parser pointer disagrees",
        )
        selected_package = next(
            p for p in row["packages"] if p["execution_id"] == row["selected_predecessor"]["execution_id"]
        )
        canonical_rows = [
            p
            for s in slots
            for p in s["parser_members"]
            if p.get("name") == "canonical-bundle.json" or p["path"].endswith("/canonical-bundle.json")
        ]
        require(
            canonical_rows and all(p["sha256"] == row["canonical_bundle_sha256"] for p in canonical_rows),
            "current Core canonical disagreement",
        )
        package = checked(
            root / root_rel / "package-manifest.json", {"sha256": selected_package["package_manifest_sha256"]}
        )
        execution = checked(root / root_rel / "execution-record.json")
        require(execution["lifecycle_state_at_publication"] == "PUBLISHED", "Core native publication")
        rows.append(
            dict(
                subject_id=subject,
                cohort="CORE_JAVA_MONOLITH",
                intake_kind="R10_FINAL",
                input_dir=str(root / root_rel),
                commit=row["revision"],
                tree=row["tree"],
                producer=core["implementation"],
                execution_id=selected_package["execution_id"],
                canonical_bundle_sha256=row["canonical_bundle_sha256"],
                java_extension_sha256=row["java_extension_sha256"],
                source_root="FROM_SELECTED_PACKAGE",
                controls=controls,
                selection_status="SELECTED_FINAL_PUBLISHED",
                authority=str(root / "FINAL_INPUT_INDEX.json"),
                native_authority=str(r10 / "index.json"),
                selection_reason="Current portfolio Parser pointer agrees with finalized R10 native index; deterministic selected run 1; no later selected Core successor in current pointers",
                candidates=row["packages"],
                selected_package=selected_package,
                superseded=[],
                publication_time=execution["publication_time"],
                source_schema=dict(canonical="2.1", static="r2", annotation_wrapper="1.0.0"),
                package_members=package["members"],
            )
        )
    add = checked(root / "JAVA_ADDITIONAL5_INPUT_INDEX.json")
    require(
        add["publication_complete"] and tuple(add["subject_keys"]) == LEGACY, "Additional5 cohort/current publication"
    )
    transport = member(root, add["shared_native_release"])
    comparison = checked(member(root, add["comparison"]["path"]), add["comparison"])
    checked(member(root, add["publication_receipt"]["path"]), add["publication_receipt"])
    handoff = checked(transport / "HANDOFF_INDEX.json")
    require(
        handoff["status"] == "SOURCE_ANALYSIS_DELIVERY_COMPLETE_WITH_DISCLOSED_LIMITATIONS",
        "native transport not complete",
    )
    for subject in LEGACY:
        native = next(s for s in handoff["subjects"] if s["subject_id"] == subject)
        comparison_row = next(s for s in comparison["subjects"] if s["subject_id"] == subject)
        selected_row = next(s for s in add["parser_packages"] if s["subject"] == subject)
        require(selected_row["run"] == comparison_row["selected_run"] == 1, "selected native repetition")
        for key in ("subject_commit", "subject_tree", "producer_commit", "producer_tree", "runtime_set_sha256"):
            require(native[key] == comparison_row[key], "published native/comparison identity conflict: " + key)
        native_root = member(root, selected_row["destination"])
        package = checked(native_root / "analysis-package.json")
        canonical = identity(member(root, selected_row["selected_canonical"]))
        require(
            canonical == {k: comparison_row["selected_canonical"][k] for k in ("bytes", "sha256")},
            "Legacy selected canonical",
        )
        require(
            package["checkpoint"] == "VALIDATED_ANALYSIS_PACKAGE" and package["overall_status"] == "PASS",
            "Legacy native checkpoint",
        )
        require(
            package["subject_commit"] == native["subject_commit"]
            and package["subject_git_tree"] == native["subject_tree"],
            "Legacy source identity",
        )
        for binding in (
            native["producer_receipt"],
            native["runtime_manifest"],
            native["base_schema"],
            native["base_schema_lock"],
            native["base_schema_index"],
            native["sidecar_schema"],
        ):
            checked(member(transport, binding["path"]), binding)
        for ext in native["extensions"]:
            if "schema_contract" in ext:
                checked(member(transport, ext["schema_contract"]["path"]), ext["schema_contract"])
            if "legacy_standalone_schema_only" in ext:
                b = ext["legacy_standalone_schema_only"]
                checked(member(transport, b["path"]), b)
            for b in ext.get("semantic_contract_sources", []):
                checked(member(transport, b["path"]), b)
        rows.append(
            dict(
                subject_id=subject,
                cohort="LEGACY_JAVA_MONOLITH",
                intake_kind="ADDITIONAL5_NATIVE",
                input_dir=str(native_root),
                transport_root=str(transport),
                commit=native["subject_commit"],
                tree=native["subject_tree"],
                producer=dict(
                    commit=native["producer_commit"],
                    tree=native["producer_tree"],
                    runtime_artifact_set_sha256=native["runtime_set_sha256"],
                ),
                canonical_bundle_sha256=canonical["sha256"],
                selected_canonical=canonical,
                selected_native=native,
                comparison=comparison_row,
                selected_package=package,
                selection_status="SELECTED_FINAL_PUBLISHED",
                authority=str(root / "JAVA_ADDITIONAL5_INPUT_INDEX.json"),
                selection_reason="Current published Additional5 native pointer with PASS package and same source/producer/schema bindings; selected run 1 only",
                candidates=[dict(native_root=native["original_native_root"], selected=True, package=package)],
                superseded=native.get("superseded", native.get("supersedes", [])),
                source_schema=dict(
                    canonical="2.1", static=comparison_row["static_schema_revision"], annotation_wrapper="1.1.0"
                ),
            )
        )
    return dict(
        schema="veriarch-java10-full-batch-v1",
        universe_mode=FULL_MODE,
        treatment=FULL_TREATMENT,
        input_root=str(root),
        output_root=str(output_root),
        native_runtime_root=str(receiver / "consumer_runtime"),
        renderer_root=str(receiver),
        consumer_python=str(Path(consumer_python).resolve(strict=True)),
        selection_dependencies=dependencies,
        subjects=rows,
        profile=dict(
            universe_mode=FULL_MODE,
            treatment=FULL_TREATMENT,
            source_admission="ALL_INCLUDED_SOURCE_TYPE_RECORDS",
            identity="CANONICAL_TYPE_ID",
            ownership="NEAREST_ADMITTED_TYPE",
            card_utf8_byte_limit=512,
            structural_type_parameters="EXACT_DECLARING_OWNER_ONLY_NO_ERASURE",
            future_profile=dict(
                focus_components=6,
                rounds=15,
                generation_starts=45,
                movements=15,
                domain_floor=220,
                domain_per_destination=41,
                domain_rule="max(220,41*(k-1))",
                minimum_service_mass=1,
                maximum_mass_denominator=2,
                native_fresh_campaign="veriarch-six-uniform-fqn-p0-seed1730-r2-final-v1",
                status="FUTURE_PROFILE_METADATA_ONLY_NO_EXECUTION",
            ),
            constraints_origin="Current receiver data profile; no source-supplied additional separation constraints observed; model catalog/k remains future work",
        ),
    )


def check_selection(config):
    for path, wanted in config["selection_dependencies"].items():
        require(identity(Path(path)) == wanted, "selected publication dependency changed: " + path)
    require(len({s["subject_id"] for s in config["subjects"]}) == len(config["subjects"]), "duplicate batch subject")
