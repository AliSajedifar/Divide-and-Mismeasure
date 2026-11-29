import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from common.io import digest
from run import run_requests
from tests.fixtures import normalized


def identify(data):
    data['input_id']=digest({k:v for k,v in data.items() if k!='input_id'})
    return data


class Runner(unittest.TestCase):
    def test_unavailable_channels_do_not_discard_population(self):
        d=normalized()
        d['calls'].update(state='unavailable',edges=[],reason_codes=['claimed local target absent'])
        d['entities'][0]['lexical'].update(state='unavailable',tokens=None)
        identify(d)
        with tempfile.TemporaryDirectory() as temp:
            results=run_requests(d,['ORG-PARENT','LEIDEN-CALL','TFIDF-KM-ID','RAND-BAL-K'],[2],[0],output=temp)
            self.assertEqual([r['status'] for r in results],['success','input_unavailable','input_unavailable','success'])
            self.assertFalse((Path(results[1]['path'])/'partition.json').exists())
            self.assertFalse((Path(results[2]['path'])/'partition.json').exists())

    def test_dependency_isolation_and_invalid_request_record(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch('run.versions',side_effect=lambda names:{n:None for n in names}):
                results=run_requests(normalized(),['ORG-PARENT','LEIDEN-CALL'],None,[0],output=temp)
            self.assertEqual([r['status'] for r in results],['success','dependency_unavailable'])
            self.assertFalse((Path(results[1]['path'])/'partition.json').exists())
        with tempfile.TemporaryDirectory() as temp:
            r=run_requests(normalized(),['RAND-BAL-K'],[True],[0],output=temp)[0]
            self.assertEqual(r['status'],'invalid_configuration')

    def test_one_tfidf_fit_for_multiple_requests_and_identity_stability(self):
        from tfidf_km_id.run import fit_text
        from common.io import code_identity
        code=code_identity()
        with tempfile.TemporaryDirectory() as temp:
            with patch('tfidf_km_id.run.fit_text',wraps=fit_text) as fit:
                result=run_requests(normalized(),['TFIDF-KM-ID'],[1,2],[0],output=temp)
            self.assertEqual(fit.call_count,1)
            self.assertTrue(all(r['status']=='success' for r in result))
            self.assertEqual(code_identity(),code)
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            a=run_requests(normalized(),['ORG-PARENT'],None,None,output=first)[0]
            b=run_requests(normalized(),['ORG-PARENT'],None,None,output=second)[0]
            self.assertEqual(a['request_id'],b['request_id'])
            self.assertEqual(a['candidate_id'],b['candidate_id'])
