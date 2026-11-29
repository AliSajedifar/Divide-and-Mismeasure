"""Standalone standard-library worker, executed only by the bound CPython 3.14.2."""

import hashlib
import importlib.metadata
import json
import pathlib
import sys
import time

# Direct sibling import avoids importing the numerical Adapter package on this interpreter.
from bindings import READER_DEPENDENCIES


def fact(path):
    p = pathlib.Path(path)
    byte_length = p.stat().st_size
    with p.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "path": str(p.resolve()),
        "byte_length": byte_length,
        "sha256": digest,
    }


def write(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def main():
    start = time.perf_counter()
    release, subject, output = pathlib.Path(sys.argv[1]).resolve(), sys.argv[2], pathlib.Path(sys.argv[3]).resolve()
    version = sys.argv[4] if len(sys.argv) == 5 else "046"
    if version == "046":
        from bindings import MEMBERS
    elif version == "048":
        from bindings048 import MEMBERS
    elif version == "0410":
        from bindings0410 import MEMBERS
    else:
        raise ValueError("unsupported exact Python release")
    if output.exists():
        raise ValueError("raw context already exists; authenticate/reuse explicitly")
    selected = {
        n: e for n, e in MEMBERS.items() if not n.startswith("subjects/") or n.startswith("subjects/" + subject + "/")
    }
    if not any(n.startswith("subjects/" + subject + "/") for n in selected):
        raise ValueError("unknown fixed subject")
    for name, expected in selected.items():
        actual = fact(release / name)
        if any(actual[k] != expected[k] for k in expected):
            raise ValueError("fixed release bytes changed: " + name)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(release / "reader"))
    from m2m_python_parser import common

    if pathlib.Path(common.__file__).resolve() != release / "reader/m2m_python_parser/common.py":
        raise ValueError("shadowed reader")
    dependencies = {p: importlib.metadata.version(p) for p in READER_DEPENDENCIES}
    if dependencies != READER_DEPENDENCIES:
        raise ValueError("recorded reader dependency versions changed")
    runtime_paths = {
        pathlib.Path(sys.executable),
        pathlib.Path(sys._base_executable),
        pathlib.Path(sys.prefix) / "pyvenv.cfg",
    }
    for name in ("python314.dll", "python3.dll"):
        p = pathlib.Path(sys._base_executable).parent / name
        if p.is_file():
            runtime_paths.add(p)
    for name in READER_DEPENDENCIES:
        dist = importlib.metadata.distribution(name)
        for f in dist.files or []:
            if str(f).endswith((".py", ".pyd", "METADATA", "RECORD")):
                p = pathlib.Path(dist.locate_file(f))
                if p.is_file():
                    runtime_paths.add(p)
    runtime = [fact(p) for p in sorted(runtime_paths)]
    bundle, report = common.read_neutral_package(release / "subjects" / subject)
    # Keep raw facts in the exact unchanged native package; only the authenticated view is spooled.
    del bundle
    output.mkdir(parents=True)
    write(output / "fresh-validation.json", report)
    write(
        output / "binding.json",
        {
            "format": "python" + version + "-exact-raw-v1",
            "release": str(release),
            "subject": subject,
            "input_members": selected,
            "reader_api": "m2m_python_parser.common.read_neutral_package",
            "reader_common_sha256": fact(common.__file__)["sha256"],
            "worker_sha256": fact(__file__)["sha256"],
            "runtime_files": runtime,
            "executable": sys.executable,
            "runtime_version": sys.version,
            "dependencies": dependencies,
            "validator": common.validator_identity(),
            "reader_invocations": 1,
            "seconds": time.perf_counter() - start,
        },
    )
    write(
        output / "context.json",
        {
            "format": "python" + version + "-raw-context-envelope-v1",
            "members": {
                n: {k: v for k, v in fact(output / n).items() if k != "path"}
                for n in ("binding.json", "fresh-validation.json")
            },
        },
    )
    print(
        json.dumps(
            {
                "subject": subject,
                "status": report["status"],
                "context": str(output),
                "seconds": time.perf_counter() - start,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
