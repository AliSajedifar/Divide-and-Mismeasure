"""Acquire or verify the exact offline UniXcoder snapshot used by the Java launcher."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "scripts"))
from pinned_assets import acquire


def main():
    spec = json.loads((ROOT / "config/model.json").read_bytes())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=ROOT / spec["path"])
    target = parser.parse_args().dest.resolve()
    for item in spec["files"]:
        name = item["file"]
        acquire(target / name, item, f"https://huggingface.co/{spec['model_id']}/resolve/{spec['revision']}/{name}")
    print("Verified UniXcoder", spec["revision"], target)


if __name__ == "__main__":
    main()
