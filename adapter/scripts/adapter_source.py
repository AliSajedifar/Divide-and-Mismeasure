"""Supported repository entry point in the selected numerical environment."""

import json
import sys
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
source = repo / "src"
if sys.version_info[:2] != (3, 11):
    raise SystemExit("Use CPython 3.11 with the Adapter dependencies installed")
sys.dont_write_bytecode = True
sys.path.insert(0, str(source))
import m2m_adapters  # noqa: E402
from m2m_adapters import cli  # noqa: E402

if (
    Path(m2m_adapters.__file__).resolve() != source / "m2m_adapters/__init__.py"
    or Path(cli.__file__).resolve() != source / "m2m_adapters/cli.py"
):
    raise SystemExit("Selected repository import origin mismatch")
print(
    json.dumps(
        {
            "route": "REPOSITORY_SOURCE",
            "executable": sys.executable,
            "source_override": str(source),
            "module_origin": m2m_adapters.__file__,
            "cli_origin": cli.__file__,
            "argv": sys.argv[1:],
        }
    ),
    file=sys.stderr,
    flush=True,
)
raise SystemExit(cli.main())
