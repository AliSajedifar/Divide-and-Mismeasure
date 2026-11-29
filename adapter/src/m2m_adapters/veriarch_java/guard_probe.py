"""Prove actual forbidden entry points fail before their bodies or transport."""

import argparse
import importlib.util
from pathlib import Path
import socket
import subprocess
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input-dir", type=Path, required=True)
    ap.add_argument("--runtime-root", type=Path, required=True)
    ap.add_argument("--result", type=Path, required=True)
    args = ap.parse_args()
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("parser_b_consumer", args.input_dir / "consumer.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    c.configure_runtime(args.runtime_root, c.read(args.input_dir / "runtime-binding.json"))
    from veriarch import preparation, pilot_java, pilot_ollama

    cases = [
        ("native_A_preparation", lambda: preparation.prepare_project(None, None)),
        ("native_Java_parser", lambda: pilot_java.parse_project(None)),
        ("native_model_generation", lambda: pilot_ollama.PilotOllamaClient.generate(None, "guard probe")),
        ("process_launch", lambda: subprocess.run([sys.executable, "-c", "raise AssertionError('must never launch')"])),
        ("network_connect", lambda: socket.create_connection(("127.0.0.1", 9))),
    ]
    results = []
    for name, operation in cases:
        c.install_data_only_guard()
        try:
            operation()
        except RuntimeError as error:
            c.require(str(error).startswith("DATA_ONLY_FORBIDDEN:"), "unrelated guard failure")
            results.append(dict(check=name, status="PASS_BLOCKED_BEFORE_WORK", reason=str(error)))
        else:
            raise AssertionError("unguarded operation: " + name)
    c.write(
        args.result,
        dict(
            status="PASS",
            command=sys.argv,
            checks=results,
            parser_extractions=0,
            model_calls=0,
            processes_launched=0,
            network_connections=0,
        ),
    )
    print(c.canonical(dict(status="PASS", guard_cases=len(results))))


if __name__ == "__main__":
    main()
