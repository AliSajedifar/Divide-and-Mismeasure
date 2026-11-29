"""Produce and independently verify one Java projection with an installed m2m_adapters CLI."""
import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter-python", required=True, type=Path)
    parser.add_argument("--input-root", required=True, type=Path)
    parser.add_argument("--input-mode", choices=["r10-selected-packages-v1", "export-v1"], default="r10-selected-packages-v1")
    parser.add_argument("--method", required=True, choices=["hierdec", "msextractor", "mo2om", "rldec", "magnet", "data-centric", "monoembed"])
    parser.add_argument("--subject", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    cli = [str(args.adapter_python.resolve(strict=True)), "-I", "-B", "-m", "m2m_adapters"]
    origin = args.input_root.resolve(strict=True)
    destination = args.out.resolve()
    if destination.is_relative_to(origin) or origin.is_relative_to(destination):
        parser.error("Choose separate input and output directories")
    destination.mkdir(parents=True, exist_ok=False)
    common = ["--input-mode", args.input_mode, "--input-root", str(origin)]
    reply = subprocess.run([*cli, "adapt", *common, "--method", args.method, "--subject", args.subject,
                            "--output-root", str(destination)], stdout=subprocess.PIPE, text=True)
    sys.stdout.write(reply.stdout)
    if reply.returncode:
        return reply.returncode
    record = json.loads(reply.stdout.strip().splitlines()[-1])
    package = Path(record["run_root"]).resolve(strict=True)
    if not package.is_relative_to(destination):
        raise ValueError("Producer returned a directory outside its requested output")
    result = subprocess.run([*cli, "verify-run", *common, "--run-root", str(package)])
    if result.returncode:
        return result.returncode
    if record["terminal"] != "EMITTED_EXPLICIT_ADAPTED_INPUT":
        print(record["terminal"], file=sys.stderr)
        return 2
    print(package)
    return 0


if __name__ == "__main__":
    sys.exit(main())
