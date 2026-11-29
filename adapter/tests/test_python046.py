import base64
import copy
import json

import numpy as np
import pytest

from m2m_adapters.core.serialization import read_parquet_matrix, write_json, write_jsonl, write_parquet
from m2m_adapters.python_adapter.custody import package_members
from m2m_adapters.python_adapter.projection import Projection
from m2m_adapters.python_adapter.raw import Raw, sha
from m2m_adapters.python_adapter.verify import Expected, verify_package, words
from m2m_adapters.python_adapter.writer import write_payload


def fixture_bundle():
    texts = {
        "a": "def HTTP2Thing():\n    return public_value\n",
        "b": "class Keep:\n    pass\ndef other():\n    return HTTP2Thing()\n",
        "c": "",
    }
    files = [
        {
            "id": k,
            "path": k + ".py",
            "role": "APPLICATION",
            "origin": "GIT_BLOB",
            "sha256": sha(t.encode()),
            "byte_length": len(t.encode()),
            "bytes_base64": base64.b64encode(t.encode()).decode(),
            "parse_status": "PARSED",
        }
        for k, t in texts.items()
    ]

    def entity(i, k, f, owner=None):
        e = {
            "id": i,
            "kind": k,
            "native_kind": {"MODULE": "MODULE", "EXECUTABLE": "FUNCTION", "TYPE": "CLASS"}[k],
            "file_id": f,
            "name": i,
            "span": [0, len(texts[f].encode())],
            "availability": "AVAILABLE",
        }
        if owner:
            e["owner_id"] = owner
        return e

    es = [entity("m" + k, "MODULE", k) for k in texts] + [
        entity("fa", "EXECUTABLE", "a", "ma"),
        entity("fb", "EXECUTABLE", "b", "mb"),
        entity("tb", "TYPE", "b", "mb"),
    ]

    def rel(i, q, source, target, owner="fa", **kw):
        r = {
            "id": i,
            "context_id": "ctx",
            "question": q,
            "subrole": "MODULE_SELECTION" if q == "IMPORT_TARGET" else "MAIN",
            "status": "RESOLVED_LOCAL",
            "completeness": "COMPLETE_WITHIN_CONTEXT",
            "unknown_remainder": False,
            "candidates": [],
            "target": {"id": target, "address_kind": "ENTITY", "locality": "LOCAL"},
            "cause": "",
            "guard": "UNCONDITIONAL",
            "type_purpose": "RUNTIME",
            "route": "PROVIDER" if q == "IMPORT_TARGET" else "",
            "route_complete": q == "IMPORT_TARGET",
            "site": {
                "id": i + "site",
                "file_id": source,
                "owner_id": owner,
                "evaluation_owner_id": owner,
                "evaluation_role": "BODY",
                "span": [0, 1],
            },
        }
        r.update(kw)
        return r

    rs = [
        rel("call", "CALLABLE_DECLARATION", "a", "fb"),
        rel("self", "CALLABLE_DECLARATION", "a", "fa"),
        rel("type", "CALLABLE_DECLARATION", "a", "tb"),
        rel("import1", "IMPORT_TARGET", "a", "mb"),
        rel("import2", "IMPORT_TARGET", "a", "fb"),
        rel("route", "IMPORT_TARGET", "a", "mb", route="UNKNOWN", route_complete=False),
        rel("base", "BASE_DECLARATION", "a", "tb"),
        rel(
            "partial",
            "CALLABLE_DECLARATION",
            "a",
            "fb",
            status="RECOVERED_PARTIAL",
            completeness="PARTIAL",
            unknown_remainder=True,
            cause="EAGER_MODULE_BINDING_UNCERTAIN",
        ),
    ]
    rs[4]["site"] = copy.deepcopy(rs[3]["site"])
    rs[4]["subrole"] = "EXPORT_LOOKUP"
    rs[-1]["candidates"] = [rs[-1].pop("target")]
    return {
        "source_files": files,
        "entities": es,
        "relations": rs,
        "build_units": [],
        "repository_snapshots": [{"git": {"commit": "fixture", "tree": "fixture"}}],
        "analysis": {"context_id": "ctx", "implementation": "m2m-python-parser-0.4.6-semantic-review-fixes"},
    }


def context():
    return Raw(fixture_bundle(), "lms")


