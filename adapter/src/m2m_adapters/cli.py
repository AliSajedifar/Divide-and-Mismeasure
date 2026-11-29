from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .core.profile import ACTIVE_METHOD_ORDER


def _configuration(value: str | None) -> dict[str, Any]:
    if value is None:
        return {}
    candidate = Path(value)
    raw = candidate.read_text(encoding="utf-8") if candidate.is_file() else value
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Adapter configuration must be a JSON object")
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="m2m-adapters", description="Seven-method loss-aware Parser input adapters")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("verify-go", help="supplemental verification of selected native, XORM or endpoint-V2 Go inputs")
    inspect_go = subparsers.add_parser("inspect-go", help="reopen a current Go package against its bound native input")
    inspect_go.add_argument("--run-root", required=True, type=Path)
    inspect_go.add_argument("--input-root", required=True, type=Path)
    inspect_go.add_argument("--config-json", required=True, help="same validator configuration as adapt")
    inspect_go.add_argument("--source-path", help="preview an exact repository-relative MonoEmbed document")

    validate = subparsers.add_parser("validate-export", help="validate the exact declared Parser export contract")
    validate.add_argument("--input-root", required=True, type=Path)

    common = subparsers.add_parser("inspect-common", help="validate and inspect a common package without a method")
    common.add_argument("--input-root", required=True, type=Path)

    adapt = subparsers.add_parser("adapt", help="run one method/subject Adapter")
    adapt.add_argument("--method", required=True, choices=list(ACTIVE_METHOD_ORDER))
    adapt.add_argument("--subject", required=True)
    adapt.add_argument("--input-root", required=True, type=Path)
    adapt.add_argument("--input-mode", choices=["export-v1", "r10-selected-packages-v1", "go-native-v1"], default="export-v1")
    adapt.add_argument("--output-root", required=True, type=Path)
    adapt.add_argument("--config-json", help="inline JSON object or path to a JSON file")

    all_parser = subparsers.add_parser("adapt-all", help="run all seven methods over all five monoliths")
    all_parser.add_argument("--subjects", choices=["monoliths"], default="monoliths")
    all_parser.add_argument("--methods", choices=["all"], default="all")
    all_parser.add_argument("--input-root", required=True, type=Path)
    all_parser.add_argument("--output-root", required=True, type=Path)
    all_parser.add_argument(
        "--historical-root",
        required=True,
        type=Path,
        help="read-only root containing the immutable v1.0.2 and failed-v1.1 campaigns",
    )
    all_parser.add_argument(
        "--require-fresh",
        action="store_true",
        help="reject reuse of an already-published current campaign",
    )
    all_parser.add_argument("--config-json", help="inline JSON object or path to a JSON file")

    verify = subparsers.add_parser(
        "verify-run", help="verify an archived run or reconstruct current scientific semantics"
    )
    verify.add_argument("--run-root", required=True, type=Path)
    verify.add_argument("--input-mode", choices=["export-v1", "r10-selected-packages-v1"], default="export-v1")
    verify.add_argument(
        "--input-root",
        type=Path,
        help="required for full semantic verification of current v3; omission verifies only its envelope",
    )
    verify_campaign = subparsers.add_parser(
        "verify-campaign", help="verify every bound run and reconcile the complete campaign package"
    )
    verify_campaign.add_argument("--campaign-root", required=True, type=Path)
    verify_campaign.add_argument("--input-root", type=Path, help="exact Parser root; required for current v3")
    verify_campaign.add_argument(
        "--historical-root", type=Path, help="immutable ancestor/parent store; required for current v3"
    )
    verify_campaign.add_argument("--verification-mode", choices=["archival", "current"])
    return parser


