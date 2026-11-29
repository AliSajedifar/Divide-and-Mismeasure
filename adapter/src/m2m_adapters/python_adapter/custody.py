"""Small publication bindings, separate from scientific writer/verifier decisions."""

import importlib.metadata
import platform
import stat
import sys
from pathlib import Path

from ..core.stopwords import stopword_identity
from .contract import POLICY, TREATMENTS
from .raw import authenticate_release, canonical, check, identity, read_json, sha
from .versions import binding_version


def implementation_identity(method):
    here = Path(__file__).parent
    names = [
        "bindings.py",
        "bindings048.py",
        "versions.py",
        "successor.py",
        "contract.py",
        "raw.py",
        "custody.py",
        "projection.py",
        "writer.py",
        "verify.py",
        "reader_worker.py",
    ]
    if method == "data-centric":
        names += sorted(p.name for p in here.glob("dcp*.py"))
    paths = [here / n for n in names]
    paths += [here.parent / "core" / n for n in ("text.py", "stopwords.py", "serialization.py", "contracts.py", "producer_snapshot.py")]
    files = {str(p.relative_to(here.parent)).replace("\\", "/"): identity(p) for p in paths}
    numerical = {
        "executable": sys.executable,
        "implementation": platform.python_implementation(),
        "version": sys.version,
        "dependencies": {n: importlib.metadata.version(n) for n in ("numpy", "pyarrow", "pandas")},
    }
    record = {
        "files": files,
        "english_stopwords": stopword_identity(),
        "numerical_runtime": numerical,
        "policy_sha256": sha(canonical(POLICY)),
        "treatment": TREATMENTS[method],
    }
    return {**record, "digest": sha(canonical(record))}


def package_inventory(root):
    """All regular contained members, including terminal metadata in its own role."""
    root = Path(root)
    result = {}
    for p in [root, *sorted(root.rglob("*"))]:
        mode = p.lstat()
        check(not p.is_symlink() and not (getattr(mode, "st_file_attributes", 0) & 0x400), "linked package member")
        check(p.resolve().is_relative_to(root.resolve()), "package member escapes root")
        check(stat.S_ISDIR(mode.st_mode) or stat.S_ISREG(mode.st_mode), "nonregular package member")
        if stat.S_ISREG(mode.st_mode):
            result[p.relative_to(root).as_posix()] = identity(p)
    return result


def package_members(root):
    return {
        k: v
        for k, v in package_inventory(root).items()
        if k not in {"manifest.json", "receipt.json", "publication.json"}
    }


def authenticate_context_binding(binding):
    """Fresh byte authentication; does not rerun the Parser or reconstruct semantics."""
    path = Path(binding["context_path"])
    check(identity(path / "context.json")["sha256"] == binding["context_sha256"], "raw context envelope changed")
    envelope = read_json(path / "context.json")
    check(set(envelope["members"]) == {"binding.json", "fresh-validation.json"}, "raw context membership")
    for name, expected in envelope["members"].items():
        check(identity(path / name) == expected, "raw context member changed")
    original = {k: v for k, v in binding.items() if k not in {"context_path", "context_sha256"}}
    check(read_json(path / "binding.json") == original, "raw context binding changed")
    check(
        authenticate_release(binding["release"], binding["subject"], binding_version(binding)) == binding["input_members"],
        "raw input dependency identity",
    )
    for item in binding["runtime_files"]:
        check(identity(item["path"]) == {k: item[k] for k in ("byte_length", "sha256")}, "reader runtime bytes changed")


def publication_dependencies(raw, method, dcp_binding=None):
    from ..core.producer_snapshot import runtime_identity

    authenticate_context_binding(raw.binding)
    result = {"implementation": implementation_identity(method), "runtime": runtime_identity()}
    if method == "data-centric":
        from .dcp_rules import load_binding

        result["dcp_binding"] = identity(dcp_binding)
        result["dcp_subject"] = load_binding(dcp_binding, raw)
    return result


def final_publication_check(root, raw, method, receipt, dependencies, dcp_binding=None):
    """Last writer boundary: bytes/dependencies only, no second semantic reconstruction."""
    check(publication_dependencies(raw, method, dcp_binding) == dependencies, "publication dependency changed")
    manifest = read_json(root / "manifest.json")
    check(
        identity(root / "manifest.json")["sha256"] == receipt["manifest_sha256"], "manifest changed after verification"
    )
    check(read_json(root / "receipt.json") == receipt, "fresh receipt changed after verification")
    publication = {
        "status": "PUBLISHED_ADAPTED_INPUT",
        "method": method,
        "subject": raw.subject,
        "manifest_sha256": receipt["manifest_sha256"],
        "receipt_sha256": sha(canonical(receipt)),
    }
    check(read_json(root / "publication.json") == publication, "publication terminal changed")
    actual = package_inventory(root)
    expected = {
        **manifest,
        **{
            name: {"byte_length": len(canonical(value)), "sha256": sha(canonical(value))}
            for name, value in (
                ("manifest.json", manifest),
                ("receipt.json", receipt),
                ("publication.json", publication),
            )
        },
    }
    check(actual == expected, "payload membership/hash/size changed after verification")
