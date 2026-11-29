import unittest
from mono2micro_eval.contracts import InputError
from mono2micro_eval.artifacts import strict_json
from mono2micro_eval.evidence import signature, normalize_calls
from mono2micro_eval.views import build, comparability

class EvidenceTests(unittest.TestCase):
    def test_archive_manifest_shapes_alias_and_corrupt_digest(self):
        import tempfile,json,zipfile
        from pathlib import Path
        from mono2micro_eval.artifacts import Artifacts
        from mono2micro_eval.contracts import digest
        payload=b'{"x":1}'
        manifests=[{'payloads':[{'path':'physical.json','sha256':digest(payload),'bytes':len(payload)}],'logical_files':[{'name':'logical.json','payload':'physical.json','sha256':digest(payload),'bytes':len(payload)}]},
                   {'payloads':{'physical.json':{'sha256':digest(payload),'bytes':len(payload)}},'logical_files':[{'name':'logical.json','payload':'physical.json','sha256':digest(payload),'bytes':len(payload)}]},
                   [{'logical':'logical.json','payload':'physical.json','sha256':digest(payload),'bytes':len(payload)}]]
        with tempfile.TemporaryDirectory() as tmp:
            for i,m in enumerate(manifests):
                path=Path(tmp)/f'{i}.zip'
                with zipfile.ZipFile(path,'w') as z:z.writestr('MANIFEST.json',json.dumps(m));z.writestr('physical.json',payload)
                store=Artifacts(tmp);self.assertEqual(store.json({'path':str(path),'member':'logical.json'}),{'x':1})
                with self.assertRaises(InputError):store.read({'path':str(path),'member':'logical.json','sha256':'0'*64})

    def test_strict_legacy_metadata_exception(self):
        obj,warnings=strict_json('{"primary_cells":[{"effective_overlay_id":NaN}]}',True)
        self.assertIsNone(obj['primary_cells'][0]['effective_overlay_id']);self.assertEqual(len(warnings),1)
        for raw in ('{"n":NaN}','{"primary_cells":[{"count":NaN}]}','{"x":Infinity}','{"x":1,"x":2}','{"x":1e999}'):
            with self.assertRaises(InputError):strict_json(raw,True)

    def test_formal_body_spans_and_abstract_declaration(self):
        sp=lambda a,b,f='f':{'file_id':f,'start_utf8_byte':a,'end_utf8_byte':b}
        op={'executable_kind':'METHOD','declaration_span':sp(0,100),'body_span':sp(30,100),'source_parameter_types':['List<X>']}
        formal={'name':'items','declared_type_syntax':'List<X>','declaration_span':sp(5,15)}
        nested={'name':'x','declared_type_syntax':'X','declaration_span':sp(40,45)}
        r=signature(op,[nested,formal],{'return_type_syntax':'void'},True)
        self.assertTrue(r['signature_known']);self.assertEqual(r['input_atoms'],['List<X>','items']);self.assertEqual(r['excluded_body_parameters'],1)
        self.assertTrue(signature(dict(op,body_span=None),[formal],{'return_type_syntax':'Result'},True)['signature_known'])
        for broken in (dict(formal,declaration_span=sp(5,15,'other')),dict(formal,declaration_span=sp(40,5)),dict(formal,declared_type_syntax='Other')):
            self.assertFalse(signature(op,[broken],{'return_type_syntax':'void'},True)['signature_known'])

    def test_call_identity_before_deduplication(self):
        target={'reference_kind':'LOCAL','stable_id':'e2'}
        def rel(sid):return {'kind':'INVOKES_DECLARED','source_id':'e1','site_id':sid,'target_reference':target,'declared_target':{'status':'RESOLVED_LOCAL'},'evidence_channel':'JAVA_DECLARED_TARGET'}
        def site(sid):return {'id':sid,'caller_id':'e1','kind':'METHOD_CALL','declared_target':{'status':'RESOLVED_LOCAL','target':target}}
        d={'relations':[rel('s1'),rel('s2'),rel('s1')],'invocation_sites':[site('s1'),site('s2')]}
        units={'TYPE':{'T1','T2'},'EXECUTABLE':{'e1','e2'}};ex={'e1':{'owner_type_id':'T1'},'e2':{'owner_type_id':'T2'}}
        graphs,_,dup=normalize_calls(d,units,ex)
        self.assertEqual(graphs['TYPE'],[('T1','T2',2)]);self.assertEqual(dup,1)
        unknown={'reference_kind':'UNRESOLVED','descriptor':'ExternalMissing()'}
        d['relations'].append(dict(rel('s3'),target_reference=unknown,declared_target={'status':'UNRESOLVED','descriptor':'ExternalMissing()'}))
        d['invocation_sites'].append(dict(site('s3'),declared_target={'status':'UNRESOLVED','descriptor':'ExternalMissing()'}))
        self.assertEqual(normalize_calls(d,units,ex)[1]['UNRESOLVED'],1)
        d['relations'][2]=dict(rel('s1'),source_id='e2')
        with self.assertRaises(InputError):normalize_calls(d,units,ex)

    def test_metric_specific_coverage_zero_operation_service(self):
        bound={'unit':'EXECUTABLE','base':{'o1','o2','implicit1','missing-implicit'},'membership':{'o1':'a','o2':'a','implicit1':'empty'},'known_omitted':{'missing-implicit'},'unassigned':set(),'unaccounted':set(),'issues':[]}
        ev={'operations':{'o1':{'owner_id':'T'},'o2':{'owner_id':'T'}},'inventory_complete':True}
        vs=build(bound,ev);entity=next(v for v in vs if v['panel']=='entity' and v['policy']=='full');op=next(v for v in vs if v['panel']=='operation')
        self.assertEqual(entity['blocked']['reason_code'],'INCOMPLETE_HARD_ASSIGNMENT');self.assertIsNone(op['blocked']);self.assertEqual(op['scope_status'],'FULL');self.assertIn('empty',op['active'])
        p={'source_snapshot_id':'snap','evidence':{'path':'x'}}
        changed=dict(op,active={'renamed'},sizes={'renamed':2})
        self.assertEqual(comparability(p,ev,op,'CHD'),comparability(p,ev,changed,'CHD'))

if __name__=='__main__':unittest.main()
