"""Unit-binding and owner guards exercised through the ordinary evaluator."""
import json
from pathlib import Path
import tempfile
import unittest
from mono2micro_eval.engine import evaluate

class CurrentUnitTests(unittest.TestCase):
    def test_declared_nonclass_units_and_independent_owner_errors(self):
        for unit in ('FILE', 'MODULE', 'PHYSICAL_SOURCE'):
            for bad_owner in (False, True):
                with self.subTest(unit=unit,bad_owner=bad_owner), tempfile.TemporaryDirectory() as td:
                    root=Path(td)
                    evidence={'schema_version':'mono2micro_project_evidence_v1','source_snapshot_id':'fixture','populations':{unit:['a','b']},'inventory_complete':True,'operations':[{'id':'o','owner_id':'missing' if bad_owner else 'a','name':'getUser','inventory_known':True,'signature_known':False}], 'graphs':{unit:{'available':True,'count_mode':'CALLSITE_TARGET_ENTITY','positive_pairs':[['a','b',1]]}}}
                    (root/'evidence.json').write_text(json.dumps(evidence))
                    (root/'axis.json').write_text(json.dumps({'unit_kind':unit}))
                    (root/'native.json').write_text(json.dumps({'level':'class','partitions':[{'name':'0','classes':['a']},{'name':'1','classes':['b']}]}))
                    request={'schema_version':'mono2micro_eval_request_v1','profile_id':'mono2micro_static_candidate_v1.3','projects':[{'subject_id':'current','source_snapshot_id':'fixture','evidence_format':'mono2micro_project_evidence_v1','evidence':'evidence.json'}],'runs':[{'run_id':'saved','subject_id':'current','method_id':'msextractor','native_format_id':'msextractor-v1','native_unit':unit,'native_unit_evidence':'axis.json','artifacts':{'assignment':'native.json'}}]}
                    (root/'request.json').write_text(json.dumps(request))
                    self.assertEqual(evaluate(root/'request.json',root/'packet'),3 if bad_owner else 0)
                    rows={r['family']:r for r in map(json.loads,(root/'packet/results.jsonl').read_text().splitlines())}
                    self.assertEqual(rows['SM']['value'],-.5)
                    self.assertEqual(rows['IFN']['value'],.5)
                    self.assertEqual(rows['NED']['reason_code'],'UNJUSTIFIED_SIZE_BAND_UNIT')
                    self.assertEqual(rows['CHD']['status'],'INVALID' if bad_owner else 'VALUE')
                    if bad_owner:self.assertEqual(rows['CHD']['reason_code'],'INVALID_OPERATION_OWNER')
                    else:self.assertEqual(rows['CHD']['value'],1)

    def test_unit_contradiction_prevents_relabeling(self):
        from mono2micro_eval import adapters
        from mono2micro_eval.contracts import InputError
        class Store:
            def json(self, ref):
                return {'level':'class','partitions':[{'name':'0','classes':['a']}]} if ref=='native' else {'unit_kind':'MODULE'}
        run={'method_id':'msextractor','native_format_id':'msextractor-v1','native_unit':'FILE','native_unit_evidence':'axis','artifacts':{'assignment':'native'}}
        with self.assertRaises(InputError) as caught:adapters.read(run,Store())
        self.assertEqual(caught.exception.reason,'NATIVE_UNIT_CONTRADICTION')

if __name__=='__main__':unittest.main()
