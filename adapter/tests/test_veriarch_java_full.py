"""Synthetic boundary checks only; no subject selection or scientific execution."""

import base64
import hashlib
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from m2m_adapters.veriarch_java.consumer import identity, write
from m2m_adapters.veriarch_java.full_checks import fact_retrieval, reconstruct
from m2m_adapters.veriarch_java.full_projection import FullOwnership, families, transform, universe
from m2m_adapters.veriarch_java.projection import Source
from m2m_adapters.veriarch_java.runtime_full_evidence import EvidenceStore, assemble


def fixture():
    text = "// é😀\r\nclass Outer { " + ("/* retained body evidence */ " * 80) + " void m() {} }\r\n"
    data = text.encode()
    span = dict(
        file_id="f", start_utf8_byte=0, end_utf8_byte=len(data), start_original_byte=0, end_original_byte=len(data)
    )
    source = dict(
        id="f",
        path="module/src/java/Types.java",
        encoding="UTF-8",
        original_content_base64=base64.b64encode(data).decode(),
        canonical_utf8_text=text,
        original_hash=hashlib.sha256(data).hexdigest(),
        original_byte_length=len(data),
        canonical_utf8_length=len(data),
        parse_status="PARSED",
        source_root_id="root",
        build_unit_id="unit",
    )
    entities = []
    types = []
    execs = []
    for ident, kind, nesting, owner in [
        ("outer", "CLASS", "TOP_LEVEL", None),
        ("enum", "ENUM", "MEMBER", "outer"),
        ("ann", "ANNOTATION", "TOP_LEVEL", None),
        ("rec", "RECORD", "MEMBER", "outer"),
        ("iface", "INTERFACE", "TOP_LEVEL", None),
        ("local", "CLASS", "LOCAL", "outer.m"),
        ("anon", "CLASS", "ANONYMOUS", "outer.m"),
    ]:
        row = dict(
            id=ident,
            kind="TYPE",
            name=ident,
            qualified_name="same.display.Name",
            file_id="f",
            span=span,
            exact_source_slice=text,
            inclusion_state="INCLUDED",
            origin="SOURCE",
        )
        if owner:
            row["owner_id"] = owner
        if ident == "anon":
            row.pop("qualified_name")
        entities.extend([row, dict(id=ident + ".m", kind="EXECUTABLE", owner_id=ident, file_id="f", span=span)])
        types.append(dict(entity_id=ident, declaration_kind=kind, nesting_kind=nesting))
        execs.append(
            dict(
                entity_id=ident + ".m",
                owner_type_id=ident,
                body_span=span,
                parameters=[dict(name="arg", declared_type="T")],
            )
        )
    declarations = [dict(id="type-param", kind="TYPE_PARAMETER", owner_id="local.m", span=span)]
    sites = []
    relations = []
    details = []
    for n, (a, b, kind, status) in enumerate(
        [
            ("local", "enum", "METHOD_CALL", "RESOLVED_LOCAL"),
            ("local", "enum", "METHOD_CALL", "RESOLVED_LOCAL"),
            ("enum", "local", "METHOD_CALL", "RESOLVED_LOCAL"),
            ("local", "local", "METHOD_CALL", "RESOLVED_LOCAL"),
            ("ann", "rec", "CONSTRUCTOR_CALL", "RESOLVED_LOCAL"),
            ("ann", "rec", "METHOD_REFERENCE", "RESOLVED_LOCAL"),
            ("outer", "iface", "METHOD_CALL", "RECOVERED_PARTIAL"),
        ]
    ):
        resolution = dict(status=status, target=dict(reference_kind="LOCAL", stable_id=b + ".m"))
        sid = "site" + str(n)
        sites.append(
            dict(
                id=sid,
                kind=kind,
                caller_id=a + ".m",
                file_id="f",
                span=span,
                exact_source_slice=text,
                declared_target=resolution,
            )
        )
        relations.append(
            dict(
                id="relation" + str(n),
                site_id=sid,
                source_id=a + ".m",
                declared_target=resolution,
                target_reference=resolution["target"],
                kind="REFERENCES_EXECUTABLE" if kind == "METHOD_REFERENCE" else "INVOKES_DECLARED",
            )
        )
        details.append(
            dict(
                id="detail" + str(n),
                base_invocation_site_id=sid,
                exact_kind={
                    "METHOD_CALL": "METHOD_INVOCATION",
                    "CONSTRUCTOR_CALL": "CONSTRUCTOR_INVOCATION",
                    "METHOD_REFERENCE": "METHOD_REFERENCE",
                }[kind],
            )
        )
    structural = [
        dict(
            id="struct",
            kind="GENERAL_TYPE_REFERENCE",
            source_declaration_id="iface",
            resolved_target="type-param",
            resolution_status="RESOLVED_LOCAL",
            span=span,
            exact_source_slice=text,
        )
    ]
    raw = dict(
        analysis=dict(achieved_mode="DEGRADED"),
        source_files=[source],
        entities=entities,
        java_types=types,
        executables=execs,
        fields=[],
        invocation_sites=sites,
        relations=relations,
        comment_facts=[],
        diagnostics=[dict(severity="WARNING", message="native uncertainty")],
        source_roots=[dict(id="root", path="module/src/java")],
        build_units=[dict(id="unit")],
        extensions=[
            dict(
                namespace="org.mono2micro.java.staticsemantics",
                required_semantics=True,
                payload=dict(declarations=declarations, invocation_details=details, structural_relations=structural),
            ),
            dict(
                namespace="org.mono2micro.java.annotationoccurrences",
                required_semantics=True,
                payload=dict(
                    occurrences=[dict(id="annotation", owner_id="enum", values={"literal": "late value"}, span=span)]
                ),
            ),
            dict(
                namespace="example.optional",
                required_semantics=False,
                payload=dict(future=[dict(id="optional", file_id="f", unrecognized="retained")]),
            ),
        ],
    )
    return raw


