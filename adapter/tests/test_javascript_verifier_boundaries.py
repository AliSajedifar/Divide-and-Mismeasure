"""Hand-specified, corpus-free evidence for the three focused F02 boundaries."""

import copy
import hashlib
import math
from collections import Counter

import numpy as np
import pytest
from test_javascript_adapter import Fixture

from m2m_adapters.core.serialization import write_json
from m2m_adapters.javascript_adapter import dcp, dcp_expected, expected, package, projection, source_syntax
from m2m_adapters.javascript_adapter.expected_boundaries import carrier_expectations, numeric_tokens, registered_models
from m2m_adapters.core.stopwords import stopword_bytes
from m2m_adapters.javascript_adapter.policy import STOPWORD_SHA256, TOKENS, read


@pytest.fixture
def source_factory():
    opened = []

    def create(sources, short="mern"):
        native = Fixture()
        opened.append(native)
        native.short = short
        native.texts = {}
        native.source_meta = {}
        native.data = {"contexts": [{"id": "c", "purpose": "PRODUCTION"}], "parse_units": [{}]}
        files = []
        for index, (path, text) in enumerate(sources):
            fid = "s" + str(index)
            raw = text.encode("utf8")
            native.texts[fid] = raw
            native.source_meta[fid] = {"id": fid, "path": path, "files": [{"role": "original", "bytes": len(raw)}]}
            files.append({"id": fid, "path": path, "ownership": "FIRST_PARTY", "source_set_role": "PRODUCTION",
                          "inclusion_state": "INCLUDED", "acquisition_status": "ACQUIRED", "decode_status": "DECODED",
                          "component_role": "UNKNOWN", "origin": "HANDWRITTEN", "original_hash": hashlib.sha256(raw).hexdigest(),
                          "original_byte_length": len(raw), "_pointer": "/source_files/" + str(index)})
        native.data["source_files"] = files
        native.data["memberships"] = [{"file_id": row["id"], "context_id": "c", "inclusion_state": "INCLUDED"} for row in files]
        native.validation = {"counts": {"parse_units": 1, "candidate_terminal_pairs": 0}}
        native.db.execute("DELETE FROM records")
        native.db.executemany("INSERT INTO records VALUES(?,?,?,?)", [("source_files", f["id"], f["_pointer"], "{}") for f in files])
        return native

    yield create
    for native in opened:
        native.db.close()


def seal(root):
    manifest = read(root / "manifest.json")
    manifest["members"] = package.members(root)
    write_json(root / "manifest.json", manifest)


def check_package(root, method, native, projected, schema=None, expected_schema=None):
    implementation = {"identity": "synthetic-fixed-implementation"}
    package.write_package(root, method, native, projected, schema, implementation)
    seal(root)
    return package.verify_package(root, method, native, expected.reconstruct(native), expected_schema, implementation)


