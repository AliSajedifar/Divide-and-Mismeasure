"""Source syntax/rule worker, never imports a target or framework module."""

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from m2m_adapters.python_adapter.dcp_rules import load_binding
from m2m_adapters.python_adapter.raw import check, open_context, read_json


def main():
    mode, context, binding_path, artifact = sys.argv[1:]
    raw = open_context(context)
    check(
        sys.version == raw.binding["runtime_version"] and sys.version_info[:3] == (3, 14, 2),
        "exact source syntax runtime",
    )
    check(
        Path(sys.executable).resolve() == Path(raw.binding["executable"]).resolve(), "source worker executable binding"
    )
    binding = load_binding(binding_path, raw)
    if mode == "derive":
        from m2m_adapters.python_adapter.dcp_django_models import Producer

        schema = Producer(raw, binding).emit()
        Path(artifact).write_text(
            json.dumps(schema, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8"
        )
        result = {"status": "SOURCE_SCHEMA_DERIVED_NOT_YET_VERIFIED", "tables": len(schema["tables"])}
    elif mode == "verify":
        from m2m_adapters.python_adapter.dcp_django_check import Checker

        result = Checker(raw, binding).verify(read_json(artifact))
    else:
        raise ValueError("unsupported source worker mode")
    check(not any(n == "django" or n.startswith("django.") for n in sys.modules), "framework execution forbidden")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
