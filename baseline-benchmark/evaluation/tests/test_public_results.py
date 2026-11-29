"""Exercise saved-result relationships with newly produced, disposable evidence."""
import contextlib
import csv
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from common.io import ROOT, write_json
from evaluation.f03_cache import save_score
from evaluation.final5_report import audit
from evaluation.final_io import Bindings, lines, read
from evaluation.final_vendor.contracts import InputError
from scripts.prepare_python_example import prepare
from scripts.report_example import report
from scripts.run_example import run
from tests.fixtures import helper_config


class PublicResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.work = Path(temporary.name)
        cls.prepared = cls.work / 'prepared'
        helper = Path(shutil.which(helper_config()['python_lexical']))
        with contextlib.redirect_stdout(io.StringIO()):
            prepare(ROOT / 'examples/parcel/package', 'parcel', helper, cls.prepared)
            run(cls.prepared, cls.work / 'single')
        cls.index = cls.work / 'single/results.json'

    def test_receipted_malformed_scores_at_both_entry_points(self):
        for defect, reason in [('definition', 'METRIC_DEFINITION_MISMATCH'),
                               ('missing', 'METRIC_CACHE_KEYS_MISMATCH'),
                               ('axis', 'METRIC_SUPPORT_AXIS_MISMATCH'),
                               ('candidate', 'METRIC_DETAIL_IDENTITY_PATH')]:
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp)
                index = read(self.index)
                entry = index['candidates'][1]
                detail = Path(entry['detail']['path'])
                score = read(detail)
                if defect == 'candidate':
                    entry['detail'] = index['candidates'][0]['detail']
                else:
                    measurements = score['measurements']
                    if defect == 'definition':
                        measurements['SM']['metric_id'] = measurements['IFN']['metric_id']
                    elif defect == 'axis':
                        measurements['SM']['support']['unit_population_count'] += 1
                    else:
                        del measurements['SM']
                    entry['detail'] = save_score(dest / detail.name, score['identity'],
                                                 score['membership'], measurements)
                index_path = dest / 'results.json'
                write_json(index_path, index)
                commands = [[sys.executable, '-I', '-B', ROOT / 'scripts/report_example.py'],
                            [sys.executable, '-E', '-s', '-B', '-m', 'evaluation.run']]
                for number, cmd in enumerate(commands):
                    output = dest / f'report-{number}.csv'
                    attempt = subprocess.run([*cmd, '--results', index_path, '--output', output],
                                             cwd=ROOT, capture_output=True, text=True)
                    self.assertNotEqual(attempt.returncode, 0)
                    self.assertIn(reason, attempt.stderr)
                    self.assertFalse(output.exists())

    def test_request_parameters_match_bound_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            index = read(self.index)
            entry = index['candidates'][1]
            native = read(entry['run']['path'])
            native['parameters']['seed'] = 3
            native['seed'] = 3
            write_json(dest / 'run.json', native)
            entry.update(run_record=native, run=Bindings().ref(dest / 'run.json'))
            write_json(dest / 'results.json', index)
            with self.assertRaisesRegex(ValueError, 'REQUEST_PARAMETER_BINDING'):
                report(dest / 'results.json', dest / 'report.csv')
            self.assertFalse((dest / 'report.csv').exists())

    def test_csv_publication_is_exclusive_and_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'report.csv'
            with patch.object(csv.DictWriter, 'writerows', side_effect=OSError('interrupted')):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    report(self.index, output)
            self.assertFalse(output.exists())
            report(self.index, output)
            original = output.read_bytes()
            with self.assertRaises(FileExistsError):
                report(self.index, output)
            index = read(self.index)
            index['conditioning']['sizes'] = [3]
            write_json(Path(tmp) / 'invalid.json', index)
            with self.assertRaisesRegex(ValueError, 'ORG_DONOR_BINDING'):
                report(Path(tmp) / 'invalid.json', output)
            self.assertEqual(output.read_bytes(), original)

    def test_repeated_rows_counts_and_parent_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            series = Path(tmp) / 'series'
            subprocess.run([sys.executable, '-E', '-s', '-B', '-m', 'evaluation.final5_run',
                            '--prepared', self.prepared, '--output', series, '--campaign', 'parcel-test'],
                           cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            binding = read(series / 'source_binding.json')
            context = dict(context_id='Independent/python/parcel', cohort='Independent', language='python',
                           project='parcel', input=binding['input'], evidence=binding['evidence'],
                           final_binding=Bindings().ref(series / 'source_binding.json'))
            jobs = lines(series / 'OUTPUT_INDEX.jsonl')
            history = lines(series / 'ATTEMPT_HISTORY.jsonl')
            for defect, reason in [('candidate', 'RESULT_JOB_ASSOCIATION'), ('support', 'RESULT_SUPPORT_MISMATCH'),
                                   ('missing', 'MISSING_SEVEN_METRIC_POSITION'), ('duplicate', 'DUPLICATE_METRIC_POSITION'),
                                   ('total', 'REQUEST_TOTAL_MISMATCH'), ('parent', 'PARENT_ID_MISMATCH')]:
                with self.subTest(defect=defect), tempfile.TemporaryDirectory() as fresh:
                    dest = Path(fresh)
                    for name in ['EVALUATOR_ORIGIN.json', 'LOADED_LOCAL_MODULES.json', 'PREPARATION.json']:
                        shutil.copyfile(series / name, dest / name)
                    for job in jobs:
                        receipt = Path('jobs') / job['job_id'] / 'completed.json'
                        (dest / receipt).parent.mkdir(parents=True)
                        shutil.copyfile(series / receipt, dest / receipt)
                    plan = read(series / 'plan.json')
                    requests = lines(series / 'REQUEST_INDEX.jsonl')
                    rows = lines(series / 'SEVEN_METRIC_ROWS.jsonl')
                    if defect == 'candidate':
                        rows[0]['candidate_id'] = jobs[1]['candidate_id']
                    elif defect == 'support':
                        rows[0]['evidence_flags'].append('spurious')
                    elif defect == 'missing':
                        rows.pop()
                    elif defect == 'duplicate':
                        rows.append(dict(rows[0], result_id='extra'))
                    elif defect == 'total':
                        plan['logical_slot_count'] += 1
                    else:
                        next(s for s in requests if s['source_slot'])['parent_candidate_id'] = 'wrong'
                    with self.assertRaisesRegex(InputError, reason):
                        audit(plan, [context], [], jobs, requests, rows, history, dest)
                    self.assertFalse((dest / 'FINAL_VALIDATION.json').exists())
                    self.assertFalse((dest / 'EXECUTION_ACCOUNTING.json').exists())
