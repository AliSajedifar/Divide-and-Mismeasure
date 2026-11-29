"""Run the Java Additional5 entry point from this checkout."""
import sys
from pathlib import Path

if sys.version_info[:2] != (3, 11):
    raise SystemExit("Use CPython 3.11 with the Adapter dependencies installed")
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from m2m_adapters.java_additional5.run import main

raise SystemExit(main())
