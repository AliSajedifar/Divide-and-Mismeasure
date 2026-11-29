"""Native-cover reference, projection and failure contracts."""
import copy
import csv
import io
import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from mono2micro_eval.cover_engine import evaluate_cover, cover_comparability
from mono2micro_eval.engine import implementation_identity
from mono2micro_eval.contracts import PreflightError
from mono2micro_eval.cover_reporting import matrices

def sha(data): return hashlib.sha256(data).hexdigest()
def dump(path, obj): path.write_text(json.dumps(obj, indent=2), encoding='utf-8')

def fixture(root):
    root.mkdir(parents=True)
    ids=['T0','T1','T2','T3'];oids=['o0','o1','o2','o3']
    operations=[dict(id=o,owner_id=t,name='getA' if i<2 else 'setB',inventory_known=True,signature_known=True,input_atoms=[],output_atoms=['A'] if i<2 else ['B']) for i,(o,t) in enumerate(zip(oids,ids))]
    data=dict(schema_version='mono2micro_project_evidence_v1',source_snapshot_id='fixture:snapshot',inventory_complete=True,unit_policies={'TYPE':{'policy_id':'synthetic_java_v1','semantics':'JAVA_CLASS'}},populations={'TYPE':ids,'EXECUTABLE':oids},operations=operations,executable_owners=dict(zip(oids,ids)),graphs={'EXECUTABLE':dict(available=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[['o0','o1',2],['o1','o2',1],['o2','o3',1]])})
    dump(root/'evidence.json',data)
    assignment={'level':'class','partitions':[{'name':'A','classes':ids[:2]},{'name':'B','classes':ids[2:]}]};dump(root/'assignment.json',assignment)
    rows=[]
    for i,t in enumerate(ids):
        rows.append(dict(subject='fixture',canonical_entity_id=t,definitions_version='fixture1',primary_boundary='businessA' if i<2 else 'businessB',labeling_eligible='true',reference_status='MODEL_ADJUDICATED_REFERENCE_CANDIDATE',secondary_boundaries='NONE',sharing_status='SINGLE_RESPONSIBILITY',source_path='fixture.java',source_sha256=sha(b'fixture'),protocol_version='fixture-only',confidence='fixture-only',ambiguity='fixture-only'))
    buf=io.StringIO(newline='');w=csv.DictWriter(buf,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows);raw=buf.getvalue().encode();(root/'reference.csv').write_bytes(raw)
    (root/'definitions.csv').write_text('subject,version,label_id,vocabulary_kind\nfixture,fixture1,businessA,BOUNDARY\nfixture,fixture1,businessB,BOUNDARY\n',encoding='utf-8')
    selected=[dict(subject=r['subject'],canonical_entity_id=r['canonical_entity_id'],source_csv_record=i+2,source_path=r['source_path'],source_sha256=r['source_sha256'],reference_label=[r['subject'],r['definitions_version'],r['primary_boundary']],protocol_version=r['protocol_version'],reference_status=r['reference_status'],confidence=r['confidence'],ambiguity=r['ambiguity']) for i,r in enumerate(rows)]
    proj=dict(policy_id='ai_single_responsibility_business_v1',source_csv_sha256=sha(raw),records=selected,exclusions=[],selection_counts={'fixture':4},original_records=4,selected_records=4,excluded_records=0,interpretation='Synthetic labels for a bounded execution check; not research data.')
    dump(root/'projection.json',proj)
    run=dict(run_id='valid',subject_id='fixture',method_id='msextractor',native_format_id='msextractor-v1',runtime='FIXTURE',condition='Synthetic',artifacts={'assignment':{'path':'assignment.json'}},binding={'kind':'direct_ids'})
    request=dict(schema_version='mono2micro_eval_request_v1',profile_id='mono2micro_native_cover_v1',campaign_id='bounded-review',projects=[dict(subject_id='fixture',source_snapshot_id='fixture:snapshot',evidence_format='mono2micro_project_evidence_v1',evidence={'path':'evidence.json'})],runs=[run],cover_reference={'csv':{'path':'reference.csv'},'definitions':{'path':'definitions.csv'},'projection':{'path':'projection.json'}})
    dump(root/'request.json',request)
    return request,data

class ProcessReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'input'
        self.request,self.data=fixture(self.root)
        self.counter=0

    def evaluate(self,request=None,data=None):
        self.counter+=1
        dump(self.root/'request.json',request or self.request)
        dump(self.root/'evidence.json',data or self.data)
        out=self.root/f'packet-{self.counter}'
        code=evaluate_cover(self.root/'request.json',out,candidate_scope='all-exported')
        return code,json.loads((out/'manifest.json').read_text()),[json.loads(x) for x in (out/'results.jsonl').read_text().splitlines()]

    def test_fixed_reference_scoring_and_family_dependencies(self):
        _,full,full_rows=self.evaluate()
        assignment=json.loads((self.root/'assignment.json').read_text())
        assignment['partitions'][1]['classes']=['T2']
        dump(self.root/'assignment.json',assignment)
        self.request['runs'][0]['known_omitted_ids']=['T3']
        _,partial,rows=self.evaluate()
        row=next(r for r in rows if r['family']=='Omega');view=partial['views'][row['view_id']]
        self.assertEqual((view['scored_count'],view['assigned_count'],row['support']['n'],row['support']['C']),(4,3,4,6))
        self.assertEqual(partial['populations'][view['scored_population']],['T0','T1','T2','T3'])
        self.assertEqual(view['assignment_scope_status'],'INCOMPLETE')
        self.assertEqual(view['scope_status'],'FULL');self.assertTrue(row['main_table_eligible'])
        matrix,_=matrices(partial,rows)
        self.assertEqual(matrix[0]['Omega__assigned_count'],3)
        self.assertEqual(matrix[0]['Omega__scored_count'],4)
        old={r['family']:r for r in full_rows};cur={r['family']:r for r in rows}
        for f in ('Omega','precision','recall','f1'):
            self.assertEqual(old[f]['comparability_key'],cur[f]['comparability_key'])
            self.assertNotEqual(old[f]['input_fingerprint'],cur[f]['input_fingerprint'])
        self.assertNotEqual(old['SM']['comparability_key'],cur['SM']['comparability_key'])
        # Different observed names change CHD, not reference, graph or signature tasks.
        changed=copy.deepcopy(self.data);changed['operations'][0]['name']='different'
        _,_,changed_rows=self.evaluate(data=changed)
        new={r['family']:r for r in changed_rows}
        for f in ('Omega','SM','CHM','NED'):self.assertEqual(cur[f]['comparability_key'],new[f]['comparability_key'])
        self.assertNotEqual(cur['CHD']['comparability_key'],new['CHD']['comparability_key'])
        from mono2micro_eval.cover_engine import load_cover_source
        from mono2micro_eval.cover_data import load_business_reference
        from mono2micro_eval.artifacts import Artifacts
        ev=load_cover_source(self.request['projects'][0],Artifacts(self.root))
        ref=load_business_reference(self.request['cover_reference'],Artifacts(self.root))
        labels={r['canonical_entity_id']:tuple(r['reference_label']) for r in ref['records']}
        key=lambda f,v,e,l,r:cover_comparability(partial['profile_sha256'],'fixture:snapshot',f,v,e,l,r)
        self.assertEqual(key('Omega',view,ev,labels,ref),cur['Omega']['comparability_key'])
        labels['T3']=labels['T0']
        self.assertNotEqual(key('Omega',view,ev,labels,ref),cur['Omega']['comparability_key'])
        smview=partial['views'][cur['SM']['view_id']]
        ev['operation_graph']=[('o0','o2',3)]
        self.assertNotEqual(key('SM',smview,ev,labels,ref),cur['SM']['comparability_key'])
        ref=copy.deepcopy(ref);ref['policy_id']='different-policy'
        self.assertNotEqual(key('Omega',view,ev,labels,ref),cur['Omega']['comparability_key'])

    def test_all_abstaining_mo2om_cover(self):
        ids=self.data['populations']['TYPE']
        dump(self.root/'axis.json',{t:{} for t in ids})
        dump(self.root/'assignment.json',{'microservices':[[-1] for _ in ids]})
        self.request['runs'][0].update(method_id='mo2om',native_format_id='mo2om-v1',
            artifacts={'assignment':{'path':'assignment.json'},'axis':{'path':'axis.json'}})
        code,packet,rows=self.evaluate()
        self.assertEqual((code,packet['processing_state'],packet['findings']),(3,'COMPLETED',[]))
        self.assertEqual(len(rows),10)
        for row in rows:
            family=row['family']
            if family in ('SM','ICP','IFN','CHD','CHM','NED'):
                reason='EMPTY_MEMBERSHIP_MASS' if family=='NED' else 'NO_ASSIGNED_OPERATIONS'
                self.assertEqual((row['status'],row['value'],row['reason_code']),('UNDEFINED',None,reason))
            else:
                self.assertEqual(row['status'],'VALUE')
                self.assertEqual(row['value'],0)
        from mono2micro_eval.measurement import measure
        from mono2micro_eval.source_entity import COLS
        graph=dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[])
        result=measure(dict(source_ids=ids,operations={},source_graph=graph),
                       dict(membership={t:[] for t in ids},cover=True,method=False))
        self.assertEqual(set(result),set(COLS))
        for r in result.values():
            self.assertEqual((r['status'],r['value'],r['reason_code']),('UNDEFINED',None,'NO_ASSIGNED_ENTITIES'))

    def test_profile_identity_active_and_historical(self):
        _,m,_=self.evaluate()
        self.assertEqual(m['profile_id'],m['implementation']['profile_id'])
        self.assertEqual(m['profile_sha256'],m['implementation']['profile_sha256'])
        self.assertEqual(m['implementation']['active_service_policies']['operation'],'OPERATION_BEARING_SERVICES')
        historical=implementation_identity('mono2micro_static_candidate_v1.2')
        self.assertEqual(historical['profile_sha256'],'f35ed3a7e8091c4bae0811f2faf2e594fa6a41ddaca20734b8aa7ae4c444953e')
        self.assertEqual(historical['active_service_policy'],'INCLUDED_ENTITY_SUPPORTED')
        self.assertIn('report_generation_implementation',m)

    def test_run_and_project_failure_isolation_and_empty_results(self):
        bad=copy.deepcopy(self.request['runs'][0]);bad['run_id']='missing-first';bad['artifacts']['assignment']['path']='absent.json'
        self.request['runs'].insert(0,bad)
        code,m,rows=self.evaluate()
        self.assertEqual(code,3);self.assertEqual(m['processing_state'],'COMPLETED')
        self.assertEqual(m['completion_status'],'COMPLETED_WITH_FINDINGS')
        self.assertEqual(len(rows),10);self.assertTrue(all(r['run_id']=='valid' for r in rows))
        self.assertEqual(len(m['catalog']),1);self.assertTrue(m['findings'])
        self.request['runs']=[bad]
        code,m,rows=self.evaluate();self.assertEqual(code,3);self.assertEqual(rows,[])
        self.request['runs']=[]
        code,m,rows=self.evaluate();self.assertEqual(code,3);self.assertEqual(rows,[])
        self.request['runs']=[copy.deepcopy(bad),dict(bad,run_id='valid',artifacts={'assignment':{'path':'assignment.json'}})]
        self.request['runs'][0]['subject_id']='bad-project'
        p=copy.deepcopy(self.request['projects'][0]);p['subject_id']='bad-project';p['evidence']['path']='absent.json'
        self.request['projects'].insert(0,p)
        code,m,rows=self.evaluate()
        self.assertEqual(code,3);self.assertEqual(len(rows),10)
        self.assertEqual(m['runs'][0]['issue']['reason_code'],'ARTIFACT_NOT_AVAILABLE')

    def test_selection_only_findings_preserve_saved_candidates(self):
        (self.root/'layers.csv').write_text('layer number,T0,T1,T2,T3\nlayer 0,0,1,2,3\nlayer 1,0,0,1,1\n')
        r=self.request['runs'][0]
        r.update(method_id='hierdec',native_format_id='hierdec-v1',artifacts={'assignment':{'path':'layers.csv'}})
        code,m,rows=self.evaluate()
        self.assertEqual(code,3);self.assertEqual(len(rows),20)
        self.assertEqual(len(m['catalog']),2);self.assertFalse(any(c['representative'] for c in m['catalog']))
        self.assertTrue(all(r['value'] is not None for r in rows));self.assertTrue(m['findings'])

    def test_preflight_and_programming_failure_remain_distinct(self):
        bad=copy.deepcopy(self.request);bad['cover_reference']['projection']['path']='absent.json'
        dump(self.root/'request.json',bad)
        out=self.root/'preflight'
        with self.assertRaises(PreflightError):evaluate_cover(self.root/'request.json',out)
        self.assertFalse(out.exists())
        dump(self.root/'request.json',self.request)
        out=self.root/'interrupted'
        with patch('mono2micro_eval.cover_engine.adapters.read',side_effect=RuntimeError('programming-control')):
            with self.assertRaises(RuntimeError):evaluate_cover(self.root/'request.json',out)
        self.assertEqual(json.loads((out/'manifest.json').read_text())['processing_state'],'INTERRUPTED')

    def magnet(self):
        axis=[{'canonical_id':o['id']} for o in self.data['operations']]
        dump(self.root/'axis.json',axis)
        digest=hashlib.sha256((self.root/'axis.json').read_bytes()).hexdigest()
        dump(self.root/'hard.json',{'k':2,'node_axis_sha256':digest,'labels':[0,0,1,1]})
        dump(self.root/'readback.json',{'selected_k':2,'candidates':[{'k':2,'artifact':{'path':'hard.json'}}]})
        (self.root/'selection.csv').write_text('o0,o1\no2,o3\n')
        self.request['runs'][0].update(method_id='magnet',native_format_id='magnet-v1',artifacts={k:{'path':v} for k,v in {'assignment':'selection.csv','axis':'axis.json','readback':'readback.json'}.items()})

    def test_owner_contradiction_is_local_to_consuming_projection(self):
        self.magnet()
        _,_,baseline=self.evaluate()
        self.data['executable_owners']['o0']='T3'
        code,m,rows=self.evaluate();by={r['family']:r for r in rows}
        self.assertEqual(code,3)
        for f in ('SM','ICP','IFN','CHD','CHM'):
            self.assertEqual(by[f]['value'],next(r['value'] for r in baseline if r['family']==f))
        for f in ('NED','Omega','precision','recall','f1'):
            self.assertIsNone(by[f]['value']);self.assertEqual(by[f]['reason_code'],'CONTRADICTORY_OWNER_LINK')
            self.assertEqual(by[f]['assignment_scope_status'],'UNKNOWN')
        self.assertIsNone(m['catalog'][0]['coverage']['assigned_TYPEs'])
        # The same contradiction blocks TYPE-to-operation lifting only.
        self.request['runs'][0].update(method_id='msextractor',native_format_id='msextractor-v1',artifacts={'assignment':{'path':'assignment.json'}})
        _,_,rows=self.evaluate();by={r['family']:r for r in rows}
        self.assertIsNone(by['SM']['value']);self.assertIsNotNone(by['NED']['value']);self.assertIsNotNone(by['Omega']['value'])

    def test_owner_map_partial_shape_and_exact_ids(self):
        self.magnet()
        for owners,reason in [({'o0':'T0'},'OWNER_LINK_NOT_AVAILABLE'),([], 'INVALID_EXECUTABLE_OWNER_MAP'),({'o0':'t0'},'OWNER_AXIS_ID_OUTSIDE_POPULATION'),({'unknown':'T0'},'OWNER_AXIS_ID_OUTSIDE_POPULATION')]:
            with self.subTest(owners=owners):
                self.data['executable_owners']=owners
                _,_,rows=self.evaluate();by={r['family']:r for r in rows}
                self.assertEqual(by['NED']['reason_code'],reason);self.assertIsNotNone(by['SM']['value'])
        self.data.pop('executable_owners')
        _,_,rows=self.evaluate();by={r['family']:r for r in rows}
        self.assertIsNotNone(by['SM']['value']);self.assertEqual(by['NED']['reason_code'],'OWNER_LINK_NOT_AVAILABLE')

    def test_ned_requires_justified_type_policy(self):
        self.data['unit_policies']={}
        _,_,rows=self.evaluate();by={r['family']:r for r in rows}
        self.assertEqual(by['NED']['reason_code'],'UNJUSTIFIED_SIZE_BAND_UNIT')
        self.assertIsNotNone(by['SM']['value']);self.assertIsNotNone(by['Omega']['value'])
