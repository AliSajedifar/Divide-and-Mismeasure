"""Explicit Python commands, isolated from existing Java/Go orchestration."""

import argparse
import gc
import json
import subprocess
import time
from pathlib import Path

from ..core.serialization import write_json
from .contract import METHODS, SUBJECTS
from .projection import Projection
from .raw import check, identity, open_context
from .verify import Expected, verify_package
from .writer import publish


def main(argv):
    version = "048" if argv[0].endswith("048") else "046"
    parser = argparse.ArgumentParser(prog="m2m-adapters " + argv[0])
    if argv[0] in {"verify-python046", "verify-python048"}:
        parser.add_argument("--context", type=Path, required=True)
        parser.add_argument("--run-root", type=Path, required=True)
        parser.add_argument(
            "--supplemental-evidence", type=Path, help="explicit JSON references: selector, mapping, historical_runtime"
        )
        parser.add_argument("--supplemental-output", type=Path, help="fresh external supplemental record")
        args = parser.parse_args(argv[1:])
        if args.supplemental_evidence or args.supplemental_output:
            check(version == "046", "historical supplemental route is only for explicit 046 verification")
            check(args.supplemental_evidence and args.supplemental_output, "both supplemental arguments are required")
            from .raw import read_json
            from .supplemental import SupplementalSession

            refs = read_json(args.supplemental_evidence)
            session = SupplementalSession(args.context, **refs)
            result = session.verify(args.run_root, args.supplemental_output)
            session.finish()
            print(json.dumps({"status": result["status"], "record": str(args.supplemental_output)}))
            return 0
        raw = open_context(args.context)
        check(raw.version == version, "explicit verification version mismatch")
        result = verify_package(args.run_root, raw)
        print(json.dumps(result))
        return 0
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--reader-python", type=Path, required=True)
    parser.add_argument("--context-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument(
        "--subjects", nargs="+", choices=SUBJECTS, default=["lms", "llemr", "ralph", "bytedeck", "inventree"]
    )
    parser.add_argument("--methods", nargs="+", choices=METHODS, default=list(METHODS))
    parser.add_argument("--dcp-bindings", type=Path)
    parser.add_argument("--predecessor-selection", type=Path)
    parser.add_argument("--comparison-root", type=Path)
    args = parser.parse_args(argv[1:])
    check(bool(args.predecessor_selection) == bool(args.comparison_root), "both successor dependency arguments required")
    check(not args.comparison_root or version == "048", "successor reuse requires explicit 048 dispatch")
    args.evidence_root.mkdir(parents=True, exist_ok=True)
    check(
        len(args.subjects) == len(set(args.subjects)) and len(args.methods) == len(set(args.methods)),
        "duplicate selection",
    )
    results = []
    run_start = time.perf_counter()
    for subject in args.subjects:
        start = time.perf_counter()
        context = args.context_root / subject
        if not context.exists():
            worker = Path(__file__).with_name("reader_worker.py")
            proc = subprocess.run(
                [str(args.reader_python), "-B", str(worker), str(args.release), subject, str(context), version],
                capture_output=True,
                text=True,
            )
            write_json(
                args.evidence_root / (subject + "-reader-command.json"),
                {
                    "argv": [str(args.reader_python), "-B", str(worker), str(args.release), subject, str(context), version],
                    "exit_code": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                },
            )
            check(proc.returncode == 0, "reader worker failed: " + proc.stderr)
        raw = open_context(context)
        check(raw.version == version, "explicit production version mismatch")
        reuse = None
        if args.comparison_root:
            from .successor import Reuse
            reuse = Reuse(raw, args.comparison_root / (subject + ".json"), args.predecessor_selection)
        projection = Projection(raw, reuse.lexical() if reuse else None)
        expected = Expected(raw)
        check(projection.observations() == expected.observations(), "independent prepublication census mismatch")
        write_json(args.evidence_root / (subject + "-observations.json"), projection.observations())
        for method in args.methods:
            mt = time.perf_counter()
            destination = args.output_root / method / subject / args.run_id
            if destination.exists():
                receipt = verify_package(destination, raw, expected)
                row = {
                    "method": method,
                    "subject": subject,
                    "actual_emitted_input": True,
                    "status": "REUSED_INDEPENDENTLY_VERIFIED_ADAPTED_INPUT",
                    "path": str(destination.resolve()),
                    "manifest": identity(destination / "manifest.json"),
                    "receipt": identity(destination / "receipt.json"),
                    "implementation_digest": receipt["implementation_digest"],
                    "observations": projection.observations(),
                }
            else:
                try:
                    row = publish(args.output_root, args.run_id, projection, expected, method, args.dcp_bindings, reuse)
                except Exception as error:
                    from .dcp import EvidenceBarrier

                    if not isinstance(error, EvidenceBarrier):
                        raise
                    row = {
                        "method": method,
                        "subject": subject,
                        "actual_emitted_input": False,
                        "status": "MANDATORY_DCP_EVIDENCE_INCOMPLETE",
                        "barriers": error.details,
                        "path": None,
                    }
            row["seconds"] = time.perf_counter() - mt
            if reuse:
                row["dependency_directed_reuse"] = reuse.record(method)
            results.append(row)
            write_json(args.evidence_root / (method + "-" + subject + "-checkpoint.json"), row)
            print(
                json.dumps({k: row[k] for k in ("method", "subject", "status", "actual_emitted_input", "seconds")}),
                flush=True,
            )
        write_json(
            args.evidence_root / (subject + "-completed.json"),
            {
                "subject": subject,
                "seconds": time.perf_counter() - start,
                "context": str(context),
                "cells": [r for r in results if r["subject"] == subject],
            },
        )
        del projection, expected, raw
        gc.collect()
    write_json(
        args.evidence_root / "last-invocation.json",
        {"results": results, "seconds": time.perf_counter() - run_start, "method_execution": False},
    )
    return 0 if all(r["actual_emitted_input"] for r in results) else 2
