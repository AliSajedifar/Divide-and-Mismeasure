"""Acquire or verify pinned MiniLM weights, NLTK archives and Java frontend dependencies."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "scripts"))
from pinned_assets import acquire, corpus_url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=ROOT / "resources")
    target = parser.parse_args().dest.resolve()
    manifest = json.loads((ROOT / "config/resource-binding.json").read_bytes())
    for item in manifest["files"]:
        path = Path(item["path"])
        if path.parts[0] == "huggingface":
            _, model, _, revision, *filename = path.parts
            repo = "/".join(model.split("--")[1:])
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{'/'.join(filename)}"
        else:
            url = corpus_url(path.name)
        acquire(target / path, item, url)
    for jar in json.loads((ROOT / "config/java-dependencies.json").read_bytes()):
        acquire(target / jar["path"], jar, jar["url"])
    print("Verified DCP resources", target)


if __name__ == "__main__":
    main()
