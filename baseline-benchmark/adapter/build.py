"""Selected native package -> normalized input; optional channels fail separately."""
import importlib
import time
from collections import Counter
from pathlib import Path
from adapter.stream import Store, ingest
from common.contracts import validate_input
from common.io import ROOT, code_identity, digest, new_directory, read_json, write_json


def check_metadata(subject):
    root = Path(subject['package_root'])
    language = subject['language']
    if language == 'java':
        package = read_json(root / 'package-manifest.json')
        binding = next(a for a in package['members'] if a['path'] == 'canonical-bundle.json')
        if binding['sha256'] != subject['expected_sha256'] or binding['bytes'] != subject['expected_bytes']:
            raise ValueError('Selected Java package binding changed')
        manifest = read_json(root / 'execution-manifest.json')
        if manifest['executionControls']['subjectCommit'] != subject['revision']:
            raise ValueError('Selected Java revision changed')
    elif language == 'go':
        completion = read_json(root / 'complete.json')
        if completion.get('native_sha256') != subject['expected_sha256']:
            raise ValueError('Selected Go completion binding changed')
        native_input = read_json(root / 'input.json')
        if native_input['repository']['revision'] != subject['revision']:
            raise ValueError('Selected Go revision changed')
        if native_input['extractor'].get('revision') != subject['producer']['revision']:
            raise ValueError('Selected Go producer changed')
    elif language == 'javascript':
        index = read_json(root / 'package-index.json')
        binding = next(a for a in index['artifacts'] if a['role'] == 'CANONICAL_SCIENTIFIC_PAYLOAD')
        if binding['sha256'] != subject['expected_sha256'] or binding['byte_length'] != subject['expected_bytes']:
            raise ValueError('Selected JS index binding changed')
        frozen = read_json(subject['frozen_inventory'])
        if frozen['commit'] != subject['revision']:
            raise ValueError('Selected JS frozen revision changed')
        execution = read_json(root / 'run/execution.json')
        binding_ids = execution['implementation_binding_ids']
        if isinstance(binding_ids, dict):
            binding_ids = list(binding_ids.values())
        if sorted(binding_ids) != sorted(subject['producer']):
            raise ValueError('Selected JS implementation bindings changed')
    elif language == 'python':
        manifest = read_json(root / 'manifest.json')
        bindings = [a for a in manifest['artifacts'] if a['name'] == 'semantic-bundle.json']
        if len(bindings) != 1 or bindings[0]['sha256'] != subject['expected_sha256'] or bindings[0]['byte_length'] != subject['expected_bytes']:
            raise ValueError('Selected Python manifest binding changed')
    return {'expected_revision': subject['revision'], 'expected_sha256': subject['expected_sha256'], 'expected_bytes': subject['expected_bytes']}