class FullBoundaries(unittest.TestCase):
    def test_optional_namespace_field_names_do_not_trigger_source_projection(self):
        raw = fixture()
        payload = raw["extensions"][-1]["payload"]
        opaque = dict(original_content_base64="opaque bytes", canonical_utf8_text="opaque text",
                      exact_source_slice="not a Java source excerpt", span={"file_id": "unrelated opaque ID"})
        payload["future"][0].update(opaque)
        payload["opaque_metadata"] = opaque
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "native").mkdir()
            result = transform(raw, dict(universe_mode="B_FULL_SOURCE_TYPES_V1", card_utf8_byte_limit=64), root)
            write(root / "veriarch-input.json", dict(universe_mode="B_FULL_SOURCE_TYPES_V1",
                  roles={"model_evidence": "model-evidence/index.json"}))
            write(root / "manifest.json", dict(members={p.relative_to(root).as_posix(): identity(p)
                  for p in root.rglob("*") if p.is_file()}))
            store = EvidenceStore(root)
            try:
                fact_retrieval(result["raw_families"], store)
                records = [store.record(n) for n in range(len(store.index["records"]))]
                retained = next(r["record"] for r in records if r["family"] == "optional:example.optional.future")
                self.assertEqual(retained, payload["future"][0])
                metadata = next(r["record"] for r in records if r["family"] == "extension_metadata"
                                and r["record"]["namespace"] == "example.optional")
                self.assertEqual(metadata["payload_metadata"]["opaque_metadata"], opaque)
            finally:
                store.close()

    def test_unmirrored_reference_is_context_but_missing_call_mirror_fails(self):
        raw = fixture()
        raw["relations"] = [r for r in raw["relations"] if r["site_id"] != "site5"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "native").mkdir()
            result = transform(raw, dict(universe_mode="B_FULL_SOURCE_TYPES_V1", card_utf8_byte_limit=64), root)
            self.assertEqual(reconstruct(result["raw_families"], result["projection"])["directed_sites"], 4)
        raw["relations"] = [r for r in raw["relations"] if r["site_id"] != "site0"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "native").mkdir()
            with self.assertRaises(ValueError):
                transform(raw, dict(universe_mode="B_FULL_SOURCE_TYPES_V1", card_utf8_byte_limit=64), root)

    def test_source_type_kinds_canonical_axis_nearest_owner_and_independent_graph(self):
        raw = fixture()
        f = families(raw)
        sources = {"f": Source(raw["source_files"][0])}
        atoms, _ = universe(f, sources)
        owners = FullOwnership(f, atoms)
        self.assertEqual(len(atoms), 7)
        self.assertEqual(owners.owner("type-param"), ("local", "local"))
        self.assertEqual(owners.owner("anon.m"), ("anon", "anon"))
        self.assertEqual(
            {a["declaration_kind"] for a in atoms.values()}, {"CLASS", "INTERFACE", "ENUM", "ANNOTATION", "RECORD"}
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "native").mkdir()
            result = transform(raw, dict(universe_mode="B_FULL_SOURCE_TYPES_V1", card_utf8_byte_limit=64), root)
            proof = reconstruct(result["raw_families"], result["projection"])
            self.assertEqual(
                (proof["directed_sites"], proof["self_sites"], proof["structural_pairs"], proof["weight"]), (4, 1, 2, 5)
            )
            write(
                root / "veriarch-input.json",
                dict(
                    universe_mode="B_FULL_SOURCE_TYPES_V1",
                    roles={"model_evidence": "model-evidence/index.json"},
                    future_profile={"minimum_service_mass": 1, "maximum_mass_denominator": 2},
                ),
            )
            write(
                root / "manifest.json",
                dict(members={p.relative_to(root).as_posix(): identity(p) for p in root.rglob("*") if p.is_file()}),
            )
            store = EvidenceStore(root)
            try:
                fact_retrieval(result["raw_families"], store)
                rendered = assemble(root, atom_ids=["enum", "local"], include_context=True, store=store)
                self.assertEqual(rendered["retrieval"]["omitted_requested_records"], 0)
                self.assertIn("late value", rendered["text"])
                self.assertEqual(store.body("enum", "enum.m")["text"], raw["source_files"][0]["canonical_utf8_text"])
                self.assertGreater(len(store.atom("enum")["source"]["text"].encode()), 64)
                with self.assertRaises(ValueError):
                    store.body("outer", "local.m")
                with self.assertRaises(ValueError):
                    assemble(root, atom_ids=["enum", "enum"], store=store)
            finally:
                store.close()

    def test_cycle_and_required_unknown_rejected_optional_retained(self):
        raw = fixture()
        f = families(raw)
        sources = {"f": Source(raw["source_files"][0])}
        atoms, _ = universe(f, sources)
        f["entities"][0]["owner_id"] = "local"
        with self.assertRaises(ValueError):
            FullOwnership(f, atoms)
        raw = fixture()
        raw["extensions"][-1]["required_semantics"] = True
        with self.assertRaises(ValueError):
            families(raw)

    def test_excluded_nearest_type_does_not_leak_into_outer(self):
        raw = fixture()
        next(e for e in raw["entities"] if e["id"] == "enum")["inclusion_state"] = "EXCLUDED"
        f = families(raw)
        sources = {"f": Source(raw["source_files"][0])}
        atoms, _ = universe(f, sources)
        self.assertNotIn("enum", atoms)
        self.assertEqual(FullOwnership(f, atoms).owner("enum.m"), (None, "enum"))

    def test_unicode_coordinates_are_explicit(self):
        raw = fixture()
        src = Source(raw["source_files"][0])
        prefix = raw["source_files"][0]["canonical_utf8_text"].split("class")[0]
        self.assertNotEqual(len(prefix), len(prefix.encode("utf-16-le")) // 2)
        self.assertNotEqual(len(prefix), len(prefix.encode()))
        span, piece = src.span(
            dict(file_id="f", start_utf8_byte=len(prefix.encode()), end_utf8_byte=len(prefix.encode()) + 5)
        )
        self.assertEqual((span["start_offset"], piece), (len(prefix), "class"))

    def test_multiple_roots_preserve_same_basename_and_context_source_absence(self):
        raw = fixture()
        second = deepcopy(raw["source_files"][0])
        second.update(id="f2", path="other/src/java/Types.java", source_root_id="root2", build_unit_id="unit2")
        raw["source_files"].append(second)
        raw["source_roots"].append(dict(id="root2", path="other/src/java"))
        raw["build_units"].append(dict(id="unit2"))
        row = deepcopy(raw["entities"][0])
        row.update(id="other", file_id="f2")
        row["span"] = dict(row["span"], file_id="f2")
        raw["entities"].extend(
            [row, dict(id="context", kind="TYPE", inclusion_state="EXCLUDED", origin="LANGUAGE_IMPLICIT")]
        )
        raw["java_types"].extend(
            [
                dict(entity_id="other", declaration_kind="CLASS", nesting_kind="TOP_LEVEL"),
                dict(entity_id="context", declaration_kind="CLASS", nesting_kind="TOP_LEVEL"),
            ]
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "native").mkdir()
            result = transform(raw, dict(universe_mode="B_FULL_SOURCE_TYPES_V1", card_utf8_byte_limit=64), root)
            self.assertEqual(result["coverage"]["entities"]["atoms"], 8)
            self.assertEqual(result["coverage"]["entities"]["context_types"], ["context"])
            self.assertEqual(len(list((root / "source").rglob("Types.java"))), 2)
            self.assertEqual(result["coverage"]["sources"]["build_units"], 2)


if __name__ == "__main__":
    unittest.main()
