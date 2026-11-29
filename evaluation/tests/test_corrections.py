"""Reader, evidence and metric failure isolation."""
import copy
import json
from math import log
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mono2micro_eval.artifacts import Artifacts
from mono2micro_eval.contracts import Candidate, InputError, digest
from mono2micro_eval.engine import evaluate, read_request
from mono2micro_eval.evidence import normalize_calls
from mono2micro_eval.mapping import bind
from mono2micro_eval.views import build
from mono2micro_eval.adapters import hierdec, mo2om, rldec, monoembed, magnet, data_centric

ROOT = Path(__file__).resolve().parents[1]

class Store:
    def __init__(self, values): self.values = values
    def read(self, key):
        if key not in self.values: raise InputError('ARTIFACT_NOT_AVAILABLE', str(key), 'UNAVAILABLE')
        return self.values[key]
    json = read

class CorrectionTests(unittest.TestCase):
    def test_s01_boolean_evidence_states_and_dependency_isolation(self):
        states = [('true', True), ('false', False), ('null', None), ('missing', None), ('string', 'false'), ('integer', 1), ('float', 1.0)]
        dependencies = {
            'inventory_known': ({'CHD', 'CHM'}, 'INVALID_OPERATION_INVENTORY_STATE'),
            'signature_known': ({'CHM'}, 'INVALID_SIGNATURE_STATE'),
            'available': ({'SM', 'ICP', 'IFN'}, 'INVALID_GRAPH_AVAILABILITY_STATE'),
        }
        for field, (affected, reason) in dependencies.items():
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp); request = self.arrange(folder)
                original = json.loads((folder/'evidence.json').read_bytes())
                for op in original['operations']:
                    op.update(input_atoms=[], output_atoms=[])
                baseline = None
                for name, value in states:
                    with self.subTest(field=field, state=name):
                        data = copy.deepcopy(original)
                        target = data['graphs']['TYPE'] if field == 'available' else data['operations'][0]
                        if name == 'missing': target.pop(field)
                        else: target[field] = value
                        (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
                        code, packet, rows = self.execute(folder, request, name)
                        malformed = name in ('string', 'integer', 'float')
                        self.assertEqual(code, 3 if malformed else 0)
                        expected = 'VALUE' if name == 'true' else ('INVALID' if malformed else 'UNAVAILABLE')
                        for row in rows:
                            self.assertEqual(row['status'], expected if row['family'] in affected else 'VALUE')
                            if malformed and row['family'] in affected: self.assertEqual(row['reason_code'], reason)
                            if row['family'] == 'CHM' and row['status'] == 'VALUE': self.assertEqual(row['value'], 1)
                        if baseline is None: baseline = {r['family']: r['comparability_key'] for r in rows}
                        elif malformed:
                            for row in rows:
                                if row['family'] in affected: self.assertNotEqual(row['comparability_key'], baseline[row['family']])
                                else: self.assertEqual(row['comparability_key'], baseline[row['family']])
                if field == 'available':
                    data['unit_policies'] = {}  # General non-Java executable panel remains independent.
                    data['graphs']['EXECUTABLE'] = {'available': True, 'count_mode': 'BINARY_ENTITY_PAIR', 'positive_pairs': [['op:a', 'op:b', 1]]}
                    (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
                    request['metrics'] = ['SM', 'ICP', 'IFN', 'CHD', 'CHM']
                    candidate = Candidate('executable', [(f'op:{n}', 'a' if n in 'ab' else 'b', None) for n in 'abcd'], 'EXECUTABLE')
                    with patch('mono2micro_eval.engine.adapters.read', return_value=[candidate]):
                        code, _, rows = self.execute(folder, request, 'independent-unit')
                    self.assertEqual(code, 0); self.assertTrue(all(r['status'] == 'VALUE' for r in rows))

    def test_s02_selection_shape_keeps_cuts_and_next_run(self):
        cases = [('null', None), ('list', []), ('nested-null', {'sum': None}), ('nested-list', {'sum': []}), ('missing', {}), ('unsupported', {'sum': {'epsilon': .1}}), ('valid', {'sum': {'epsilon': .1}}), ('axis-contradiction', {'sum': {'epsilon': .1}})]
        for name, hyperparameters in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp); request = self.arrange(folder); following = request['runs'][0]
                names = [f'tree:{n}' for n in 'ABCD']
                (folder/'layers.csv').write_text('layer number,'+','.join(names)+'\nlayer 0,0,1,2,3\nlayer 1,0,0,1,1\nlayer 2,0,0,0,0\n', encoding='utf-8')
                metadata = {'clustering_hps': {'atoms': names, 'strategy': 'alternating_epsilon', 'epsilon_step': .05}, 'hyperparameters': hyperparameters}
                if name == 'missing': metadata.pop('hyperparameters')
                if name == 'unsupported': metadata['clustering_hps']['strategy'] = 'unsupported-strategy'
                if name == 'axis-contradiction': metadata['clustering_hps']['atoms'] = list(reversed(names))
                (folder/'metadata.json').write_text(json.dumps(metadata), encoding='utf-8')
                (folder/'completion.json').write_text(json.dumps({'status': 'COMPLETED', 'exit_code': 0}), encoding='utf-8')
                hierarchy = dict(run_id='synthetic/hierdec', method_id='hierdec', subject_id=following['subject_id'], native_format_id='hierdec-v1', binding={'kind': 'direct_ids'}, artifacts={role: {'path': path} for role, path in (('assignment', 'layers.csv'), ('metadata', 'metadata.json'), ('completion', 'completion.json'))})
                request.update(runs=[hierarchy, following], metrics=['SM'], candidate_scope='all-exported')
                code, packet, rows = self.execute(folder, request)
                self.assertEqual(len(packet['runs']), 2)
                self.assertEqual(next(r for r in rows if r['run_id'] == following['run_id'])['status'], 'VALUE')
                if name == 'axis-contradiction':
                    self.assertEqual(packet['runs'][0]['issue']['reason_code'], 'NATIVE_AXIS_ALIGNMENT_MISMATCH')
                    self.assertEqual(len(rows), 1); continue
                cuts = [c for c in packet['catalog'] if c['run_id'] == hierarchy['run_id']]
                self.assertEqual(len(cuts), 3); self.assertEqual(len(rows), 4)
                self.assertEqual(cuts[0]['role'], 'INITIALIZATION')
                self.assertTrue(all(c['scheduling_state'] == 'COMPLETED' for c in cuts))
                self.assertEqual([c['candidate_id'] for c in cuts if c['representative']], ['layer 2'] if name == 'valid' else [])
                if name in ('null', 'list', 'nested-null', 'nested-list'):
                    self.assertEqual(code, 3)
                    self.assertEqual(packet['runs'][0]['auxiliary_findings'][0]['reason_code'], 'INVALID_HIERDEC_EXTENT_METADATA')
                    self.assertEqual(packet['runs'][0]['auxiliary_findings'][0]['scope'], 'TERMINAL_SELECTION')
                else: self.assertEqual(code, 0)

    def test_s03_magnet_domain_and_later_candidate_continuation(self):
        cases = [('negative', 2, 2, [-1, 0, 1, 1], 'MAGNET_LABEL_OUT_OF_RANGE'), ('upper-bound', 2, 2, [2, 0, 1, 1], 'MAGNET_LABEL_OUT_OF_RANGE'), ('boolean-k', 1, True, [0, 0, 0, 0], 'MAGNET_K_IDENTITY_MISMATCH'), ('mismatched-k', 2, 3, [0, 0, 1, 1], 'MAGNET_K_IDENTITY_MISMATCH'), ('boolean-label', 2, 2, [True, 0, 1, 1], 'INVALID_SERVICE_LABEL'), ('unused-columns', 4, 4, [0, 0, 2, 2], None)]
        for name, requested_k, hard_k, labels, reason in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp); request = self.arrange(folder); following = request['runs'][0]
                nodes = [{'canonical_id': f'op:{n}'} for n in 'abcd']; raw = json.dumps(nodes).encode()
                (folder/'axis.json').write_bytes(raw)
                groups = {}
                for node, label in zip(nodes, labels): groups.setdefault(str(label), []).append(node['canonical_id'])
                (folder/'selected.csv').write_text('\n'.join(','.join(g) for g in groups.values())+'\n', encoding='utf-8')
                for filename, k, values in (('hard.json', hard_k, labels), ('later.json', 5, [1, 1, 4, 4])):
                    (folder/filename).write_text(json.dumps({'k': k, 'node_axis_sha256': digest(raw), 'labels': values}), encoding='utf-8')
                (folder/'readback.json').write_text(json.dumps({'selected_k': requested_k, 'candidates': [{'k': requested_k, 'artifact': {'path': 'hard.json'}}, {'k': 5, 'artifact': {'path': 'later.json'}}]}), encoding='utf-8')
                native = dict(run_id='synthetic/magnet', method_id='magnet', subject_id=following['subject_id'], native_format_id='magnet-v1', binding={'kind': 'direct_ids'}, artifacts={role: {'path': path} for role, path in (('assignment', 'selected.csv'), ('axis', 'axis.json'), ('readback', 'readback.json'))})
                request.update(runs=[native, following], metrics=['CHD'], candidate_scope='all-exported')
                code, packet, rows = self.execute(folder, request)
                self.assertEqual(len(rows), 3); self.assertEqual(code, 3 if reason else 0)
                target = next(c for c in packet['catalog'] if c['candidate_id'] == f'k-{requested_k}')
                self.assertEqual(target['metadata']['native_artifact'], {'path': 'hard.json'})
                self.assertEqual(target['representative'], reason is None)
                if reason: self.assertEqual(target['issues'][0]['reason_code'], reason)
                for row in rows:
                    self.assertEqual(row['status'], 'INVALID' if reason and row['candidate_id'] == f'k-{requested_k}' else 'VALUE')
                later = next(c for c in packet['catalog'] if c['candidate_id'] == 'k-5')
                self.assertEqual(later['native_descriptors']['native_services'], ['1', '4'])

    def arrange(self, folder):
        request = json.loads((ROOT/'manifests/ordinary-example-static-v1_3.json').read_bytes())
        for role in ('evidence', 'assignment', 'reference'):
            value = json.loads((ROOT/f'tests/fixtures/ordinary-{role}.json').read_bytes())
            (folder/f'{role}.json').write_text(json.dumps(value), encoding='utf-8')
        request['projects'][0]['evidence'] = {'path': 'evidence.json'}
        request['projects'][0]['reference'] = {'path': 'reference.json'}
        request['runs'][0]['artifacts']['assignment'] = {'path': 'assignment.json'}
        return request

    def execute(self, folder, request, name='out'):
        path = folder/'request.json'; path.write_text(json.dumps(request), encoding='utf-8')
        code = evaluate(path, folder/name)
        packet = json.loads((folder/name/'manifest.json').read_bytes())
        rows = [json.loads(s) for s in (folder/name/'results.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(packet['processing_state'], 'COMPLETED')
        self.assertEqual(len(rows), len({r['result_id'] for r in rows}))
        return code, packet, rows

    def test_dependency_failures_are_scoped_and_reference_is_lazy(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder)
            request['projects'][0]['reference'] = {'path': 'absent.json'}
            request['metrics'] = ['SM', 'CHD']
            data = json.loads((folder/'evidence.json').read_bytes())
            data['operations'][0]['input_atoms'] = None
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            _, packet, rows = self.execute(folder, request, 'unrequested')
            self.assertTrue(all(r['status'] == 'VALUE' for r in rows))
            self.assertFalse(any('absent.json' in a['path'] for a in packet['artifacts']))
            request['metrics'] = ['SM', 'CHD', 'CHM', 'ARI', 'PairPRF']
            _, _, rows = self.execute(folder, request, 'requested')
            self.assertEqual({r['status'] for r in rows if r['family'] in ('SM', 'CHD')}, {'VALUE'})
            self.assertEqual(next(r for r in rows if r['family'] == 'CHM')['reason_code'], 'INVALID_SIGNATURE_ATOMS')
            self.assertEqual(len([r for r in rows if r['reason_code'] == 'ARTIFACT_NOT_AVAILABLE']), 4)
            request['projects'][0]['reference'] = {'path': 'reference.json'}
            (folder/'reference.json').write_text('{"labels": null}', encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'invalid-reference')
            self.assertEqual(len([r for r in rows if r['reason_code'] == 'INVALID_FIXED_REFERENCE_POLICY']), 4)
            self.assertEqual(next(r for r in rows if r['family'] == 'CHD')['status'], 'VALUE')

    def test_graph_units_and_operation_issues_are_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder); request['metrics'] = ['ICP', 'CHD']
            data = json.loads((folder/'evidence.json').read_bytes())
            data['graphs']['TYPE']['positive_pairs'][0][2] = -1
            data['graphs']['EXECUTABLE'] = {'available': True, 'count_mode': 'DISTINCT_METHOD_PAIR', 'positive_pairs': [['op:a', 'op:b', 2.0]]}
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'bad-type')
            self.assertEqual([r['status'] for r in rows], ['INVALID', 'VALUE'])
            candidate = Candidate('exec', [(f'op:{n}', '0' if n in 'ab' else '1', None) for n in 'abcd'], 'EXECUTABLE')
            data['unit_policies'] = {}  # No Java class panel requested by this generic fixture.
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            with patch('mono2micro_eval.engine.adapters.read', return_value=[candidate]):
                _, _, rows = self.execute(folder, request, 'good-exec')
            self.assertEqual({r['status'] for r in rows}, {'VALUE'})
            self.assertEqual(rows[0]['support']['count_mode'], 'DISTINCT_METHOD_PAIR')
            data['operations'][0]['owner_id'] = None
            data['graphs']['TYPE']['positive_pairs'][0][2] = 1
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'bad-owner')
            self.assertEqual([r['status'] for r in rows], ['VALUE', 'INVALID'])

    def test_overlap_preserves_sets_counts_and_no_hard_descriptors(self):
        ev = {'units': {'TYPE': {'A', 'B'}}, 'operations': {}, 'inventory_complete': True}
        run = {'method_id': 'mo2om', 'binding': {'kind': 'direct_ids'}}
        records = [('A', '0', 0), ('A', '1', 0), ('B', '1', 1)]
        bounds = [bind(Candidate('x', order, metadata={'allows_overlap': True}), run, ev, None) for order in (records, list(reversed(records)))]
        self.assertEqual(bounds[0]['native_descriptors'], bounds[1]['native_descriptors'])
        self.assertEqual(bounds[0]['input_fingerprint'], bounds[1]['input_fingerprint'])
        for bound in bounds:
            desc = bound['native_descriptors']
            self.assertEqual(desc['resolved_membership_sizes'], {'0': 1, '1': 2})
            self.assertEqual(desc['resolved_unique_assigned_count'], 2)
            self.assertEqual(desc['resolved_distinct_membership_count'], 3)
            self.assertEqual(bound['membership'], {})
            view = build(bound, ev)[0]
            self.assertIsNone(view['sizes']); self.assertIsNone(view['operation_sizes'])
            self.assertEqual(view['parent_coverage']['assigned_count'], 2)
        repeated = bind(Candidate('x', records + records[:1], metadata={'allows_overlap': True}), run, ev, None)
        self.assertEqual(repeated['duplicate_memberships'], 1)
        unresolved = bind(Candidate('x', records + [('unknown', '2', 2)], metadata={'allows_overlap': True}), run, ev, None)
        self.assertEqual(unresolved['native_descriptors']['resolved_count_basis'], 'LOWER_BOUND')

    def test_proven_collisions_count_distinct_native_occurrences(self):
        rows = [{'native_key': 'same', 'native_ordinal': i, 'canonical_entity_id': eid, 'mapping_status': 'EXACT', 'record_role': 'NATIVE', 'native_axis_kind': 'SOURCE_NATIVE_ROW'} for i, eid in enumerate(('A', 'B'))]
        run = {'method_id': 'data-centric', 'binding': {'kind': 'r10-ledger', 'records': rows, 'provenance': {'closure': 'closure'}}, 'collision_receipt': 'proof', 'artifacts': {'assignment': {'path': 'assignment'}, 'axis': {'path': 'axis'}}}
        proof = {'policy_id': 'same_service_collision_v1', 'producer_property': 'COMPLETE_AT_MOST_ONCE_ROW_EMISSION', 'graph': 'graph', 'premises': [{'path': key, 'sha256': digest(key.encode())} for key in ('assignment', 'axis')], 'closure_decisions': {'path': 'closure'}}
        class ProofStore:
            def json(self, ref, with_observation=False): return (proof, {'observed_sha256': 'fixture-receipt'}) if with_observation else proof
            def path(self, path): return path
            def read(self, ref): return ref['path'].encode()
        derivation = {'policy_id': 'same_service_collision_v1', 'derived_entity_ids': ['A', 'B']}
        with patch('mono2micro_eval.mapping.collision_memberships', return_value=({'A': '0', 'B': '0'}, derivation)):
            bound = bind(Candidate('x', [('same', '0', None), ('same', '0', None)]), run, {'units': {'TYPE': {'A', 'B'}}}, ProofStore())
        self.assertEqual(bound['native_descriptors']['native_membership_sizes'], {'0': 2})
        self.assertEqual(bound['native_descriptors']['resolved_unique_assigned_count'], 2)

    def test_explicit_ordinals_axis_injectivity_and_snapshot(self):
        axis = {'schema_version': 'mono2micro_native_axis_v1', 'source_snapshot_id': 's', 'rows': [{'ordinal': 0, 'native_key': 'A', 'canonical_id': 'id:A'}]}
        run = {'method_id': 'msextractor', 'source_snapshot_id': 's', 'binding': {'kind': 'preserved-axis-v1', 'artifact': 'axis'}}
        ev = {'units': {'TYPE': {'id:A'}}}; store = Store({'axis': axis})
        for ordinal in (999, '0', True):
            bound = bind(Candidate('bad', [('A', '0', ordinal)]), run, ev, store)
            self.assertFalse(bound['membership']); self.assertTrue(bound['issues'])
        self.assertEqual(bind(Candidate('alias', [('A', '0', None)]), run, ev, store)['membership'], {'id:A': '0'})
        axis['rows'].append({'ordinal': 1, 'native_key': 'Alias', 'canonical_id': 'id:A'})
        with self.assertRaises(InputError): bind(Candidate('x', []), run, ev, store)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder)
            good = copy.deepcopy(request['runs'][0]); good.update(run_id='independent', seed=7, repetition=2, outcome='SAVED', condition_id='explicit')
            request['runs'][0]['source_snapshot_id'] = 'contradiction'; request['runs'].append(good)
            code, packet, rows = self.execute(folder, request)
            self.assertEqual(code, 3); self.assertEqual(len(rows), 10)
            self.assertEqual(packet['runs'][0]['source_snapshot_id'], 'contradiction')
            self.assertEqual(packet['runs'][1]['seed'], 7); self.assertEqual(packet['runs'][1]['outcome'], 'SAVED')

    def test_native_noise_grammar_and_ap_failure(self):
        for labels in ([], [-2], [-1, 0]):
            candidate = mo2om.read({'artifacts': {'assignment': 'a', 'axis': 'axis'}}, Store({'a': {'microservices': [labels]}, 'axis': {'A': {}}}))[0]
            self.assertTrue(candidate.issues); self.assertFalse(candidate.memberships)
        candidate = mo2om.read({'artifacts': {'assignment': 'a', 'axis': 'axis'}}, Store({'a': {'microservices': [[-1], [0, 1]]}, 'axis': {'A': {}, 'B': {}}}))[0]
        self.assertEqual(candidate.memberships, [('A', None, 0), ('B', '0', 1), ('B', '1', 1)])
        values = {'a': {'partition_-1': ['A'], 'partition_4': ['B']}, 'config': {'consider_outliers': True, 'atoms': ['A', 'B']}}
        run = {'artifacts': {'assignment': 'a', 'native_config': 'config'}}
        candidate = rldec.read(run, Store(values))[0]
        self.assertFalse(candidate.issues); self.assertEqual(candidate.memberships, [('A', None, None), ('B', 'partition_4', None)])
        values['config']['consider_outliers'] = False
        self.assertTrue(rldec.read(run, Store(values))[0].issues)
        del values['config']
        candidate = rldec.read(run, Store(values))[0]
        self.assertTrue(candidate.issues); self.assertFalse(any(n == 'A' for n, _, _ in candidate.memberships))
        candidate = monoembed.read({'artifacts': {'assignment': 'a'}}, Store({'a': [{'names': ['A', 'B'], 'clusters': [-1, 0]}]}))[0]
        self.assertEqual(candidate.issues[0]['reason_code'], 'AP_NEGATIVE_OR_FAILED_FIT')
        self.assertTrue(candidate.metadata['hard_view_unavailable'])
        self.assertNotIn('-1', [s for _, s, _ in candidate.memberships])

    def test_hierarchy_extent_missing_completion_and_initialization(self):
        run = {'artifacts': {'assignment': 'csv', 'metadata': 'meta', 'completion': 'done'}}
        values = {'csv': b'layer number,A,B\nlayer 0,0,1\nlayer 1,0,0\nlayer 2,0,0\n', 'meta': {'clustering_hps': {'atoms': ['A', 'B'], 'strategy': 'alternating_epsilon', 'epsilon_step': .05}, 'hyperparameters': {'sum': {'epsilon': .1}}}, 'done': {'status': 'COMPLETED', 'exit_code': 0}}
        cuts = hierdec.read(run, Store(values))
        self.assertEqual(cuts[0].role, 'INITIALIZATION'); self.assertTrue(cuts[-1].representative)
        values['csv'] = b'layer number,A,B\nlayer 0,0,1\nlayer 1,0,0\n'
        self.assertFalse(any(c.representative for c in hierdec.read(run, Store(values))))
        del values['done']
        cuts = hierdec.read(run, Store(values))
        self.assertEqual(len(cuts), 2); self.assertFalse(any(c.issues for c in cuts))
        self.assertEqual(run['_auxiliary_findings'][0]['scope'], 'TERMINAL_SELECTION')

    def test_optional_diagnostics_and_later_native_candidates(self):
        axis = json.dumps([{'canonical_id': 'op:a'}, {'canonical_id': 'op:b'}]).encode()
        values = {'axis': axis, 'rb': {'candidates': [{'k': 2, 'artifact': 'missing'}, {'k': 3, 'artifact': 'hard'}], 'selected_k': 3}, 'hard': {'k': 3, 'labels': [0, 1], 'node_axis_sha256': digest(axis)}}
        run = {'artifacts': {'axis': 'axis', 'readback': 'rb', 'assignment': 'absent-selected', 'native_objectives': 'absent-objectives'}}
        candidates = magnet.read(run, Store(values))
        self.assertEqual(len(candidates), 2); self.assertTrue(candidates[0].issues)
        self.assertFalse(candidates[1].issues); self.assertFalse(candidates[1].representative)
        self.assertEqual(len(candidates[1].memberships), 2)
        run = {'artifacts': {'assignment': 'a', 'table_axis': 'missing'}}
        self.assertEqual(data_centric.read(run, Store({'a': b'cluster: 0\nA\n'}))[0].memberships, [('A', '0', None)])
        self.assertEqual(run['_auxiliary_findings'][0]['scope'], 'TABLE_AXIS')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder); request['candidate_scope'] = 'all-exported'
            valid = Candidate('valid', [(f'tree:{n}', 'a' if n in 'AB' else 'b', None) for n in 'ABCD'])
            bad = Candidate('bad', [('tree:A', 'a', None), ('tree:A', None, None)])
            with patch('mono2micro_eval.engine.adapters.read', return_value=[bad, valid]):
                _, packet, rows = self.execute(folder, request)
            self.assertEqual(len(rows), 20); self.assertEqual(packet['catalog'][1]['scheduling_state'], 'COMPLETED')
            self.assertTrue(all(r['status'] == 'VALUE' for r in rows if r['candidate_id'] == 'valid'))

    def test_evidence_fingerprints_relocation_and_candidate_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder)
            _, _, rows = self.execute(folder, request, 'baseline'); baseline = {r['family']: r for r in rows}
            (folder/'relocated.json').write_bytes((folder/'evidence.json').read_bytes()); request['projects'][0]['evidence'] = {'path': 'relocated.json'}
            _, _, rows = self.execute(folder, request, 'relocated')
            self.assertEqual([r['comparability_key'] for r in rows], [r['comparability_key'] for r in self._rows(folder/'baseline')])
            data = json.loads((folder/'relocated.json').read_bytes()); data['graphs']['TYPE']['positive_pairs'][0][2] = 17
            data['operations'][0]['name'] = 'changedName'; data['operations'][0]['input_atoms'] = ['Changed']
            (folder/'relocated.json').write_text(json.dumps(data), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'changed')
            for row in rows:
                if row['family'] in ('ICP', 'CHD', 'CHM'):
                    self.assertNotEqual(row['comparability_key'], baseline[row['family']]['comparability_key'])
                    self.assertNotEqual(row['input_fingerprint'], baseline[row['family']]['input_fingerprint'])
            prior = {r['family']: r for r in rows}
            assignment = json.loads((folder/'assignment.json').read_bytes()); assignment['partitions'][0]['name'] = 'renamed'
            (folder/'assignment.json').write_text(json.dumps(assignment), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'labels')
            for row in rows:
                self.assertEqual(row['comparability_key'], prior[row['family']]['comparability_key'])
                self.assertNotEqual(row['input_fingerprint'], prior[row['family']]['input_fingerprint'])

    def _rows(self, folder):
        return [json.loads(s) for s in (folder/'results.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_count_modes_ned_policy_and_unknown_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder); request['metrics'] = ['ICP', 'CHD', 'NED']
            data = json.loads((folder/'evidence.json').read_bytes())
            for mode in ('CALLSITE_TARGET_ENTITY', 'DISTINCT_METHOD_PAIR', 'BINARY_ENTITY_PAIR'):
                data['graphs']['TYPE']['count_mode'] = mode
                (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
                _, packet, rows = self.execute(folder, request, mode)
                row = rows[0]; self.assertEqual(row['count_mode'], mode); self.assertEqual(row['support']['count_mode'], mode)
                self.assertAlmostEqual(row['value'], 1/3 if mode == 'BINARY_ENTITY_PAIR' else (1+log(2))/((1+log(3))+(1+log(2))+(1+log(1))))
                self.assertIn('source_fingerprint', packet['implementation'])
            del data['unit_policies']; data['language'] = 'synthetic-go-like'; data['inventory_complete'] = False
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'unjustified')
            self.assertEqual(next(r for r in rows if r['family'] == 'NED')['reason_code'], 'UNJUSTIFIED_SIZE_BAND_UNIT')
            self.assertFalse(any(r['scope_status'] == 'FULL' for r in rows))
            data['inventory_complete'] = True
            data['unit_policies'] = {'TYPE': {'policy_id': 'synthetic_approved_equivalence_fixture', 'semantics': 'APPROVED_CLASS_EQUIVALENT'}}
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'explicit-equivalence')
            self.assertEqual(next(r for r in rows if r['family'] == 'NED')['status'], 'VALUE')
            data['unit_policies'] = 'malformed'
            (folder/'evidence.json').write_text(json.dumps(data), encoding='utf-8')
            _, _, rows = self.execute(folder, request, 'malformed-policy')
            self.assertEqual(next(r for r in rows if r['family'] == 'NED')['reason_code'], 'INVALID_UNIT_POLICY')
            self.assertEqual(next(r for r in rows if r['family'] == 'CHD')['status'], 'VALUE')

    def test_duplicates_typed_requests_and_explicit_root_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp); request = self.arrange(folder); request['metrics'] = ['CHD', 'CHD']
            path = folder/'request.json'; path.write_text(json.dumps(request), encoding='utf-8')
            with self.assertRaisesRegex(InputError, 'DUPLICATE_METRIC_REQUEST'): read_request(path)
            request['metrics'] = ['CHD']; request['runs'].append(dict(request['runs'][0], run_id='independent'))
            duplicate = Candidate('duplicate', [])
            valid = Candidate('valid', [(f'tree:{n}', 's', None) for n in 'ABCD'])
            with patch('mono2micro_eval.engine.adapters.read', side_effect=[[duplicate, duplicate], [valid]]):
                _, packet, rows = self.execute(folder, request)
            self.assertEqual(len(rows), 1); self.assertEqual(rows[0]['run_id'], 'independent')
            self.assertEqual(packet['runs'][0]['issue']['reason_code'], 'DUPLICATE_OR_INVALID_CANDIDATE_ID')
            store = Artifacts(folder, {r'X:\example-export': str(folder/'mapped')})
            self.assertEqual(store.path(r'X:\example-export\inputs\evidence.json'), (folder/'mapped/inputs/evidence.json').resolve())
            request['metrics'] = [{}]; path.write_text(json.dumps(request), encoding='utf-8')
            with self.assertRaises(InputError): read_request(path)

    def test_known_scope_exclusion_does_not_hide_unknown_local_endpoint(self):
        target = {'reference_kind': 'LOCAL', 'stable_id': 'excluded'}
        site = {'id': 's', 'caller_id': 'e', 'kind': 'METHOD_CALL', 'declared_target': {'status': 'RESOLVED_LOCAL', 'target': target}}
        relation = {'kind': 'INVOKES_DECLARED', 'source_id': 'e', 'site_id': 's', 'target_reference': target, 'declared_target': {'status': 'RESOLVED_LOCAL'}, 'evidence_channel': 'JAVA_DECLARED_TARGET'}
        data = {'relations': [relation], 'invocation_sites': [site]}
        units = {'TYPE': {'T'}, 'EXECUTABLE': {'e'}}; ops = {'e': {'owner_type_id': 'T'}}
        graphs, counts, _ = normalize_calls(data, units, ops, {'excluded'})
        self.assertEqual(counts['KNOWN_OUT_OF_SCOPE'], 1); self.assertEqual(graphs['TYPE'], [])
        with self.assertRaises(InputError): normalize_calls(data, units, ops)

if __name__ == '__main__': unittest.main()
