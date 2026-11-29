"""Authenticated immutable raw view; deliberately no projection decisions here."""

import base64
import hashlib
import json
from pathlib import Path

from .versions import binding_version, members


def canonical(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n"
    ).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def identity(path):
    path = Path(path)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"byte_length": path.stat().st_size, "sha256": digest}


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key: " + key)
            result[key] = value
        return result

    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def authenticate_release(release, subject, version="046"):
    release = Path(release).resolve(strict=True)
    selected = {
        name: expected
        for name, expected in members(version).items()
        if not name.startswith("subjects/") or name.startswith("subjects/" + subject + "/")
    }
    check(any(name.startswith("subjects/" + subject + "/") for name in selected), "unknown subject")
    for name, expected in selected.items():
        path = (release / name).resolve(strict=True)
        check(path.is_relative_to(release) and identity(path) == expected, "fixed release member changed: " + name)
    return selected


class Raw:
    def __init__(self, bundle, subject, binding=None):
        self.bundle, self.subject, self.binding = bundle, subject, binding
        producer_versions = {
            "m2m-python-parser-0.4.6-semantic-review-fixes": "046",
            "m2m-python-parser-0.4.8-namespace-receipt": "048",
            "m2m-python-parser-0.4.10-bounded-call-provenance": "0410",
        }
        producer = bundle["analysis"].get("implementation")
        check(producer in producer_versions, "unsupported Python producer")
        self.version = binding_version(binding) if binding else producer_versions[producer]
        check(self.version == producer_versions[producer], "producer and raw binding version disagree")
        if self.version == "0410":
            policy = bundle["analysis"]["interpretation"]
            check(policy.get("call_member_policy") == "SOURCE_MEMBER_CANDIDATES_C3_OPEN_RECEIVERS_NO_EXACT_DISPATCH_V1", "0410 member policy")
            view = policy.get("source_view", {})
            check(not view.get("files") and not view.get("authorities"), "0410 Core route cannot expose bounded source views")
        self.files = {f["id"]: f for f in bundle["source_files"]}
        self.entities = {e["id"]: e for e in bundle["entities"]}
        self.refs = dict(self.entities)
        self.refs.update({p["id"]: p for u in bundle["build_units"] for p in u["provider_symbols"]})
        for provider in self.refs.values():
            if provider["kind"] == "NAMESPACE":
                check(self.version in {"048", "0410"} and provider["id"] not in self.entities, "namespace version/physical entity")
                check(not ({"file_id", "span", "module_id", "owner_id"} & provider.keys()), "physical namespace provider")
                check(bundle["analysis"]["interpretation"].get("namespace_policy") == "SOURCELESS_NAMESPACE_INPUT_PORTIONS_V1", "namespace policy")
        self.source = {f["id"]: base64.b64decode(f["bytes_base64"], validate=True) for f in self.files.values()}
        check(
            len(self.files) == len(bundle["source_files"]) and len(self.entities) == len(bundle["entities"]),
            "duplicate native identity",
        )
        for key, f in self.files.items():
            b = self.source[key]
            check(sha(b) == f["sha256"] and len(b) == f["byte_length"], "source hash/size")
            b.decode("utf-8")
        for e in self.entities.values():
            check(e["file_id"] in self.files, "entity file")
            a, b = e["span"]
            check(0 <= a <= b <= len(self.source[e["file_id"]]), "entity span")
            if "owner_id" in e:
                parent = self.entities.get(e["owner_id"])
                check(
                    parent is not None
                    and parent["file_id"] == e["file_id"]
                    and parent["span"][0] <= a <= b <= parent["span"][1],
                    "native owner containment",
                )
        kinds = {
            "CALLABLE_DECLARATION": {"EXECUTABLE", "TYPE"},
            "BASE_DECLARATION": {"TYPE"},
            "IMPORT_TARGET": {"MODULE", "TYPE", "EXECUTABLE", "PARAMETER", "DATA"},
            "MODEL_RELATION_TARGET": {"TYPE"},
        }
        seen = set()
        for r in bundle["relations"]:
            check(r["id"] not in seen, "duplicate request")
            seen.add(r["id"])
            check(r["context_id"] == bundle["analysis"]["context_id"], "stale relation context")
            site = r["site"]
            for owner in ("owner_id", "evaluation_owner_id"):
                check(
                    site[owner] in self.entities and self.entities[site[owner]]["file_id"] == site["file_id"],
                    "site owner",
                )
            for ref in [r["target"]] if "target" in r else r["candidates"]:
                allowed = kinds[r["question"]]
                if self.version in {"048", "0410"} and r["question"] == "IMPORT_TARGET" and r["subrole"] in {"MODULE_SELECTION", "EXPORT_LOOKUP"}:
                    allowed = allowed | {"NAMESPACE"}
                check(
                    ref["id"] in self.refs and self.refs[ref["id"]]["kind"] in allowed,
                    "dangling/wrong-kind reference",
                )
                check((ref["address_kind"] == "ENTITY") == (ref["id"] in self.entities), "address kind")
            if r["status"] == "RESOLVED_LOCAL":
                check("target" in r and not r["candidates"] and not r["unknown_remainder"], "resolved reference shape")
            elif r["status"] == "RECOVERED_PARTIAL":
                check(
                    "target" not in r
                    and len(r["candidates"]) == 1
                    and r["unknown_remainder"]
                    and r["completeness"] == "PARTIAL",
                    "partial reference shape",
                )
        self.git = bundle["repository_snapshots"][0]["git"]


def open_context(path):
    path = Path(path).resolve(strict=True)
    envelope = read_json(path / "context.json")
    for name, expected in envelope["members"].items():
        check(name in ("binding.json", "fresh-validation.json"), "raw context unexpected member")
        check(identity(path / name) == expected, "raw context member changed")
    check(set(envelope["members"]) == {"binding.json", "fresh-validation.json"}, "raw context membership")
    binding = read_json(path / "binding.json")
    version = binding_version(binding)
    fixed = members(version)
    current = authenticate_release(binding["release"], binding["subject"], version)
    check(current == binding["input_members"], "raw input dependency identity")
    report = read_json(path / "fresh-validation.json")
    check(
        report["status"] == "VALID"
        and report["bundle_sha256"] == fixed[f"subjects/{binding['subject']}/semantic-bundle.json"]["sha256"],
        "reader receipt",
    )
    check(binding["reader_api"] == "m2m_python_parser.common.read_neutral_package", "reader API")
    check(
        binding["reader_common_sha256"] == fixed["reader/m2m_python_parser/common.py"]["sha256"],
        "reader implementation",
    )
    for item in binding["runtime_files"]:
        check(identity(item["path"]) == {k: item[k] for k in ("byte_length", "sha256")}, "reader runtime bytes changed")
    bundle = read_json(Path(binding["release"]) / "subjects" / binding["subject"] / "semantic-bundle.json")
    return Raw(
        bundle,
        binding["subject"],
        {**binding, "context_path": str(path), "context_sha256": identity(path / "context.json")["sha256"]},
    )