def test_numeric_fixed_tokens_counts_df_and_values(source_factory):
    # Literal expectations, not either tokenizer's output. Includes the digit-
    # to-uppercase and acronym boundary, Unicode, repeated and masked words.
    text = "HTTPServer HTTPServer caféValue 42XML snake_case the return shared"
    wanted = ("http", "server", "http", "server", "café", "value", "42", "xml", "snake", "shared")
    stop = stopword_bytes()
    assert hashlib.sha256(stop).hexdigest() == STOPWORD_SHA256
    removed = TOKENS | set(stop.decode().splitlines())
    # 'case' is a JS keyword; the spelling in snake_case is masked too.
    assert numeric_tokens(text, excluded_tokens=removed) == wanted
    assert numeric_tokens("ÉCOLETest 中文2Value ǅWord ²Zip", excluded_tokens=()) == (
        "école", "test", "中文2", "value", "ǆword", "²", "zip")
    native = source_factory([("a.js", text), ("b.js", "shared"), ("empty.json", "")])
    counts = {"42": 1, "café": 1, "http": 2, "server": 2, "shared": 1, "snake": 1, "value": 1, "xml": 1}
    terms = ["42", "café", "http", "server", "shared", "snake", "value", "xml"]
    frequencies = [1, 1, 1, 1, 2, 1, 1, 1]
    rare = math.log(4 / 2) + 1
    frequent = math.log(4 / 3) + 1
    norm = math.sqrt(13 * rare**2 + frequent**2)
    row = [rare / norm, rare / norm, 2 * rare / norm, 2 * rare / norm, frequent / norm, rare / norm, rare / norm, rare / norm]
    fixed = np.array([row, [0, 0, 0, 0, 1, 0, 0, 0], [0] * 8], dtype=np.float64)
    for result in (projection.produce(native), expected.reconstruct(native)):
        assert result["vocabulary"]["terms"] == terms
        assert result["vocabulary"]["df"] == frequencies
        np.testing.assert_allclose(result["vocabulary"]["idf"], [rare, rare, rare, rare, frequent, rare, rare, rare], rtol=1e-12, atol=1e-14)
        assert result["vocabulary"]["raw_counts"] == {"f000000": counts, "f000001": {"shared": 1}, "f000002": {}}
        assert result["vocabulary"]["retained_similarity_columns"] == [0, 1, 2, 3, 5, 6, 7]
        np.testing.assert_allclose(result["T"], fixed, rtol=1e-12, atol=1e-14)
        np.testing.assert_allclose(result["S"], [[13 * rare**2 / norm**2, 0, 0], [0, 0, 0], [0, 0, 0]], rtol=1e-12, atol=1e-14)
        assert result["documents"][2]["content"] == ""
        assert result["S"][0, 0] < 1  # no normalization after removal


def test_numeric_writer_influence_rejected(tmp_path, monkeypatch, source_factory, record_property):
    native = source_factory([("a.js", "HTTPServer HTTPServer unique"), ("b.js", "shared"), ("empty.json", "")])
    good = projection.produce(native)
    assert check_package(tmp_path / "control", "rldec", native, good)["status"] == "PASS_INDEPENDENT_ADAPTED_INPUT"
    original = projection.tokenize

    def wrong(text, **kwargs):
        tokens = original(text, **kwargs)
        return tokens[1:] if text.startswith("HTTP") else tokens

    monkeypatch.setattr(projection, "tokenize", wrong)
    broken = projection.produce(native)
    independent = expected.reconstruct(native)
    assert independent["vocabulary"]["raw_counts"]["f000000"]["http"] == 2
    assert broken["vocabulary"]["raw_counts"]["f000000"]["http"] == 1
    with pytest.raises(ValueError, match=r"independent JSON mismatch: observation\.json") as count_error:
        check_package(tmp_path / "bad-count", "rldec", native, broken)
    record_property("writer_perturbation", "writer tokenizer drops first HTTP token; independent http count remains 2 vs wrong 1")
    record_property("count_rejection", str(count_error.value))
    # Equalize only metadata to exercise the numeric readback rejection too.
    broken["observation"] = independent["observation"]
    broken["vocabulary"] = independent["vocabulary"]
    with pytest.raises(ValueError, match=r"independent numeric values: class_tfidf\.parquet") as value_error:
        check_package(tmp_path / "bad-values", "rldec", native, broken)
    record_property("numeric_rejection", str(value_error.value))


MODEL_SOURCE = """const child = new Schema({code: String});
mongoose.model('Child', child);
const embeddedOnly = new Schema({note: String});
const upload = new Schema({items: [child], inline: [embeddedOnly],
  known: {type: ObjectId, ref: 'Child'}, missing: {type: ObjectId, ref: 'Absent'},
  open: Schema.Types.Mixed});
mongoose.model('Upload ', upload, 'literal-uploads');
"""


def model_fixture(source_factory, tmp_path):
    native = source_factory([
        ("server/models/z.js", MODEL_SOURCE),
        ("server/controllers/excluded.js", "const ignored = new Schema({}); mongoose.model('Ignored', ignored);"),
        ("server/models/not-js.txt", "mongoose.model('IgnoredText', unknown);"),
        ("server/models/a.js", "const first = new Schema({}); mongoose.model('First', first);"),
    ])
    # Inert, authored pluralization bytes in this fixture only, no framework load.
    dep = tmp_path / "mongoose-legacy-pluralize-1.0.2/package/index.js"
    dep.parent.mkdir(parents=True)
    dep.write_text("exports.uncountables = [];\nexports.pluralization = [[/$/, 's']];\n", encoding="utf8")
    return native