def _validate_export(input_root: Path) -> dict[str, Any]:
    from .core.custody import ExportContext

    context = ExportContext.open(input_root)
    subjects = list(context.subject_ids(monolith_only=True))
    for subject_id in subjects:
        context.load_subject(subject_id)
    return {
        "export_gate": "JAVA_TEN_SUBJECT_ADAPTER_INPUT_EXPORT_COMPLETE",
        "monolith_count": len(subjects),
        "monolith_subjects": subjects,
        "parser_gate": "JAVA_TEN_SUBJECT_VALIDATED_PARSER_COMPLETE",
        "profile_id": "JAVA_TEN_SUBJECT_VALIDATED_PROFILE_V1",
        "status": "VALID",
    }


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    if arguments and arguments[0] == "repair-petclinic-c0":
        from .petclinic_c0.repair import main as c0_repair_main

        return c0_repair_main(arguments[1:])
    if arguments and arguments[0] == "prepare-petclinic-c0":
        from .petclinic_c0.cli import main as c0_main

        return c0_main(arguments[1:])
    if arguments and arguments[0] == "adopt-go-successor":
        from .go_adapter.successor import main as successor_main

        return successor_main(arguments[1:])
    if arguments and arguments[0] == "verify-go":
        from .go_adapter.reverify import main as go_verify_main

        return go_verify_main(arguments[1:])
    if arguments and arguments[0] in ("adapt-python046", "verify-python046", "adapt-python048", "verify-python048"):
        from .python_adapter.cli import main as python_main

        return python_main(arguments)
    parser = _parser()
    args = parser.parse_args(arguments)
    try:
        if args.command == "inspect-go":
            from .go_adapter.inspect import inspect_package

            result = inspect_package(args.run_root, args.input_root, _configuration(args.config_json), args.source_path)
            print(json.dumps(result, indent=2))
            return 0
        if args.command == "inspect-common":
            from .core.selected import open_input_context

            context = open_input_context(args.input_root, "common-bundle-v1")
            print(json.dumps(context.inspection(), ensure_ascii=False, sort_keys=True))
            return 0
        if args.command == "validate-export":
            print(json.dumps(_validate_export(args.input_root), ensure_ascii=False, sort_keys=True))
            return 0
        if args.command == "adapt":
            from .run import run_adapter

            outcome = run_adapter(
                input_root=args.input_root,
                input_mode=args.input_mode,
                output_root=args.output_root,
                method=args.method,
                subject_id=args.subject,
                configuration=_configuration(args.config_json),
                command=[sys.executable, "-m", "m2m_adapters", *arguments],
            )
            print(
                json.dumps(
                    {**outcome.as_record(), "run_root": str(outcome.run_root)}, ensure_ascii=False, sort_keys=True
                )
            )
            return 0 if outcome.process_success else 2
        if args.command == "adapt-all":
            from .campaign import run_campaign

            summary = run_campaign(
                input_root=args.input_root,
                output_root=args.output_root,
                historical_root=args.historical_root,
                configuration=_configuration(args.config_json),
                command=[sys.executable, "-m", "m2m_adapters", *arguments],
                require_fresh=args.require_fresh,
            )
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
            return 0 if summary["observed_cell_count"] == 35 and summary["unaccounted_count"] == 0 else 2
        if args.command == "verify-campaign":
            from .campaign import verify_campaign_directory

            summary = verify_campaign_directory(
                args.campaign_root,
                input_root=args.input_root,
                historical_root=args.historical_root,
                verification_mode=args.verification_mode,
            )
            level = (
                "FULL_SEMANTIC_VERIFICATION_PASSED"
                if summary["schema_version"] == "m2m-adapter-campaign-v3"
                else "ARCHIVE_SELF_CONSISTENCY_VERIFIED"
            )
            print(json.dumps({"verification_level": level, "campaign": summary}, ensure_ascii=False, sort_keys=True))
            return 0
        if args.command == "verify-run":
            from .core.publication import verify_run_directory

            result = verify_run_directory(args.run_root, input_root=args.input_root, input_mode=args.input_mode)
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0
    except Exception as error:
        print(f"m2m-adapters: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    parser.error(f"unhandled command: {args.command}")


__all__ = ["main"]
