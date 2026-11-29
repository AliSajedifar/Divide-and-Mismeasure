"""Create the host mount directories used for model cache, derived weights and offload."""
import argparse
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    root = parser.parse_args().data.resolve()
    for name in ("model-cache", "docker-derived-model-cache", "docker-offload"):
        directory = root / name
        directory.mkdir(parents=True, exist_ok=True)
        print(directory)
