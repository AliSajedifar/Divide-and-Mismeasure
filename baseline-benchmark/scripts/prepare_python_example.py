"""Prepare a completed PythonParser 0.4.10 captured-file package for local Baselines."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapter import python
from adapter.stream import Store, ingest
from common.contracts import validate_input
from common.io import code_identity, digest, new_directory, write_json
from evaluation import contracts
from evaluation.final_io import Bindings
from evaluation.readers import python_operations
from evaluation.readers.support import Cache, sha256
from evaluation.final_vendor.contracts import stable

CONTRACT = 'm2m-common-semantic-1.1'
PRODUCER = 'm2m-python-parser-0.4.10-bounded-call-provenance'


def reject_constant(token):
    raise ValueError('NONSTANDARD_JSON_CONSTANT: ' + token)


def read(path):
    return json.loads(path.read_bytes(), parse_constant=reject_constant)


def prepare(package, project, helper, output):
    require = contracts.require
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', project), 'Expected a simple project name')
    require(helper.is_file(), 'Missing CPython 3.14.2 lexical interpreter: ' + str(helper))
    out = new_directory(output)
    manifest = read(package / 'manifest.json')
    require(manifest['contract'] == CONTRACT, 'UNSUPPORTED_PYTHON_PACKAGE_CONTRACT')
    bundle = package / 'semantic-bundle.json'
    report = package / 'validation-report.json'
    expected = {bundle.name, report.name}
    require(len(manifest['artifacts']) == 2 and {s['name'] for s in manifest['artifacts']} == expected,
            'PYTHON_PACKAGE_MEMBERS')
    bindings = Bindings()
    for spec in manifest['artifacts']:
        bindings.verify(dict(path=str(package / spec['name']), sha256=spec['sha256'], bytes=spec['byte_length']))
    validation = read(report)
    native_hash = bindings.ref(bundle)['sha256']
    require(validation['bundle_sha256'] == native_hash and validation['contract'] == CONTRACT,
            'PYTHON_VALIDATION_BINDING')
    require(validation['status'] == 'VALID' and validation['scope'] == 'COMPLETE_WITHIN_WP3_SCOPE'
            and all(validation[k] == 'PASS' for k in ('schema', 'identity_reference_source_request_joins',
                                                      'independent_input_inventory', 'independent_source_census')),
            'REQUIRED_NATIVE_VALIDATION_INCOMPLETE')
    # Small packages only. Distinguish explicit empty arrays from missing channels
    # before the streaming adapter selects records and drops unused fields.
    native = read(bundle)
    analysis = native['analysis']
    require(analysis['contract'] == CONTRACT and analysis['implementation'] == PRODUCER
            and validation['validator']['implementation'] == PRODUCER and analysis['source_mode'] == 'CAPTURED_FILE',
            'UNSUPPORTED_PYTHON_PRODUCER_OR_CAPTURE_MODE')
    families = ('source_files', 'entities', 'relations', 'executables')
    require(all(isinstance(native.get(k), list) for k in families), 'MISSING_REQUIRED_NATIVE_ARRAY')
    require(native['coverage'] == [validation['counts']], 'NATIVE_COVERAGE_BINDING')
    store = Store(out / 'spool')
    receipt = ingest(bundle, store, 'python')
    require(receipt['sha256'] == native_hash, 'NATIVE_CHANGED_DURING_INTAKE')
    for name in families:
        require(store.counts[name] == len(native[name]), 'INCOMPLETE_NATIVE_FAMILY:' + name)
        if not native[name]:
            (store.root / (name + '.jsonl')).touch(exist_ok=False)
            receipt['selected_record_counts'][name] = 0
    del native
    write_json(store.root / 'intake_receipt.json', receipt)
    entities, calls, traces, details = python.read(store, {'python_lexical': str(helper)}, {})
    if details['lexical_helper'].get('state') != 'ready':
        raise ValueError('Python lexical helper failed: ' + str(details['lexical_helper']))
    entities.sort(key=lambda e: e['id'])
    ids = [e['id'] for e in entities]
    policy = 'native-selected-population-v1'
    artifact = dict(project=project, repository=analysis['repository'], native_sha256=native_hash, producer=PRODUCER)
    data = dict(schema_version='mono2micro-baseline-input-v1', language='python', project=project,
                repository=analysis['repository'], artifact_set_id=digest(artifact), population_policy=policy,
                entity_unit=details['entity_unit'], native_analysis=analysis, token_policy='identifier-occurrences-v1',
                population_id=digest(dict(policy=policy, entity_unit=details['entity_unit'], entity_ids=ids)),
                entities=entities, calls=calls)
    data['input_id'] = digest(data)
    validate_input(data)
    write_json(out / 'input.json', data)
    write_json(out / 'adapter_report.json', dict(artifact=artifact, details=details, traces=traces,
               adapter_code_digest=code_identity(), preparation_sha256=sha256(__file__),
               native_files=list(bindings.files.values())))
    cache = Cache(dict(scratch_path=store.root, manifest_record=dict(native_sha256=native_hash,
                                                                     native_bytes=receipt['read_bytes'])))
    ops, inventories, _, _ = python_operations.read(cache, {e['id']: e for e in entities}, out)
    # The selected Python operation reader exports names and owners, without signature atoms.
    facts = {o['operation_id']: dict(id=o['operation_id'], owner_id=o['owner_entity_id'], name=o['simple_name'],
                                     inventory_known=True, signature_known=False,
                                     signature_evidence=dict(parameters=None, returns=None)) for o in ops}
    for op in ops:
        inventories[op['owner_entity_id']]['eligible_operation_count'] += 1
    state = calls['state']
    evidence = dict(input_id=data['input_id'], artifact_set_id=data['artifact_set_id'], population_id=data['population_id'],
                    population_ids=ids, inventories=inventories, operations=facts,
                    native_sha256=native_hash, preparation_sha256=sha256(__file__),
                    operation_reader_sha256=sha256(python_operations.__file__),
                    reader_support_sha256=sha256(sys.modules[Cache.__module__].__file__),
                    graph=dict(available=state != 'unavailable', valid=state != 'invalid',
                               complete=calls['scan_complete'] and state != 'partial', count_mode='CALLSITE_TARGET_ENTITY',
                               positive_pairs=[list(edge) for edge in contracts.graph(data)]))
    evidence['evidence_id'] = stable(evidence)
    write_json(out / 'evidence.json', evidence)
    print(json.dumps(dict(project=project, entities=len(entities), calls=state, operations=len(ops),
                          helper=details['lexical_helper'], input_id=data['input_id'], evidence_id=evidence['evidence_id'])))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--python-lexical', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    prepare(args.package.resolve(), args.project, args.python_lexical.resolve(), args.output.resolve())
