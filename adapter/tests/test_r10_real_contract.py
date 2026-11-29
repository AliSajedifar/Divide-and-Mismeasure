"""Authentic r10 wrapper regression, using the pinned production contracts.

The fixture records retain their original package hash and JSON pointers. No
synthetic schema replaces a production definition in these tests.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from m2m_adapters.core.contracts import BASE_SCHEMA_SHA256, EXTENSION_SCHEMA_SHA256, ParserPackageError
from m2m_adapters.core.custody import _validate_extension_item, _ValidatorBundle
from m2m_adapters.core.profile import _data_path
from m2m_adapters.core.r10_occurrences import SCHEMA_FILE, SCHEMA_SHA256, composed_schema

FIXTURES = Path(__file__).parent / "fixtures" / "r10-contract"


@pytest.fixture(scope="module")
def validators():
    schemas = []
    for path, digest in (
        (FIXTURES / "bundle.schema.json", BASE_SCHEMA_SHA256),
        (FIXTURES / "java-static-semantics-extension-v1-schema-r2.json", EXTENSION_SCHEMA_SHA256),
        (_data_path("schemas", SCHEMA_FILE), SCHEMA_SHA256),
    ):
        raw = path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest
        schemas.append(json.loads(raw))
    return _ValidatorBundle(schemas[0], schemas[1], annotation_schema=composed_schema(schemas[0], schemas[2]))


def check(bundle, wrapper, **bindings):
    return _validate_extension_item(
        wrapper,
        *bundle.extension_validators(),
        analysis_id=bindings.get("analysis_id", wrapper["payload"]["base_analysis_id"]),
        label="authentic Ticket Monster r10 wrapper",
        annotation_validator=bundle.annotation_validator(),
    )


@pytest.mark.parametrize("namespace", ["annotationoccurrences", "staticsemantics"])
def test_authentic_r10_namespace_dispatch(validators, namespace):
    sample = json.loads((FIXTURES / f"{namespace}.json").read_text())
    assert sample["input_sha256"] == "fe773654e2b824230fb1fff2d74e508e5bb7303a9dcf2b84dca4b336ddee1c5f"
    payload = sample["wrapper"]["payload"]
    if namespace == "annotationoccurrences":
        assert sample["pointer"] == "/extensions/8"
        slices = {row.get("exact_source_slice") for row in payload["occurrence_terminals"]}
        assert {"rollback", "true", '"serial"'} <= slices
    else:
        assert sample["pointer"] == "/extensions/91"
        constructors = [row["name"] for row in payload["declarations"] if row["kind"] == "EXECUTABLE_DETAIL"]
        assert constructors == ["SeatAllocationException"] * 4
    assert check(validators, sample["wrapper"])[0] == sample["wrapper"]["id"]


@pytest.mark.parametrize(
    "case",
    [
        "unknown_fifth",
        "wrong_array",
        "missing_assurance_member",
        "bad_terminal",
        "wrong_source",
        "wrong_analysis",
        "wrong_namespace",
        "nested_resolution",
        "nested_value",
    ],
)
def test_authentic_r10_mutations_rejected(validators, case):
    wrapper = deepcopy(json.loads((FIXTURES / "annotationoccurrences.json").read_text())["wrapper"])
    payload = wrapper["payload"]
    bindings = {}
    if case == "unknown_fifth":
        payload["unknown_supplement"] = []
    elif case == "wrong_array":
        payload["application_values"] = {}
    elif case == "missing_assurance_member":
        del payload["assurance"]["census_occurrences"]
    elif case == "bad_terminal":
        payload["occurrence_terminals"][0]["span"]["start_utf8_byte"] = "0"
    elif case == "wrong_source":
        payload["source_file_id"] = "file:" + "0" * 64
    elif case == "wrong_analysis":
        bindings["analysis_id"] = "analysis:" + "0" * 64
    elif case == "wrong_namespace":
        wrapper["namespace"] = "org.mono2micro.java.staticsemantics"
    else:
        # These are malformed nested producer records, not an inferred schema.
        terminal = payload["occurrence_terminals"][0]
        base = {
            "id": wrapper["id"],
            "semantic_key": "mutation-carrier",
            "annotation_target_fact_id": wrapper["id"],
            "target_id": terminal["target_id"],
            "target_kind": "TYPE_USE",
            "annotation_type": "Mutation",
            "type_resolution": {
                "status": "NOT_APPLICABLE",
                "requested": False,
                "attempted": False,
                "candidates": [],
                "diagnostic_ids": [],
                "cause_code": "NOT_APPLICABLE",
            },
            "span": terminal["span"],
            "exact_source_slice": terminal["exact_source_slice"],
            "member_values": [],
            "requirement_refs": [],
        }
        payload["application_values"] = [base]
        if case == "nested_resolution":
            base["type_resolution"]["requested"] = "true"
        else:
            base["member_values"] = [{"origin": "DEFAULT"}]
    with pytest.raises(ParserPackageError):
        check(validators, wrapper, **bindings)


def test_real_base_payload_stays_strict(validators):
    wrapper = json.loads((FIXTURES / "staticsemantics.json").read_text())["wrapper"]
    wrapper["payload"]["declarations"][0]["source_order_ordinal"] = "invalid"
    with pytest.raises(ParserPackageError):
        check(validators, wrapper)
