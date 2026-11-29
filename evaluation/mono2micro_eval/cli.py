"""Command line entry point; ordinary scoring never runs tests."""
import argparse
import sys
from .contracts import PreflightError
from .engine import evaluate
from .reporting import report_only

def main(argv=None):
    parser=argparse.ArgumentParser(description='Evaluate saved Mono2Micro outputs under the selected manifest profile.')
    sub=parser.add_subparsers(dest='command',required=True)
    ev=sub.add_parser('evaluate');ev.add_argument('--manifest',required=True);ev.add_argument('--out',required=True);ev.add_argument('--candidate-scope',choices=['representative','all-exported']);ev.add_argument('--run');ev.add_argument('--replay')
    rep=sub.add_parser('report');rep.add_argument('--results',required=True);rep.add_argument('--out',required=True)
    wide=sub.add_parser('report-wide', help='Export packet-only descriptive matrices and HTML');wide.add_argument('--results',required=True);wide.add_argument('--out',required=True);wide.add_argument('--supplementary')
    sizes=sub.add_parser('supplementary-size', help='Compute separate saved-cover size diagnostics');sizes.add_argument('--manifest',required=True);sizes.add_argument('--out',required=True);sizes.add_argument('--candidate-scope',choices=['representative','all-exported'])
    args=parser.parse_args(argv)
    try:
        if args.command=='report-wide':
            from .wide import export_wide
            export_wide(args.results,args.out,args.supplementary);return 0
        if args.command=='supplementary-size':
            from .supplementary import compute_sizes
            compute_sizes(args.manifest,args.out,args.candidate_scope);return 0
        if args.command=='report': report_only(args.results,args.out);return 0
        return evaluate(args.manifest,args.out,args.candidate_scope,args.run,args.replay)
    except PreflightError as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except (Exception,KeyboardInterrupt) as exc:
        print(f'Internal/interrupted execution: {type(exc).__name__}: {exc}',file=sys.stderr)
        return 1
