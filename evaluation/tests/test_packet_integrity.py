"""Packet relationships and lifecycle through the public process entry points."""
import copy
import csv
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests import test_cli_reporting, test_dual_views, test_process_review, test_profile13


ROOT = Path(__file__).resolve().parents[1]


def save(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


def read_packet(directory):
    manifest = json.loads((directory / 'manifest.json').read_bytes())
    rows = [json.loads(line) for line in (directory / 'results.jsonl').read_bytes().splitlines()]
    return manifest, rows


class PacketTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def command(self, *args, code=0, diagnostic=None, module='mono2micro_eval', script=None):
        # The same suite runs against a source tree or a separately installed wheel.
        source = (ROOT / 'mono2micro_eval').is_dir()
        flags = ['-B'] if source else ['-I', '-B']
        entry = ['-m', module] if script is None else ['-c', script]
        result = subprocess.run([sys.executable, *flags, *entry, *map(str, args)],
                                cwd=ROOT if source else self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        if diagnostic is not None:
            self.assertIn(diagnostic, result.stderr)
        return result.stdout

    def readers(self, packet, output, error=None):
        expected = 2 if error else 0
        self.command(packet, module='mono2micro_eval.verify_packet', code=expected, diagnostic=error)
        for route in ('report', 'report-wide'):
            destination = output / route
            self.command(route, '--results', packet, '--out', destination, code=expected, diagnostic=error)
            self.assertEqual(destination.exists(), error is None)
            if error is None:
                report = destination if route == 'report' else destination / 'report.html'
                self.assertIn('<html', report.read_text(encoding='utf-8'))

    def reject_packet(self, packet, manifest, rows, diagnostic):
        save(packet / 'manifest.json', manifest)
        (packet / 'results.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        self.readers(packet, self.root / 'fresh', diagnostic)
        for route in ('report', 'report-wide'):
            destination = self.root / ('occupied-' + route)
            sentinel = destination if route == 'report' else destination / 'report.html'
            sentinel.parent.mkdir(exist_ok=True)
            sentinel.write_bytes(b'previous report\x00')
            self.command(route, '--results', packet, '--out', destination, code=2, diagnostic='OUTPUT_ALREADY_EXISTS')
            self.assertEqual(sentinel.read_bytes(), b'previous report\x00')
            if route == 'report-wide':
                self.assertEqual(list(destination.iterdir()), [sentinel])

    def test_dispatch_view_counts_from_resolved_entities(self):
        packet = self.root / 'dispatch'
        self.command('evaluate', '--manifest', ROOT / 'examples/dispatch/request.json', '--out', packet)
        original, rows = read_packet(packet)
        vid = 'dispatch-example/decomposition-0/entity/full'
        self.assertEqual(original['views'][vid]['active_services'], ['0', '2'])
        self.assertEqual(original['catalog'][0]['native_descriptors']['canonical_membership_pairs'],
                         [['type:desk', '2'], ['type:order', '2'], ['type:stock', '0']])
        self.readers(packet, self.root)
        cases = [('K_active', n, 'VIEW_ACTIVE_COUNT_MISMATCH') for n in (93, 1, True, -1)]
        cases += [('assigned_count', n, 'VIEW_ASSIGNED_COUNT_MISMATCH') for n in (93, 2, 3.0)]
        for field, value, reason in cases:
            with self.subTest(field=field, value=value):
                m = copy.deepcopy(original)
                m['views'][vid][field] = value
                self.reject_packet(packet, m, rows, f'{reason}: {vid}')
        m = copy.deepcopy(original)
        view = m['views'][vid]
        view.update(K_active=1, active_services=['2'], sizes={'2': 3})
        self.reject_packet(packet, m, rows, f'VIEW_ACTIVE_SERVICES_MISMATCH: {vid}')
        m = copy.deepcopy(original)
        m['views'][vid]['parent_coverage']['assigned_count'] = 2
        self.reject_packet(packet, m, rows, f'VIEW_PARENT_COUNT_MISMATCH: {vid}')

    def test_empty_slots_overlap_and_abstention(self):
        request, path = test_cli_reporting.IntegrationTests().request(self.root)
        first = request['runs'][0]
        assignment = json.loads(Path(first['artifacts']['assignment']['path']).read_bytes())
        assignment['partitions'].append({'name': 'vacant', 'classes': []})
        save(self.root / 'slots.json', assignment)
        first['artifacts'] = {'assignment': 'slots.json'}
        entities = [e for group in assignment['partitions'] for e in group['classes']]
        self.assertEqual(len(entities), 4)
        save(self.root / 'axis.json', dict.fromkeys(entities, {}))
        save(self.root / 'overlap.json', {'microservices': [[0, 1], [1], [-1], [-1]]})
        request['runs'].append(dict(first, run_id='overlap', method_id='mo2om', native_format_id='mo2om-v1',
                                    artifacts={'axis': 'axis.json', 'assignment': 'overlap.json'}))
        save(path, request)
        packet = self.root / 'overlap'
        self.command('evaluate', '--manifest', path, '--out', packet)
        m, rows = read_packet(packet)
        hard = m['views'][first['run_id'] + '/selected/entity/full']
        self.assertEqual((len(m['catalog'][0]['metadata']['declared_slots']), hard['K_active']), (3, 2))
        self.assertNotIn('vacant', hard['active_services'])
        vid = 'overlap/native/entity/full'
        view = m['views'][vid]
        self.assertEqual((view['base_count'], view['assigned_count'], view['K_active']), (4, 2, None))
        self.assertEqual(view['parent_coverage']['unassigned_count'], 2)
        self.readers(packet, self.root)
        view['assigned_count'] = 3  # Three edges on two assigned entities.
        self.reject_packet(packet, m, rows, f'VIEW_ASSIGNED_COUNT_MISMATCH: {vid}')

    def test_split_owners_and_fixed_reference_count_type_identities(self):
        # a0/a1 are split across services but both belong to A. b0 belongs to B.
        # Z has no executable. Only B and Z are in the fixed reference.
        test_profile13.Profile13Tests().magnet_fixture(self.root, [0, 1, 1], zero_class=True)
        ref = self.root / 'reference.json'
        reference = json.loads(ref.read_bytes())
        reference.update(population=['B', 'Z'], labels={'B': 'business', 'Z': 'business'})
        save(ref, reference)
        packet = self.root / 'split'
        self.command('evaluate', '--manifest', self.root / 'request.json', '--out', packet)
        original, rows = read_packet(packet)
        self.readers(packet, self.root)
        for panel, expected in [('entity/full', ['A', 'B']), ('reference/fixed_reference_v1', ['B'])]:
            vid = 'magnet/fixture/k-2/' + panel
            m = copy.deepcopy(original)
            v = m['views'][vid]
            self.assertIsNone(v['K_active'])
            self.assertEqual(m['populations'][v['assigned_population']], expected)
            self.assertEqual((v['assigned_count'], v['scored_count']), (len(expected), 0))
            v['assigned_count'] -= 1
            self.reject_packet(packet, m, rows, f'VIEW_POPULATION_COUNT_MISMATCH: {vid}')
        # Previous packets retained the split witness and class presence count.
        # They remain readable without the optional assigned owner population.
        for v in original['views'].values():
            v.pop('assigned_population', None)
        save(packet / 'manifest.json', original)
        legacy_out = self.root / 'legacy-reports'
        legacy_out.mkdir()
        self.readers(packet, legacy_out)
        vid = 'magnet/fixture/k-2/entity/full'
        original['views'][vid]['assigned_count'] = 1
        self.reject_packet(packet, original, rows, f'VIEW_PARENT_COUNT_MISMATCH: {vid}')

    def test_snapshots_follow_row_owners_and_actual_stream(self):
        inputs = self.root / 'inputs'
        shutil.copytree(ROOT / 'examples/dispatch', inputs)
        path = inputs / 'request.json'
        request = json.loads(path.read_bytes())
        first = request['runs'][0]
        bad = dict(first, run_id='mismatch', source_snapshot_id='other:requested')
        # Produce the real zero-row input finding before mixing in populated runs.
        request['runs'] = [bad]
        save(path, request)
        zero = self.root / 'zero'
        self.command('evaluate', '--manifest', path, '--out', zero, code=3)
        m, rows = read_packet(zero)
        diagnostic = m['runs'][0]
        self.assertEqual((diagnostic['result_count'], rows, diagnostic['processing_state']),
                         (0, [], 'COMPLETED_WITH_INPUT_FINDING'))
        self.assertEqual(diagnostic['issue']['reason_code'], 'RUN_SOURCE_SNAPSHOT_MISMATCH')
        self.assertEqual(m['findings'][0]['reason_code'], 'RUN_SOURCE_SNAPSHOT_MISMATCH')
        self.readers(zero, self.root)
        diagnostic['result_count'] = 1
        self.reject_packet(zero, m, rows, 'RUN_RESULT_COUNT_MISMATCH: mismatch')

        second = dict(first, run_id='second', subject_id='second-project')
        second_project = dict(request['projects'][0], subject_id='second-project', source_snapshot_id='second:snap',
                              evidence='second-evidence.json')
        evidence = json.loads((inputs / 'evidence.json').read_bytes())
        save(inputs / 'second-evidence.json', dict(evidence, source_snapshot_id='second:snap'))
        axis = json.loads((inputs / 'axis.json').read_bytes())
        save(inputs / 'second-axis.json', dict(axis, source_snapshot_id='second:snap'))
        second['binding'] = dict(second['binding'], artifact='second-axis.json')
        request['projects'].append(second_project)
        request['runs'] = [bad, first, second]
        save(path, request)
        packet = self.root / 'mixed'
        self.command('evaluate', '--manifest', path, '--out', packet, code=3)
        original, rows = read_packet(packet)
        self.assertEqual([r['result_count'] for r in original['runs']], [0, 10, 10])
        outputs = self.root / 'positive'
        outputs.mkdir()
        self.readers(packet, outputs)
        m = copy.deepcopy(original)
        m['projects'][1]['source_snapshot_id'] = 'other:project'
        self.reject_packet(packet, m, rows, 'RUN_PROJECT_SNAPSHOT_MISMATCH: second: project second-project')
        m = copy.deepcopy(original)
        m['runs'][1]['result_count'] = 0
        self.reject_packet(packet, m, rows, 'RUN_RESULT_COUNT_MISMATCH: dispatch-example')

        # Evaluate a family with only unavailable scalars, then spoof its run state.
        request['projects'] = request['projects'][:1]
        request['runs'] = [first]
        request['metrics'] = ['ARI']
        save(path, request)
        nulls = self.root / 'nulls'
        self.command('evaluate', '--manifest', path, '--out', nulls)
        m, rows = read_packet(nulls)
        self.assertEqual([(r['value'], r['status']) for r in rows], [(None, 'UNAVAILABLE')])
        self.readers(nulls, packet)
        m['projects'][0]['source_snapshot_id'] = 'other:project'
        m['runs'][0].update(processing_state='COMPLETED_WITH_INPUT_FINDING', result_count=0,
                            issue=diagnostic['issue'])
        self.reject_packet(nulls, m, rows, 'RUN_PROJECT_SNAPSHOT_MISMATCH: dispatch-example: project dispatch')

    def test_scoped_catalog_and_counts(self):
        # Dispatch and its repeat use the same native candidate ID. A second
        # method has its own candidate. Every mutation starts from this packet.
        inputs = self.root / 'input'
        shutil.copytree(ROOT / 'examples/dispatch', inputs)
        request = json.loads((inputs / 'request.json').read_bytes())
        first = request['runs'][0]
        request['runs'].append(dict(first, run_id='repeat'))
        request['runs'].append(dict(first, run_id='other', method_id='rldec', native_format_id='rldec-v1',
                                    artifacts={'assignment': 'partition.json'}, binding={'kind': 'direct_ids'}))
        save(inputs / 'partition.json', {'partition_0': ['type:desk', 'type:order'], 'partition_1': ['type:stock']})
        save(inputs / 'request.json', request)
        packet = self.root / 'packet'
        self.command('evaluate', '--manifest', inputs / 'request.json', '--out', packet)
        manifest, rows = read_packet(packet)
        self.assertEqual((len(manifest['catalog']), len(rows)), (3, 30))
        self.assertEqual(manifest['status_counts'], {'VALUE': 18, 'UNAVAILABLE': 12})
        other_view = next(r['view_id'] for r in rows if r['run_id'] == 'repeat')
        vid = rows[0]['view_id']
        cases = [
            ('UNKNOWN_REPORT_RUN', lambda m, r: r[0].update(run_id='absent-from-run-catalog', candidate_id='no-such-candidate')),
            ('UNKNOWN_REPORT_CANDIDATE', lambda m, r: r[0].update(candidate_id='absent')),
            ('UNKNOWN_REPORT_CANDIDATE', lambda m, r: r[0].update(candidate_id='final-production')),
            ('RESULT_VIEW_OWNER_MISMATCH', lambda m, r: r[0].update(view_id=other_view)),
            ('RESULT_ID_MISMATCH', lambda m, r: r[0].update(result_id='wrong-identity')),
            ('RESULT_COUNT_MISMATCH', lambda m, r: r.pop()),
            ('DUPLICATE_REPORT_RESULT', lambda m, r: r[1].update(result_id=r[0]['result_id'])),
            ('DUPLICATE_REPORT_CANDIDATE', lambda m, r: m['catalog'].append(m['catalog'][0])),
            ('DUPLICATE_OR_MISSING_ID', lambda m, r: m['runs'].append(m['runs'][0])),
            ('CANDIDATE_COUNT_MISMATCH', lambda m, r: m['runs'][0].update(candidate_count=2)),
            ('RUN_RESULT_COUNT_MISMATCH', lambda m, r: m['runs'][0].update(result_count=9)),
            ('CANDIDATE_RESULT_COUNT_MISMATCH', lambda m, r: m['catalog'][0].update(result_count=9)),
            ('INVALID_VIEW_OWNER', lambda m, r: m['views'][vid].update(native_descriptor_ref='other/final-production')),
            ('VIEW_POPULATION_COUNT_MISMATCH', lambda m, r: m['views'][vid].update(base_count=999)),
            ('VIEW_RESULT_COUNT_MISMATCH', lambda m, r: m['views'][vid].update(result_count=999)),
            ('REPRESENTATIVE_CATALOG_MISMATCH', lambda m, r: m['runs'][0].update(representative_ids=[])),
        ]
        offline = self.root / 'offline'
        offline.mkdir()
        for name in ('manifest.json', 'results.jsonl'):
            shutil.copyfile(packet / name, offline / name)
        inputs.rename(self.root / 'retired')
        self.readers(offline, self.root)
        self.assertEqual((self.root / 'report').read_bytes(), (packet / 'report.html').read_bytes())
        before = (self.root / 'report').read_bytes()
        matrix = (self.root / 'report-wide' / 'candidate_matrix.csv').read_bytes()
        for index, (reason, mutate) in enumerate(cases):
            with self.subTest(reason=reason, index=index):
                m, r = copy.deepcopy(manifest), copy.deepcopy(rows)
                mutate(m, r)
                save(offline / 'manifest.json', m)
                (offline / 'results.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in r), encoding='utf-8')
                self.readers(offline, self.root / str(index), reason)
        for route in ('report', 'report-wide'):
            self.command(route, '--results', offline, '--out', self.root / route,
                         code=2, diagnostic='OUTPUT_ALREADY_EXISTS')
        self.assertEqual((self.root / 'report').read_bytes(), before)
        self.assertEqual((self.root / 'report-wide' / 'candidate_matrix.csv').read_bytes(), matrix)

    def test_sparse_and_unscheduled_candidates(self):
        request, path = test_cli_reporting.IntegrationTests().request(self.root)
        run = request['runs'][0]
        run['native_format_id'] = 'unsupported'
        save(path, request)
        packet = self.root / 'unsupported'
        self.command('evaluate', '--manifest', path, '--out', packet)
        m, rows = read_packet(packet)
        self.assertEqual((m['processing_state'], m['catalog'], rows), ('COMPLETED', [], []))
        self.assertEqual(m['findings'][0]['reason_code'], 'UNSUPPORTED_NATIVE_FORMAT')
        out = self.root / 'sparse-reports'
        out.mkdir()
        self.readers(packet, out)

        request['metrics'] = ['NED']
        run.update(method_id='hierdec', native_format_id='hierdec-v1',
                   artifacts={'assignment': 'layers.csv', 'metadata': 'meta.json', 'completion': 'done.json'})
        axis = ['tree:' + x for x in 'ABCD']
        (self.root / 'layers.csv').write_text('layer number,' + ','.join(axis) +
                                              '\nlayer 0,0,1,2,3\nlayer 1,0,0,1,1\n', encoding='utf-8')
        save(self.root / 'meta.json', {'clustering_hps': {'atoms': axis, 'strategy': 'alternating_epsilon',
                                                         'epsilon_step': 0.1}, 'hyperparameters': {'sum': {'epsilon': 0.1}}})
        save(self.root / 'done.json', {'status': 'COMPLETED', 'exit_code': 0})
        for scope, expected in [('representative', ['layer 1']), ('all-exported', ['layer 0', 'layer 1'])]:
            request['candidate_scope'] = scope
            save(path, request)
            packet = self.root / scope
            self.command('evaluate', '--manifest', path, '--out', packet)
            m, rows = read_packet(packet)
            self.assertEqual(m['runs'][0]['representative_ids'], ['layer 1'])
            self.assertEqual(len(m['catalog']), 2)
            self.assertEqual([r['candidate_id'] for r in rows], expected)
            self.assertTrue(all(r['family'] == 'NED' and r['value'] == 1 for r in rows))
            destination = self.root / (scope + '-reports')
            destination.mkdir()
            self.readers(packet, destination)

    def test_assigned_only_boolean(self):
        request, path = test_cli_reporting.IntegrationTests().request(self.root)
        run = request['runs'][0]
        assignment = json.loads(Path(run['artifacts']['assignment']['path']).read_bytes())
        omitted = assignment['partitions'][-1]['classes'].pop()
        save(self.root / 'partial.json', assignment)
        run.update(artifacts={'assignment': 'partial.json'}, known_omitted_ids=[omitted])
        for label, enabled in [('default', True), ('true', True), ('false', False)]:
            if label != 'default':
                request['assigned_only_diagnostics'] = enabled
            save(path, request)
            packet = self.root / label
            self.command('evaluate', '--manifest', path, '--out', packet)
            m, rows = read_packet(packet)
            diagnostics = [r for r in rows if m['views'][r['view_id']]['policy'] == 'assigned_only_v1']
            self.assertIs(m['effective_options']['assigned_only_diagnostics'], enabled)
            self.assertEqual((len(rows), len(diagnostics)), (16, 6) if enabled else (10, 0))
            self.assertTrue(all(r['status'] == 'VALUE' for r in diagnostics))
            self.command(packet, module='mono2micro_eval.verify_packet')
        retained = (packet / 'manifest.json').read_bytes()
        for value in ('false', 'true', 0, 1, None, [], {}):
            with self.subTest(value=value):
                request['assigned_only_diagnostics'] = value
                save(path, request)
                for out in (self.root / 'rejected', packet):
                    self.command('evaluate', '--manifest', path, '--out', out, code=2,
                                 diagnostic='INVALID_ASSIGNED_ONLY_DIAGNOSTICS')
                self.assertFalse((self.root / 'rejected').exists())
                self.assertEqual((packet / 'manifest.json').read_bytes(), retained)

    def test_dual_run_labels_and_offline_values(self):
        inputs = self.root / 'inputs'
        inputs.mkdir()
        request, _ = test_dual_views.DualViewTests().fixture(inputs)
        first = request['runs'][0]
        first.update(run_id='a<&', seed=17)
        request['runs'].append(dict(first, run_id='b', seed=23, artifacts={'assignment': 'alternative.json'}))
        save(inputs / 'alternative.json', {'level': 'class', 'partitions': [
            {'name': 'x', 'classes': ['e0', 'e3']}, {'name': 'y', 'classes': ['e1', 'e2']}]})
        save(inputs / 'request.json', request)
        packet = self.root / 'dual'
        self.command('evaluate', '--manifest', inputs / 'request.json', '--out', packet)
        inputs.rename(self.root / 'retired')
        self.command('report', '--results', packet, '--out', self.root / 'offline')
        self.command('report-wide', '--results', packet, '--out', self.root / 'wide')
        for name in ('PANEL_RESULTS.csv', 'report.html'):
            self.assertEqual((packet / name).read_bytes(), (self.root / 'wide' / name).read_bytes())
        self.assertEqual((packet / 'report.html').read_bytes(), (self.root / 'offline').read_bytes())
        page = (self.root / 'offline').read_text(encoding='utf-8')
        self.assertNotIn('seed', re.search(r'<h1>(.*?)</h1>', page)[1].lower())
        table = page.split('<h3>source entity</h3>')[1].split('</table>')[0]
        html_rows = re.findall(r'<tr>(<td>.*?)</tr>', table)
        with (packet / 'PANEL_RESULTS.csv').open(encoding='utf-8', newline='') as stream:
            source = [r for r in csv.DictReader(stream) if r['panel'] == 'source_entity']
        self.assertEqual([(r['run_id'], float(r['ICP'])) for r in source], [('a<&', 1.), ('b', 0.)])
        self.assertEqual(len(html_rows), len(source))
        for csv_row, rendered, seed in zip(source, html_rows, (17, 23)):
            cells = re.findall(r'<td>(.*?)</td>', rendered)
            self.assertIn(html.escape(csv_row['run_id'])+' / '+html.escape(csv_row['candidate_id']), cells[0])
            self.assertIn('Seed '+str(seed), cells[0])
            self.assertEqual(cells[1], ' / '.join(csv_row[k] for k in ('method_id','condition','scope')))
            self.assertEqual(float(cells[4].split('<')[0]), float(csv_row['ICP']))
        m, rows = read_packet(packet)
        del m['runs'][0]['seed']
        save(packet / 'manifest.json', m)
        self.command('report', '--results', packet, '--out', self.root / 'no-seed')
        unseeded = (self.root / 'no-seed').read_text(encoding='utf-8')
        self.assertNotIn('Seed 0', unseeded)
        self.assertNotIn('Seed 17', unseeded)
        self.assertIn('Seed 23', unseeded)
        rows[0]['parent_run_id'] = 'b'
        (packet/'results.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        for route in ('report', 'report-wide'):
            target = self.root / ('bad-' + route)
            self.command(route, '--results', packet, '--out', target, code=2, diagnostic='RESULT_PARENT_MISMATCH')
            self.assertFalse(target.exists())

    def test_renderer_interruption_and_destination_preservation(self):
        _, ordinary = test_cli_reporting.IntegrationTests().request(self.root)
        test_process_review.fixture(self.root / 'cover-input')
        for module, func, request in [('alignment_reporting', 'render_alignment', ordinary),
                                      ('cover_reporting', 'render_cover', self.root / 'cover-input/request.json')]:
            with self.subTest(module=module):
                script = ("from unittest.mock import patch\nfrom mono2micro_eval.cli import main\n"
                          f"with patch('mono2micro_eval.{module}.{func}', side_effect=OSError('renderer control')):\n"
                          "    raise SystemExit(main())")
                packet = self.root / module
                self.command('evaluate', '--manifest', request, '--out', packet, code=1,
                             diagnostic='OSError: renderer control', script=script)
                marker = (packet / 'manifest.json').read_bytes()
                m = json.loads(marker)
                self.assertEqual((m['processing_state'], m['failure_type'], m['failure_detail']),
                                 ('INTERRUPTED', 'OSError', 'renderer control'))
                self.assertNotIn('exit_code', m)
                self.assertFalse((packet / 'report.html').exists())
                self.readers(packet, self.root / (module + '-out'), 'PACKET_NOT_COMPLETED')
                for route in ('report', 'report-wide'):
                    self.command(route, '--results', packet, '--out', packet / 'manifest.json',
                                 code=2, diagnostic='OUTPUT_ALREADY_EXISTS')
                self.assertEqual(marker, (packet / 'manifest.json').read_bytes())