def test_mongoose_literal_registration_binding_and_witnesses(tmp_path, source_factory):
    native = model_fixture(source_factory, tmp_path)
    declarations = registered_models(native)
    assert [(d["name"], d["variable"]) for d in declarations] == [("First", "first"), ("Child", "child"), ("Upload ", "upload")]
    assert [d["path"] for d in declarations] == ["server/models/a.js", "server/models/z.js", "server/models/z.js"]
    assert [p["key"] for p in declarations[2]["schema"]["object"]] == ["items", "inline", "known", "missing", "open"]
    for row, source, schema_text, registration_text in [
        (declarations[1], MODEL_SOURCE, "Schema({code: String})", "model('Child', child)"),
        (declarations[2], MODEL_SOURCE, "Schema({items: [child], inline: [embeddedOnly],\n  known: {type: ObjectId, ref: 'Child'}, missing: {type: ObjectId, ref: 'Absent'},\n  open: Schema.Types.Mixed})", "model('Upload ', upload, 'literal-uploads')"),
    ]:
        for key, literal in [("schema_witness", schema_text), ("registration", registration_text)]:
            proof = row[key]
            start = source.index(literal)
            assert proof["exact_source"] == literal
            assert (proof["start_utf8_byte"], proof["end_utf8_byte"]) == (len(source[:start].encode()), len(source[:start + len(literal)].encode()))
            assert proof["slice_sha256"] == hashlib.sha256(literal.encode()).hexdigest()
    result = dcp_expected.reconstruct_models(native, tmp_path)
    assert [o["name"] for o in result["objects"]] == ["First", "Child", "Upload "]
    upload = result["objects"][2]
    assert upload["collection_name"] == "literal-uploads"
    assert [p["path"] for p in upload["columns"]] == ["items", "items[].code", "items[]._id", "items[].__v", "inline", "inline[].note", "inline[]._id", "known", "missing", "open", "_id", "__v"]
    assert [(r["kind"], r["source_paths"], r["target"], r["endpoint_status"]) for r in result["relationships"]] == [
        ("EMBEDDED_CONTAINMENT", ["items"], "Upload ", "INLINE_CONTAINMENT"),
        ("EMBEDDED_CONTAINMENT", ["inline"], "Upload ", "INLINE_CONTAINMENT"),
        ("MODEL_REFERENCE", ["known"], "Child", "KNOWN_LOCAL"),
        ("MODEL_REFERENCE", ["missing"], "Absent", "UNDECLARED_IN_BOUNDARY"),
    ]
    assert Counter(u["status"] for u in result["uncertainty"]) == {"UNDECLARED_MODEL_ENDPOINT": 1, "OPEN_SCHEMA": 1}
    assert [(t["ordinal"], t["object"], t["schema_variable"]) for t in result["trace"]] == [(0, "First", "first"), (1, "Child", "child"), (2, "Upload ", "upload")]


@pytest.mark.parametrize("source,reason", [
    ("const a = new Schema({}); mongoose.model('X', unknown);", "unbound model schema"),
    ("const a = new Schema({}); mongoose.model('X', a); mongoose.model('X', a);", "duplicate registered model identity"),
    ("const a = new Schema(dynamic);", "nonliteral Schema definition"),
])
def test_mongoose_bounded_grammar(source_factory, source, reason):
    with pytest.raises(ValueError, match=reason):
        registered_models(source_factory([("server/models/a.js", source)]))


def test_mongoose_idurar_admission_is_file_local(source_factory):
    native = source_factory([
        ("backend/src/models/coreModels/b.js", "const b = new Schema({}); mongoose.model('B', b);"),
        ("backend/src/models/appModels/a.js", "const a = new Schema({}); mongoose.model('A', a);"),
        ("backend/src/controllers/c.js", "const c = new Schema({}); mongoose.model('Ignored', c);"),
        ("backend/src/models/appModels/not-js.json", "mongoose.model('IgnoredJson', a);"),
        ("server/models/m.js", "const m = new Schema({}); mongoose.model('IgnoredMern', m);"),
    ], short="idurar")
    assert [(row["name"], row["variable"]) for row in registered_models(native)] == [("A", "a"), ("B", "b")]
    native.texts["s0"] = b"mongoose.model('B', a);"
    with pytest.raises(ValueError, match="unbound model schema"):
        registered_models(native)


