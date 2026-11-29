"""Bounded C0 command; source-launcher entry only, no Core replay."""
from __future__ import annotations

import argparse
import datetime
import json
import platform
import sys
import traceback
from pathlib import Path

from ..core.stopwords import stopword_identity
from ..resources import PACKAGE, logical_name
from . import consumers, dcp, expected, intake, package, policy, projection
from .common import COMMIT, DISTRIBUTION, METHODS, binding, canonical, read, require, sha, write


def implementation():
    paths = list(Path(__file__).parent.glob('*.py'))
    for name in ['core/text.py', 'core/stopwords.py', 'core/serialization.py', 'core/relations.py', 'javascript_adapter/expected_boundaries.py', 'javascript_adapter/policy.py', 'python_adapter/bindings.py', 'go_adapter/intake.py', 'go_adapter/dcp_interpret.py', 'go_adapter/dcp_sqlcheck.py']:
        paths.append(PACKAGE / name)
    bound = {logical_name(p): binding(p) for p in sorted(paths)}
    corpus = stopword_identity()
    return {'identity': sha(canonical([bound, corpus])), 'english_stopwords': corpus, 'files': bound, 'python': sys.version, 'executable': sys.executable,
            'source': str(Path(__file__).resolve()), 'platform': platform.platform()}


def run(work, go_root, reader_python, methods_root):
    work = work.resolve()
    inputs = work / 'Inputs'
    require(not (inputs / 'PETCLINIC_C0_INPUT_INDEX.json').exists(), 'C0 selection already written; do not overwrite a prior revision')
    exposure = policy.contract()
    impl = implementation()
    # This is the first feature-related write. Its identity is bound to every receipt.
    write(work / 'EXPOSURE_TRANSFORM_MATRIX.json', exposure)
    print('Exposure/transform matrix written before any feature', flush=True)
    write(work / 'implementation.json', impl)
    intake.stage(work, inputs, go_root)
    print('Four exact Parser copies staged and read back', flush=True)
    slots = []
    receipts = {}
    for lang in ('java', 'js', 'python', 'go'):
        print('Receiving '+lang, flush=True)
        root = inputs / lang / 'parser/petclinic-c0'
        native_binding = {'parser_root': root.relative_to(inputs).as_posix(),
                          'members': {p.relative_to(root).as_posix(): binding(p) for p in sorted(root.rglob('*')) if p.is_file()},
                          'native_subject_id': package.SUBJECTS[lang], 'cohort': DISTRIBUTION, 'source_revision': COMMIT}
        try:
            c = intake.context(lang, inputs, work, reader_python)
        except Exception as error:
            write(work / 'checks' / (lang+'-intake-failure.json'), {'error': repr(error), 'traceback': traceback.format_exc()})
            for method in METHODS:
                slots.append(status(inputs, lang, method, 'BLOCKED_NATIVE_INTAKE', [str(error)], native_binding))
            print(lang+' intake failure: '+str(error)[:250], flush=True)
            continue
        # Begin each real DCP evidence route before its six other methods.
        try:
            schema = dcp.inspect(c, work)
            print(lang+' DCP: '+schema['status'], flush=True)
        except Exception as error:
            schema = {'status': 'BLOCKED_SOURCE_SCHEMA_CHECK', 'feature_ready': False, 'required': [repr(error)], 'owner': 'Adapter bounded source-schema owner', 'traceback': traceback.format_exc()}
            write(work / 'checks' / (lang+'-dcp.json'), schema)
            print(lang+' DCP check: '+str(error)[:180], flush=True)
        try:
            p = projection.project(c)
            e = expected.reconstruct(c)
            # Expected projection cannot read any writer output.
            require([u['id'] for u in p['units']] == e['axis'], 'independent initial population')
            write(work / 'checks' / (lang+'-population.json'), p['observation'])
            write(work / 'checks' / (lang+'-native-map.json'), p['mapping'])
        except Exception as error:
            write(work / 'checks' / (lang+'-projection-failure.json'), {'error': repr(error), 'traceback': traceback.format_exc()})
            for method in METHODS:
                slots.append(status(inputs, lang, method, 'BLOCKED_INPUT_PROJECTION', [str(error)], native_binding))
            print(lang+' projection failure: '+str(error)[:250], flush=True)
            continue
        for method in METHODS:
            missing = []
            if method == 'mo2om' and lang == 'java':
                missing = ['METHOD_PRODUCER_CHANGE_REQUIRED: current mo2om_worker.main Java branch still uses simple-name keys and method-spelling target reassignment. Integrate stable canonical identities, complete kinds and exact source rows without silently changing graph semantics. The v18 bounded extractor evidence is retained; no Java native extractor was rerun.']
            if method == 'data-centric' and not schema.get('feature_ready'):
                missing = schema['required']
            if missing:
                slots.append(status(inputs, lang, method, 'BLOCKED_MANDATORY_CONSUMER_OR_SCHEMA', missing, native_binding,
                                    details={'evidence': '_evidence/petclinic-c0/checks/'+lang+'-dcp.json' if method == 'data-centric' else 'PETCLINIC_C0_HANDOFF_EN.md', 'owner': schema.get('owner') if method == 'data-centric' else 'Mo2oM input-facing method integration owner'}))
                continue
            out = inputs / lang / method / 'petclinic-c0/package'
            try:
                package.emit(out, method, c, p, schema, exposure, impl, native_binding)
                receipt = package.verify(out, method, c, e, exposure, impl, native_binding)
                load = consumers.check(out, method, lang, e, methods_root, work)
                receipt['input_only_consumer'] = load
                write(out / 'verification-receipt.json', receipt)
                write(work / 'checks' / (lang+'-'+method+'-verification.json'), receipt)
                row = status(inputs, lang, method, 'READY_ADAPTED_INPUT_WITH_LIMITS', [], native_binding,
                             details={'package': out.relative_to(inputs).as_posix(), 'manifest': binding(out / 'manifest.json'),
                                      'verification': binding(out / 'verification-receipt.json'), 'unit_count': receipt['unit_count'],
                                      'shapes': receipt['shapes'], 'consumer_status': 'PASS_INPUT_ONLY',
                                      'documents': read(out / 'input-contract.json')['documents'],
                                      'limits': (['Static adjacency/document ablation only; native learned features/selector not ready'] if method == 'magnet' else []) +
                                                (schema.get('downstream_limits', []) if method == 'data-centric' else [])})
                slots.append(row)
                print(lang+'/'+method+' READY '+str(receipt['unit_count'])+' rows', flush=True)
            except Exception as error:
                failure = {'language': lang, 'method': method, 'error': repr(error), 'traceback': traceback.format_exc()}
                write(work / 'checks' / (lang+'-'+method+'-failure.json'), failure)
                if out.exists():
                    failed = work / 'failed-attempts' / (lang+'-'+method+'-'+datetime.datetime.now(datetime.timezone.utc).strftime('%H%M%S%f'))
                    failed.parent.mkdir(parents=True, exist_ok=True)
                    out.rename(failed)
                    failure['retained_unselected_attempt'] = str(failed)
                slots.append(status(inputs, lang, method, 'BLOCKED_INPUT_CHECK', [str(error)], native_binding, details=failure))
                print(lang+'/'+method+' BLOCKED '+str(error)[:220], flush=True)
        receipts[lang] = {'intake': c.receipt, 'population': p['observation'], 'dcp': schema['status']}
    require(len(slots) == 28 and len({(s['language'], s['method']) for s in slots}) == 28, 'exact 28-slot accounting')
    write(work / 'C0_PREPARED_INDEX.json', {'format': 'PETCLINIC_C0_INPUT_INDEX_V1', 'cohort': 'PETCLINIC_C0_CROSS_LANGUAGE_COMPARISON',
                                         'distribution': DISTRIBUTION, 'source_revision': COMMIT, 'authoritative_for': 'PetClinic C0 only; Core FINAL_INPUT_INDEX.json is unchanged',
                                         'exposure': exposure['condition'], 'slots': slots, 'language_observations': receipts,
                                         'ready': sum(s['state'].startswith('READY') for s in slots), 'expected_slots': 28,
                                         'method_executions': 0, 'parser_reruns': 0, 'comparison': 'NOT_QUALIFIED',
                                         'RLDec': 'PAUSED', 'implementation': impl['identity']})
    print('Prepared '+str(sum(s['state'].startswith('READY') for s in slots))+'/28; index remains unselected until final publication checks', flush=True)
    return 0


