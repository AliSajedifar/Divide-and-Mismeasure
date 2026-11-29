"""Verify saved native runs and authenticated seven-metric records, then write a single-run CSV."""
import argparse
import csv
import os
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common.contracts import validate_input
from common.io import digest
from common.partition import conditioning
from evaluation.contracts import saved_partition, require
from evaluation.f03_cache import load_score
from evaluation.final_contract import KEYS
from evaluation.final_io import Bindings, code_binding, read
from evaluation.final_vendor.contracts import stable


def native_partition(data, entry, bindings=None):
    b = bindings if bindings is not None else Bindings()
    run = read(b.verify(entry['run']))
    part = read(b.verify(entry['partition']))
    owner, support, status, reason = saved_partition(part, data, run, entry)
    require(status is None, 'UNSUPPORTED_NATIVE_PARTITION:' + str(reason))
    return part, owner, support


def check_evidence(data, evidence):
    validate_input(data)
    require(evidence['evidence_id'] == stable({k:v for k,v in evidence.items() if k != 'evidence_id'}),
            'EVIDENCE_ID_MISMATCH')
    require(all(data[k] == evidence[k] for k in ('input_id','artifact_set_id','population_id'))
            and [e['id'] for e in data['entities']] == evidence['population_ids'], 'EVIDENCE_AXIS_MISMATCH')


def report(index_path, output, relocations=()):
    index = read(index_path)
    b = Bindings(relocations)
    producer = index['evaluator']
    current = code_binding()
    # Preserve the recorded path strings in the producer digest. Compare the
    # full ordered manifest against the actual reader installation separately.
    require(producer['evaluator_id'] == stable(producer['files']), 'EVALUATOR_ID_MISMATCH')
    resolved = [dict(ref, path=str(b.local_path(ref['path']))) for ref in producer['files']]
    require(dict(producer, files=resolved, evaluator_id=current['evaluator_id']) == current,
            'EVALUATOR_SOURCE_BINDING')
    data = read(b.verify(index['input']))
    evidence = read(b.verify(index['evidence']))
    check_evidence(data, evidence)
    families = ['ORG-PARENT', 'LEIDEN-CALL', 'TFIDF-KM-ID', 'RAND-BAL-K', 'RAND-SIZE']
    require([c['treatment'] for c in index['candidates']] == families, 'INCOMPLETE_EXAMPLE_RESULTS')
    donor = read(b.verify(index['conditioning']['donor']))
    require(donor == index['candidates'][0], 'ORG_DONOR_RECEIPT_MISMATCH')
    org, _, _ = native_partition(data, donor, b)
    sizes = conditioning(data, org)
    require(index['conditioning']['sizes'] == sizes and index['conditioning']['candidate_id'] == org['candidate_id'],
            'ORG_DONOR_BINDING')
    rows = []
    for entry in index['candidates']:
        part, owner, support = native_partition(data, entry, b)
        params = entry['run_record']['parameters']
        expected_seed = None if part['treatment'] == 'ORG-PARENT' else 0
        require(params['seed'] == expected_seed, 'EXAMPLE_SEED_MISMATCH')
        if part['treatment'] in ('TFIDF-KM-ID', 'RAND-BAL-K'):
            require(params['K'] == len(sizes), 'ORG_K_BINDING')
        if part['treatment'] == 'RAND-SIZE':
            require(params['conditioning_candidate_id'] == org['candidate_id'] and
                    params['conditioning_digest'] == digest(org) and params['capacities'] == sizes
                    and conditioning(data, part) == sizes,
                    'ORG_SIZE_BINDING')
        identity = dict(candidate_id=part['candidate_id'], evidence_id=evidence['evidence_id'],
                        evaluator_id=index['evaluator']['evaluator_id'])
        path = b.verify(entry['detail'])
        require(path.name == digest(identity) + '.json', 'METRIC_DETAIL_IDENTITY_PATH')
        measured, proof = load_score(path, identity, owner, None)
        require(all(proof[k] == entry['detail'][k] for k in ('bytes', 'sha256')), 'METRIC_DETAIL_BINDING_MISMATCH')
        for metric in KEYS:
            row = measured[metric]
            rows.append(dict(project=data['project'], treatment=part['treatment'], request_id=part['request_id'],
                             candidate_id=part['candidate_id'], coverage=support['assignment_coverage'],
                             metric=metric, value=row['value'], status=row['status'], reason=row['reason_code']))
    # Publish the finished CSV once, preserving an occupied destination even
    # when two readers finish together.
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=output.parent, suffix='.tmp',
                                         encoding='utf-8', newline='', delete=False) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        if os.name == 'nt':
            os.rename(temporary, output)
        else:
            os.link(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f'{len(rows)} verified metric rows in {output}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True, help='Completed local results.json')
    parser.add_argument('--output', type=Path, required=True, help='New CSV path in an existing directory')
    parser.add_argument('--relocate', nargs=2, metavar=('OLD_ROOT', 'NEW_ROOT'), action='append',
                        default=[], help='Map an absolute producer directory to its local copy. Repeat for separate roots.')
    args = parser.parse_args()
    report(args.results, args.output, args.relocate)


if __name__ == '__main__':
    main()
