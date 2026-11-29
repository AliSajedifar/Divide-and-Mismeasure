"""Bridge to the already-bound syntax interpreter; no dependency installation."""

import json
import subprocess
from pathlib import Path

from .raw import check


def source_worker(raw, binding_path, mode, artifact):
    worker = Path(__file__).with_name("dcp_django_worker.py")
    command = [
        raw.binding["executable"],
        "-B",
        str(worker),
        mode,
        raw.binding["context_path"],
        str(Path(binding_path).resolve()),
        str(Path(artifact).resolve()),
    ]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=600)
    check(result.returncode == 0, "source-only Django " + mode + " failed: " + result.stderr)
    response = json.loads(result.stdout)
    check(
        response["status"]
        == (
            "SOURCE_SCHEMA_DERIVED_NOT_YET_VERIFIED"
            if mode == "derive"
            else "INDEPENDENT_SOURCE_RECONSTRUCTION_VERIFIED"
        ),
        "source worker result",
    )
    return response