def test_independent_known_policy_values():
    p = Projection(context())
    e = Expected(context())
    assert np.array_equal(p.calls, np.array([[1, 2, 0], [0, 0, 0], [0, 0, 0]], dtype=float))
    assert p.layers["IMPORT_TARGET"][0, 1] == 1
    assert p.layers["BASE_DECLARATION"][0, 1] == 1
    assert p.interactions[0, 1] == 4
    assert e.ledger == p.ledger and e.contributions == p.contributions
    assert p.ledger[5]["disposition"] == "IMPORT_ROUTE_CONTEXT_ONLY"
    assert p.ledger[-1]["disposition"] == "NON_STRONG_RETAINED" and p.ledger[-1]["candidates"]
    assert p.contributions[-1]["request_ids"] == ["import1", "import2"]
    assert np.array_equal(p.adjacency(), np.array([[0, 1], [1, 0]], dtype=float))
    assert "public" in p.tfidf.vocabulary and "return" not in p.tfidf.vocabulary
    assert p.vocabulary["document_count"] == 3 and not p.tfidf.matrix[2].any()
    assert np.allclose(p.tfidf.matrix, e.vectors, rtol=1e-12, atol=1e-12)
    assert p.observations() == e.observations()


def test_unicode_tokens_and_evaluation_owner():
    assert words("HTTPServer foo_2Bar élève async match") == [
        "http",
        "server",
        "foo",
        "2",
        "bar",
        "élève",
        "async",
        "match",
    ]
    b = fixture_bundle()
    b["relations"][0]["site"]["evaluation_owner_id"] = "ma"
    p = Projection(Raw(b, "lms"))
    assert p.ledger[0]["operation_disposition"] == "EVALUATION_OWNER_NOT_EXECUTABLE"
    assert not p.adjacency().any()


@pytest.mark.parametrize("method", ["rldec", "mo2om", "msextractor", "hierdec", "magnet", "monoembed"])
def test_actual_files_against_independent_reconstruction(tmp_path, method):
    raw = context()
    p = Projection(raw)
    e = Expected(raw)
    write_payload(tmp_path, p, method)
    assert verify_package(tmp_path, raw, e, published=False)["status"] == "INDEPENDENT_ADAPTER_FIDELITY_VERIFIED"


@pytest.mark.parametrize(
    "mutation", ["value", "axes", "document", "ledger", "contributors", "denominator", "vocabulary", "terminal"]
)
def test_resealed_wrong_artifact_is_rejected(tmp_path, mutation):
    raw = context()
    write_payload(tmp_path, Projection(raw), "rldec")
    if mutation in ("value", "axes"):
        p = tmp_path / "class_interactions.parquet"
        a, r, c = read_parquet_matrix(p)
        if mutation == "value":
            a[0, 1] += 1
        else:
            r[0], r[1] = r[1], r[0]
        write_parquet(p, a, r, c)
    elif mutation in ("document", "ledger", "contributors"):
        name = {
            "document": "source-documents.jsonl",
            "ledger": "request-dispositions.jsonl",
            "contributors": "relation-contributions.jsonl",
        }[mutation]
        rows = [json.loads(l) for l in (tmp_path / name).read_text().splitlines()]
        if mutation == "document":
            rows[-1]["content"] = "fabricated"
        elif mutation == "ledger":
            rows[-1]["unknown_remainder"] = False
        else:
            rows[-1]["request_ids"] = ["import1", "import1"]
        write_jsonl(tmp_path / name, rows)
    elif mutation == "denominator":
        p = tmp_path / "observations.json"
        o = json.loads(p.read_text())
        o["true_model_relationship_population"] = 0
        write_json(p, o)
    elif mutation == "vocabulary":
        p = tmp_path / "vocabulary.json"
        o = json.loads(p.read_text())
        o["document_count"] = 2
        write_json(p, o)
    else:
        p = tmp_path / "input-contract.json"
        o = json.loads(p.read_text())
        o["method_execution"] = True
        write_json(p, o)
    write_json(tmp_path / "manifest.json", package_members(tmp_path))
    with pytest.raises(ValueError):
        verify_package(tmp_path, raw, published=False)


@pytest.mark.parametrize("mutation", ["dangling", "kind", "owner", "context"])
def test_native_join_contradictions_rejected(mutation):
    b = fixture_bundle()
    if mutation == "dangling":
        b["relations"][0]["target"]["id"] = "missing"
    elif mutation == "kind":
        b["relations"][0]["target"]["id"] = "mb"
    elif mutation == "owner":
        b["relations"][0]["site"]["evaluation_owner_id"] = "mb"
    else:
        b["relations"][0]["context_id"] = "stale"
    with pytest.raises(ValueError):
        Raw(b, "lms")