def status(inputs, language, method, state, missing, native_binding, details=None):
    row = {'cohort': 'PETCLINIC_C0_CROSS_LANGUAGE_COMPARISON', 'language': language, 'method': method,
           'treatment': 'PETCLINIC_C0_'+method.upper().replace('-', '_')+'_ADAPTED_V1', 'destination_alias': 'petclinic-c0',
           'native_subject_id': package.SUBJECTS[language], 'state': state, 'missing_requirements': missing,
           'parser': native_binding, 'feature_condition': policy.contract()['condition'], 'method_execution': 'NOT_RUN',
           'status_path': language+'/'+method+'/petclinic-c0/INPUT_STATUS.json', **(details or {})}
    write(inputs / row['status_path'], row)
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description='Prepare PetClinic C0 inputs only; no models or Core replays')
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--finalize', action='store_true', help='Repair affected staged slots and independently select immutable outputs')
    parser.add_argument('--go-handoff-root', type=Path, help='Root containing the authenticated Go handoff and ZIP')
    parser.add_argument('--reader-python', required=True, type=Path)
    parser.add_argument('--methods-root', required=True, type=Path, help='Compatible input-only consumer source tree')
    args = parser.parse_args(argv)
    if args.finalize:
        from .finalize import finalize

        return finalize(args.work, args.reader_python.resolve(strict=True), args.methods_root.resolve(strict=True))
    if args.go_handoff_root is None:
        parser.error('preparation requires --go-handoff-root')
    return run(args.work, args.go_handoff_root.resolve(strict=True), args.reader_python.resolve(strict=True), args.methods_root.resolve(strict=True))
