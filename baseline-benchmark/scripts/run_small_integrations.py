"""Run five requests on a selected normalized project."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--projects', nargs='+', required=True, metavar='LANGUAGE/PROJECT')
    parser.add_argument('--input-root', type=Path, default=ROOT/'inputs')
    parser.add_argument('--output-root', type=Path, required=True)
    parser.add_argument('--record', type=Path, required=True)
    args = parser.parse_args()
    for project in args.projects:
        parts = project.split('/')
        if (len(parts) != 2 or parts[0] not in ('python', 'java', 'go', 'javascript')
                or not parts[1] or parts[1] in ('.', '..') or Path(parts[1]).name != parts[1]
                or ':' in parts[1] or '\\' in parts[1]):
            parser.error('Expected language/project with one project directory name')
    args.input_root = args.input_root.resolve()
    if args.output_root:
        args.output_root = args.output_root.resolve()
    records = json.loads(args.record.read_text()) if args.record.exists() else []
    start = len(records)
    def execute(command):
        started = time.perf_counter()
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        rows = []
        for line in result.stdout.splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        records.append({'command': command, 'cwd': str(ROOT), 'exit_code': result.returncode, 'elapsed_seconds': time.perf_counter()-started, 'results': rows, 'stderr_tail': result.stderr[-4000:]})
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(records, indent=2)+'\n', encoding='utf-8')
        print(json.dumps(records[-1]), flush=True)
        return rows
    for project in args.projects:
        command = [sys.executable, '-E', '-s', '-B', str(ROOT/'run.py'), 'run', '--input', str(args.input_root/project/'input.json')]
        if args.output_root:
            command += ['--output', str(args.output_root/project)]
        first = execute(command + ['--treatments','ORG-PARENT','LEIDEN-CALL','TFIDF-KM-ID','RAND-BAL-K','--k','2','--seeds','0'])
        org = next((r for r in first if r.get('treatment')=='ORG-PARENT' and r.get('status') in ('success','valid_degenerate')), None)
        # If ORG fails, still request RAND-SIZE so its missing conditioning is recorded.
        last = command + ['--treatments','RAND-SIZE','--seeds','0']
        if org:
            last += ['--conditioning', str(Path(org['path'])/'partition.json')]
        execute(last)
    return 0 if all(r['exit_code']==0 for r in records[start:]) else 1


if __name__ == '__main__':
    raise SystemExit(main())
