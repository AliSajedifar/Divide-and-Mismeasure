"""Execute five seed-0 Baselines using a fresh ORG donor and score their native partitions."""
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.io import digest, new_directory, write_json
from common.partition import conditioning
from evaluation.final_contract import dispatch
from evaluation.final_io import Bindings, code_binding, read
from evaluation.f03_cache import save_score
from run import run_requests
from scripts.report_example import check_evidence, native_partition


def run(prepared, output):
    root = new_directory(output)
    bindings = Bindings()
    data_path = prepared / 'input.json'
    evidence_path = prepared / 'evidence.json'
    index = dict(input=bindings.ref(data_path), evidence=bindings.ref(evidence_path),
                 evaluator=code_binding(), candidates=[])
    data = read(bindings.verify(index['input']))
    evidence = read(bindings.verify(index['evidence']))
    check_evidence(data, evidence)
    output_root = root / 'native'

    def execute(family, ks=None, seeds=None, donor=None):
        result, = run_requests(data, [family], ks, seeds, condition=donor, output=output_root)
        directory = Path(result['path'])
        if result['status'] not in ('success', 'valid_degenerate'):
            raise ValueError(f"{family}: {result['status']} ({result['reason']}); see {directory / 'run.json'}")
        run_path = directory / 'run.json'
        entry = dict(treatment=family, run=bindings.ref(run_path), partition=bindings.ref(directory / 'partition.json'),
                     run_record=read(run_path))
        part, owner, _ = native_partition(data, entry)
        identity = dict(candidate_id=part['candidate_id'], evidence_id=evidence['evidence_id'],
                        evaluator_id=index['evaluator']['evaluator_id'])
        path = root / 'metrics' / (digest(identity) + '.json')
        entry['detail'] = save_score(path, identity, owner, dispatch(owner, evidence))
        write_json(directory / 'completed.json', entry)
        index['candidates'].append(entry)
        print(f"{family} {result['status']} {part['candidate_id']} {directory}", flush=True)
        return directory / 'completed.json'

    receipt = execute('ORG-PARENT')
    org, _, _ = native_partition(data, read(receipt))
    sizes = conditioning(data, org)
    index['conditioning'] = dict(donor=bindings.ref(receipt), candidate_id=org['candidate_id'], sizes=sizes)
    execute('LEIDEN-CALL', seeds=[0])
    for family in ('TFIDF-KM-ID', 'RAND-BAL-K'):
        execute(family, ks=[len(sizes)], seeds=[0])
    execute('RAND-SIZE', seeds=[0], donor=org)
    write_json(root / 'results.json', index)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepared', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    names = ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','VECLIB_MAXIMUM_THREADS','NUMEXPR_NUM_THREADS')
    previous = {key:os.environ.get(key) for key in names}
    try:
        os.environ.update(dict.fromkeys(names, '1'))
        run(args.prepared.resolve(), args.output.resolve())
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