def test_mongoose_writer_omission_rejected(tmp_path, monkeypatch, source_factory, record_property):
    # Keep this positive control free of mixed-uncertainty ordering: registration
    # selection is the boundary being perturbed, not unrelated schema policies.
    native = model_fixture(source_factory, tmp_path)
    native.texts["s0"] = MODEL_SOURCE.replace("  open: Schema.Types.Mixed", "  plain: String").encode()
    native.source_meta["s0"]["files"][0]["bytes"] = len(native.texts["s0"])
    native.data["source_files"][0]["original_byte_length"] = len(native.texts["s0"])
    native.data["source_files"][0]["original_hash"] = hashlib.sha256(native.texts["s0"]).hexdigest()
    good = dcp.models(native, tmp_path)
    wanted = dcp_expected.reconstruct_models(native, tmp_path)
    assert good == wanted
    p = projection.produce(native)
    assert check_package(tmp_path / "control", "data-centric", native, p, good, wanted)["status"] == "PASS_INDEPENDENT_ADAPTED_INPUT"
    original = source_syntax.model_declarations
    monkeypatch.setattr(dcp, "model_declarations", lambda n: [r for r in original(n) if r["name"] != "Child"])
    broken = dcp.models(native, tmp_path)
    assert [o["name"] for o in dcp_expected.reconstruct_models(native, tmp_path)["objects"]] == ["First", "Child", "Upload "]
    with pytest.raises(ValueError, match=r"independent JSON mismatch: (input-contract|data)\.json") as error:
        check_package(tmp_path / "omitted", "data-centric", native, p, broken, wanted)
    record_property("writer_perturbation", "writer collector omits Child registration; expected model set stays First/Child/Upload(space)")
    record_property("semantic_rejection", str(error.value))


def carrier_schema():
    proof = {"file_id": "s0", "exact_source": "CREATE TABLE B (x INT, y INT)", "start_utf8_byte": 0}
    objects = [
        {"name": "B", "columns": [{"path": "x"}, {"path": "y"}], "primary_key": ["y", "x"], "owners": [proof, proof, {"file_id": "s1"}]},
        {"name": "A", "columns": [{"path": "id"}], "primary_key": ["id"], "owners": [{"file_id": "s0"}]},
        {"name": "Orphan", "columns": [], "primary_key": [], "owners": [{"file_id": "unadmitted"}]},
    ]
    relations = [
        {"source": "B", "kind": "EXPLICIT_SQL_FOREIGN_KEY", "endpoint_status": "KNOWN_LOCAL", "source_paths": ["y", "x"], "target": "A"},
        {"source": "B", "kind": "MODEL_REFERENCE", "endpoint_status": "KNOWN_LOCAL", "source_paths": ["x"], "target": "A"},
        {"source": "B", "kind": "MODEL_REFERENCE", "endpoint_status": "UNDECLARED_IN_BOUNDARY", "source_paths": ["missing"], "target": "Absent"},
        {"source": "B", "kind": "EMBEDDED_CONTAINMENT", "endpoint_status": "KNOWN_LOCAL", "source_paths": ["embedded"], "target": "B"},
    ]
    trace = [{"ordinal": 0, "operation": "CREATE_TABLE", "object": "B", "outcome": "DECLARED", "provenance": proof},
             {"ordinal": 1, "operation": "DROP_IF_EXISTS", "object": "NotThere", "outcome": "NO_OP", "provenance": {"exact_source": "DROP TABLE IF EXISTS NotThere"}}]
    return {"objects": objects, "relationships": relations, "trace": trace,
            "uncertainty": [{"target_literal": "Absent", "status": "UNDECLARED_MODEL_ENDPOINT"}],
            "mode": "SYNTHETIC_DECLARED_SCHEMA", "boundary": {"deployed_state": "UNKNOWN", "execution": "NOT_RUN"}}


