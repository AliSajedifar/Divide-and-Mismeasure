"""One native-call-state boundary independent of language and cluster results."""
from pathlib import Path
import tempfile
import unittest

from common.io import digest
from run import run_requests
from tests.fixtures import normalized


class CallStates(unittest.TestCase):
    def test_unusable_call_states_preserve_population_and_refuse_leiden(self):
        for state, complete, status, reason in (
            ('invalid', True, 'input_invalid', 'invalid_call_mapping'),
            ('unavailable', False, 'input_unavailable', 'call_channel_unavailable'),
            ('partial', False, 'input_unavailable', 'call_channel_unavailable'),
        ):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                data = normalized()
                data['calls'].update(state=state, scan_complete=complete, edges=[])
                data['input_id'] = digest({k:v for k,v in data.items() if k != 'input_id'})
                org, leiden = run_requests(data, ['ORG-PARENT', 'LEIDEN-CALL'], None, [0], output=directory)
                self.assertEqual(sum(org['cluster_sizes']), 4)
                self.assertEqual((leiden['status'], leiden['reason']), (status, reason))
                self.assertFalse((Path(leiden['path']) / 'partition.json').exists())