def finalize(store, receipt, subject, config, output, started=None):
    started = time.perf_counter() if started is None else started
    if receipt['sha256'] != subject['expected_sha256'] or receipt['read_bytes'] != subject['expected_bytes']:
        raise ValueError('Canonical binding mismatch: selected bytes/digest changed')
    analysis = next(store.rows('analysis'))
    language = subject['language']
    if language == 'python':
        if analysis.get('implementation') != 'm2m-python-parser-0.4.7-efficiency' or analysis.get('contract') != 'm2m-common-semantic-1.1':
            raise ValueError('Wrong Python selected producer/contract')
    elif language == 'java' and analysis.get('schema_version') != '2.1':
        raise ValueError('Wrong Java selected contract')
    elif language == 'javascript' and analysis.get('schema_version') != 'javascript-bundle-0.1.0-rc1':
        raise ValueError('Wrong JavaScript selected contract')
    elif language == 'go':
        header = {k: v for row in store.rows('header') for k, v in row.items()}
        if header.get('contract_version') != 'go-native-v1' or header.get('identity_version') != 'go-id-v1' or analysis.get('assembler_revision') != subject['producer']['assembler_revision']:
            raise ValueError('Wrong retained Go contract/producer')
    snapshots = list(store.rows('repository_snapshots'))
    commits = {r['git']['commit'] for r in snapshots if isinstance(r.get('git'), dict) and r['git'].get('commit')}
    if commits and subject['revision'] not in commits:
        raise ValueError('Canonical repository revision mismatch')
    module = importlib.import_module('adapter.' + language)
    entities, calls, traces, details = module.read(store, config, subject)
    entities.sort(key=lambda e: e['id'])
    artifact = {'language': language, 'project': subject['project'], 'cohort': subject['cohort'], 'revision': subject['revision'], 'canonical_sha256': receipt['sha256'], 'producer': subject['producer']}
    population_policy = 'native-selected-population-v1'
    data = {'schema_version': 'mono2micro-baseline-input-v1', 'project': subject['project'], 'language': language, 'repository': subject['repository'], 'revision': subject['revision'], 'artifact_set_id': digest(artifact), 'population_policy': population_policy, 'entity_unit': details['entity_unit'], 'population_id': digest({'policy': population_policy, 'entity_unit': details['entity_unit'], 'entity_ids': [e['id'] for e in entities]}), 'token_policy': 'identifier-occurrences-v1', 'producer': subject['producer'], 'native_analysis': analysis, 'entities': entities, 'calls': calls}
    data['input_id'] = digest(data)
    validate_input(data)
    receipt = dict(receipt)
    receipt['scratch_bytes'] += details.pop('extra_scratch_bytes', 0)
    report = {'schema_version': 'baseline-adapter-report-v1', 'status': 'success', 'input_id': data['input_id'], 'language': language, 'project': subject['project'], 'n_entities': len(entities), 'lexical_states': dict(Counter(e['lexical']['state'] for e in entities)), 'call_channel': {k: v for k, v in calls.items() if k != 'edges'}, 'intake': receipt, 'details': details, 'scratch_path': str(store.root), 'elapsed_seconds': time.perf_counter() - started}
    report['adapter_code_digest'] = code_identity()
    manifest = {'schema_version': 'baseline-input-manifest-v1', 'input_id': data['input_id'], 'artifact_set_id': data['artifact_set_id'], 'population_id': data['population_id'], 'native_path': subject['native_path'], 'cohort': subject['cohort'], 'revision': subject['revision'], 'native_sha256': receipt['sha256'], 'native_bytes': receipt['read_bytes'], 'selected_binding_verified': True, 'input_sha256': None}
    output = Path(output)
    write_json(output / 'input.json', data)
    import hashlib
    manifest['input_sha256'] = hashlib.sha256((output / 'input.json').read_bytes()).hexdigest()
    write_json(output / 'manifest.json', manifest)
    write_json(output / 'adapter_report.json', report)
    if calls.get('mapping_diagnostics'):
        write_json(output / 'call_mapping_diagnostics.json',dict(input_id=data['input_id'],state=calls['state'],**calls['mapping_diagnostics']))
    with open(output / 'trace_examples.jsonl', 'w', encoding='utf-8', newline='\n') as f:
        import json
        for trace in traces:
            f.write(json.dumps({'language': language, 'project': subject['project'], 'basis': 'real_consumed_native', 'native_path': subject['native_path'], **trace}, ensure_ascii=False) + '\n')
    return report


def adapt(subject, config, output=None):
    output = new_directory(output or ROOT / 'inputs' / subject['language'] / subject['project'])
    started = time.perf_counter()
    store = Store(output / 'spool')
    receipt = None
    try:
        check_metadata(subject)
        receipt = ingest(subject['native_path'], store, subject['language'])
        write_json(store.root / 'intake_receipt.json', receipt)
        return finalize(store, receipt, subject, config, output, started)
    except Exception as exc:
        report = {'schema_version': 'baseline-adapter-report-v1', 'status': 'adapter_failure', 'language': subject['language'], 'project': subject['project'], 'reason': type(exc).__name__ + ': ' + str(exc), 'intake': receipt, 'scratch_path': str(store.root), 'elapsed_seconds': time.perf_counter() - started}
        write_json(output / 'adapter_report.json', report)
        return report
