"""Acquire or verify the WordNet archive used by the identifier tokenizer."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "scripts"))
from pinned_assets import acquire, corpus_url

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=ROOT / "resources/nltk_data")
    archive = parser.parse_args().dest.resolve() / "corpora/wordnet.zip"
    acquire(archive, {"bytes": 10775600, "sha256": "cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59"},
            corpus_url(archive.name))
    print("Verified WordNet", archive)
