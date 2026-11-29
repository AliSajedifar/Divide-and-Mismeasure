import unittest
import tempfile
from pathlib import Path
from evaluation.f03_cache import save_score, load_score, receipt_path
from evaluation.final_contract import IDS, KEYS
from evaluation.final_vendor.contracts import InputError


class Final5Tests(unittest.TestCase):
    def test_f04_receipt_hash_before_decode_and_strict_json(self):
        identity=dict(candidate_id='synthetic',evidence_id='synthetic',evaluator_id='synthetic')
        owner = {'one': '0'}
        measurements = {k: dict(value=None, status='UNDEFINED', metric_id=IDS[k], evidence_flags=[],
                                support=dict(K=1, size_vector=[1], unit_population_count=1)) for k in KEYS}
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'detail.json';save_score(p,identity,owner,measurements)
            actual,_=load_score(p,identity,owner,None);self.assertEqual(actual,measurements)
            p.write_bytes(b'not json')
            with self.assertRaisesRegex(InputError,'METRIC_CACHE_HASH_MISMATCH'):load_score(p,identity,owner,None)
            q=Path(tmp)/'strict.json'
            with self.assertRaises(ValueError):save_score(q,identity,owner,{k:float('nan') for k in KEYS})
            self.assertFalse(q.exists());self.assertFalse(receipt_path(q).exists())
            no_receipt=Path(tmp)/'orphan.json';no_receipt.write_text('{}')
            with self.assertRaisesRegex(InputError,'MISSING_METRIC_PROOF'):load_score(no_receipt,identity,owner,None)
