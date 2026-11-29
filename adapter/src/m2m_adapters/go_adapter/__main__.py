"""Explicit Go input-generation entry point, separate from scientific execution."""

from __future__ import annotations

import argparse
from pathlib import Path

from .campaign import campaign


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--locator", type=Path, required=True)
    parser.add_argument("--validator-identity", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    args = parser.parse_args()
    result = campaign(args.locator, args.validator_identity, args.output_root)
    print(result["gate"])
    return 0 if result["verified_count"] == 35 else 2


if __name__ == "__main__":
    raise SystemExit(main())
