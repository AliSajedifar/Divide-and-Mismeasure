"""Rebuild or verify the file bindings used by the six method images."""
import argparse
import hashlib
import json
from pathlib import Path


def digest(p):
    with Path(p).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def inventory(paths, root):
    return {str(p.relative_to(root)).replace('\\', '/'): {'bytes': p.stat().st_size, 'sha256': digest(p)} for p in sorted(paths)}

ROOT = Path(__file__).resolve().parents[1]


def selected(method):
    docker = ROOT / method / "docker"
    paths = set()
    for line in (docker / "Dockerfile").read_text().splitlines():
        if not line.startswith("COPY ") or line.startswith("COPY --from="):
            continue
        for source in line.split()[1:-1]:
            path = ROOT / source
            if path == docker / "source-inventory.json":
                continue
            if not path.exists() or not path.resolve().is_relative_to(ROOT):
                raise ValueError(f"Missing build input: {path}")
            if path.is_dir():
                paths.update(p for p in path.rglob("*") if p.is_file() and
                             "__pycache__" not in p.parts and p.suffix not in (".pyc", ".pyo"))
            else:
                paths.add(path)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["generate", "check"])
    parser.add_argument("method", choices=["hierdec", "msextractor", "mo2om", "rldec", "data-centric", "magnet"])
    args = parser.parse_args()
    docker = ROOT / args.method / "docker"
    manifest = docker / "source-inventory.json"
    if args.action == "generate":
        entries = inventory(selected(args.method), ROOT)
        manifest.write_text(json.dumps(entries, indent=2) + "\n")
        allowed = sorted(set(entries) | {manifest.relative_to(ROOT).as_posix()})
        (docker / "Dockerfile.dockerignore").write_text("**\n" + "".join("!" + name + "\n" for name in allowed))
    entries = json.loads(manifest.read_bytes())
    if not entries or inventory([ROOT / name for name in entries], ROOT) != entries:
        raise ValueError("Image source or dependency declaration differs from its inventory")
    print(args.method, len(entries), "build inputs verified")


if __name__ == "__main__":
    main()