def test_carrier_fixed_order_relations_ownership_and_inventory(source_factory):
    native = source_factory([("a.js", "a"), ("b.js", "b"), ("empty.json", "")])
    units = expected.reconstruct(native)["units"]
    schema = carrier_schema()
    data, owners, inventory = carrier_expectations(schema, units)
    assert list(data) == ["B", "A", "Orphan"]
    assert data == {"B": {"columns": ["x", "y"], "primaryKey": ["y", "x"], "foreignKeys": ["y", "x"]},
                    "A": {"columns": ["id"], "primaryKey": ["id"], "foreignKeys": []},
                    "Orphan": {"columns": [], "primaryKey": [], "foreignKeys": []}}
    assert owners == [
        {"alias": "f000000", "file_id": "s0", "path": "a.js", "canonical_sha256": hashlib.sha256(b"a").hexdigest(), "schema_objects": ["B", "A"], "owner_count": 2, "source_carrier": "governed-source-view/f000000.txt"},
        {"alias": "f000001", "file_id": "s1", "path": "b.js", "canonical_sha256": hashlib.sha256(b"b").hexdigest(), "schema_objects": ["B"], "owner_count": 1, "source_carrier": "governed-source-view/f000001.txt"},
        {"alias": "f000002", "file_id": "s2", "path": "empty.json", "canonical_sha256": hashlib.sha256(b"").hexdigest(), "schema_objects": [], "owner_count": 0, "source_carrier": "governed-source-view/f000002.txt"},
    ]
    assert inventory == {"original_candidates": schema["trace"], "effective_object_names": ["B", "A", "Orphan"],
                         "uncertainty": [{"target_literal": "Absent", "status": "UNDECLARED_MODEL_ENDPOINT"}],
                         "original_candidate_count": 2, "effective_object_count": 3, "relationship_uses": 4,
                         "objects_without_admitted_owners": ["Orphan"], "labels": None, "conflicts": None, "all_unseeded": None}
    assert inventory["original_candidates"][1]["outcome"] == "NO_OP"
    assert inventory["original_candidates"][0]["provenance"]["exact_source"] == "CREATE TABLE B (x INT, y INT)"
    assert schema["boundary"] == {"deployed_state": "UNKNOWN", "execution": "NOT_RUN"}


@pytest.mark.parametrize("alteration,reason", [("relation", "data.json"), ("owner", "source-view-manifest.json")])
def test_carrier_writer_influence_rejected(tmp_path, monkeypatch, source_factory, alteration, reason, record_property):
    native = source_factory([("a.js", "a"), ("b.js", "b"), ("empty.json", "")])
    schema = carrier_schema()
    p = projection.produce(native)
    assert check_package(tmp_path / "control", "data-centric", native, p, schema, schema)["status"] == "PASS_INDEPENDENT_ADAPTED_INPUT"
    original = package.dcp_views

    def wrong(s, units):
        data, owners, inventory = copy.deepcopy(original(s, units))
        if alteration == "relation":
            data["B"]["foreignKeys"].append("missing")
        else:
            owners[0]["schema_objects"] = ["A"]
            owners[0]["owner_count"] = 1
        return data, owners, inventory

    monkeypatch.setattr(package, "dcp_views", wrong)
    with pytest.raises(ValueError, match="independent JSON mismatch: " + reason) as error:
        check_package(tmp_path / "wrong", "data-centric", native, p, schema, schema)
    record_property("writer_perturbation", alteration)
    record_property("semantic_rejection", str(error.value))


def test_shared_json_formatting_is_not_semantic_loss(tmp_path, source_factory):
    native = source_factory([("a.js", "a")])
    p = projection.produce(native)
    root = tmp_path / "package"
    assert check_package(root, "data-centric", native, p, carrier_schema(), carrier_schema())["status"] == "PASS_INDEPENDENT_ADAPTED_INPUT"
    # Reformat valid JSON without changing key order or content and reseal it.
    import json

    path = root / "data.json"
    path.write_text(json.dumps(read(path), indent=4) + "\n", encoding="utf8")
    seal(root)
    assert package.verify_package(root, "data-centric", native, expected.reconstruct(native), carrier_schema(), {"identity": "synthetic-fixed-implementation"})["status"] == "PASS_INDEPENDENT_ADAPTED_INPUT"
