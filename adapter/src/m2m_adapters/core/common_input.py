"""Method-independent common intake; the Parser common leaf owns all rules."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .contracts import ParserPackageError

INPUT_MODE = "common-bundle-v1"


class CommonPackageContext:
    """Expose common data directly, without emulating a Java SubjectIndex.

    The caller provisions trusted Parser/Adapter library roots. No analyzed
    source directory is imported or added to sys.path, and no stored producer
    independent-census PASS is promoted into current consumer evidence.
    """

    @classmethod
    def open(cls, root: str | Path) -> CommonPackageContext:
        from m2m_python_parser import common

        context = cls()
        context.root = Path(root)
        try:
            context.bundle, context.validation = common.read_neutral_package(context.root)
        except (common.CoreError, OSError) as error:
            raise ParserPackageError("common intake: " + str(error)) from error
        context.common_authority = {
            "module": common.__name__,
            "module_origin": str(Path(common.__file__).resolve()),
            "implementation": common.IMPLEMENTATION,
            "contract": common.CONTRACT,
            "schema_sha256": context.validation["validator"]["schema_sha256"],
            "reader_api": "m2m_python_parser.common.read_neutral_package",
        }
        return context

    def inspection(self) -> dict[str, Any]:
        """Read-only result of this fresh intake; not a method acceptance claim."""
        return {
            "input_mode": INPUT_MODE,
            "status": "ADAPTER_COMMON_INTAKE_VERIFIED",
            "bundle": self.bundle,
            "validation": self.validation,
            "common_authority": self.common_authority,
            "execution_boundary": {
                "C1": "PENDING",
                "method_execution": "NOT_PERFORMED",
                "method_modules_loaded": sorted(
                    name
                    for name in sys.modules
                    if name.startswith("m2m_adapters.adapters")
                    or name in {"m2m_adapters.run", "m2m_adapters.campaign"}
                    or name.startswith("m2m_adapters.go_adapter")
                ),
                "parser_frontend_loaded": sorted(
                    name
                    for name in sys.modules
                    if name
                    in {
                        "m2m_python_parser.native",
                        "m2m_python_parser.cli",
                        "m2m_python_parser.intake",
                        "m2m_python_parser.relationships",
                        "m2m_python_parser.scopes",
                    }
                ),
                "optional_scientific_modules_loaded": sorted(
                    name
                    for name in sys.modules
                    if name.split(".")[0] in {"numpy", "scipy", "pandas", "sklearn", "torch", "gensim", "ijson"}
                ),
            },
        }
