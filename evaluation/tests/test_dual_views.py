"""Campaign policy conformance through saved-input production scoring."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np

from mono2micro_eval.engine import evaluate
from mono2micro_eval.dual_views import POLICY, relative_ned, mo2om_conditions, projected_source
from mono2micro_eval.contracts import InputError
from mono2micro_eval.signature_intake import python_signature, explicit_js_signature
from mono2micro_eval.reporting import report_only
from mono2micro_eval.wide import export_wide


def save(root,name,value):
    path=root/name;path.write_text(json.dumps(value),encoding='utf-8');return name


class DualViewTests(unittest.TestCase):
    def fixture(self,root,sizes=(3,1),unit='TYPE'):
        ids=[f'e{i}' for i in range(sum(sizes))]; groups=[];start=0
        for i,n in enumerate(sizes):groups.append({'name':str(i),'classes':ids[start:start+n]});start+=n
        ops=[dict(id=f'o{i}',owner_id=e,name='getItem',inventory_known=True,signature_known=True,input_atoms=[],output_atoms=[]) for i,e in enumerate(ids)]
        ev=dict(schema_version='mono2micro_project_evidence_v1',source_snapshot_id='fixture',populations={unit:ids,'OPERATION':[o['id'] for o in ops]},
            inventory_complete=True,operations=ops,unit_policies={unit:{'policy_id':'fixture-java','semantics':'JAVA_CLASS'}} if unit=='TYPE' else {},
            graphs={unit:dict(available=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[[ids[0],ids[-1],1]] if ids else []),
                    'OPERATION':dict(available=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[['o0','o1',1],['o1','o2',1],['o0','o3',1]] if len(ids)==4 else [])})
        save(root,'evidence.json',ev);save(root,'axis.json',{'unit_kind':unit})
        save(root,'assignment.json',{'level':'class','partitions':groups})
        req=dict(schema_version='mono2micro_eval_request_v1',profile_id='mono2micro_static_candidate_v1.3',study_policy_id=POLICY,candidate_scope='representative',
            projects=[dict(subject_id='p',source_snapshot_id='fixture',evidence_format='mono2micro_project_evidence_v1',evidence='evidence.json',source_unit=unit)],
            runs=[dict(run_id='saved',subject_id='p',method_id='msextractor',native_format_id='msextractor-v1',native_unit=unit,native_unit_evidence='axis.json',
                       artifacts={'assignment':'assignment.json'})])
        return req,ev

    def execute(self,root,req,ev):
        save(root,'request.json',req);save(root,'evidence.json',ev)
        code=evaluate(root/'request.json',root/'packet')
        manifest=json.loads((root/'packet/manifest.json').read_bytes())
        rows=[json.loads(line) for line in (root/'packet/results.jsonl').read_text().splitlines()]
        return code,manifest,rows

    def test_relative_fixture_sizes_production(self):
        cases=[([5,5,5,15],.5),([2,8,10,20],.55),([5,15],0),([4,16],1),([1000],0),([1,1,1,1],0),([10,10,10,30],.5),([6,6,6,100],1)]
        for sizes,value in cases:
            with self.subTest(sizes=sizes),tempfile.TemporaryDirectory() as td:
                root=Path(td);req,ev=self.fixture(root,sizes);code,m,rows=self.execute(root,req,ev)
                r=next(r for r in rows if r['family']=='NED-R');self.assertEqual(r['value'],value)
                self.assertEqual(r['support']['N'],sum(sizes));self.assertEqual(r['support']['K'],len(sizes))
                self.assertEqual(code,0)
                if len(sizes)==1:self.assertIn('SINGLE_SERVICE_PARTITION',r['evidence_flags'])
                if all(n==1 for n in sizes):self.assertIn('ALL_SINGLETON_PARTITION',r['evidence_flags'])
                if sizes==[6,6,6,100]:self.assertEqual(next(r for r in rows if r['family']=='NED-classic')['value'],100/118)
        self.assertEqual(relative_ned([])['reason_code'],'NO_ASSIGNED_ENTITIES')
        for sizes in ([1,0],[True,3],[-1,2],[1.0,2]):self.assertEqual(relative_ned(sizes)['status'],'INVALID')

    def test_panel_isolation_typed_and_reference_disabled(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=self.fixture(root)
            # Three operations have owner A; the fourth has owner B.
            for i in (0,1,2):ev['operations'][i]['owner_id']='e0'
            ev['operations'][1]['signature_known']=False
            code,m,rows=self.execute(root,req,ev)
            values={r['family']:r for r in rows}
            self.assertEqual(values['ICP']['value'],1)
            self.assertAlmostEqual(values['ICP_method']['value'],1/3)
            self.assertEqual(values['CHM']['status'],'UNAVAILABLE')
            self.assertEqual(values['CHM_fixed_typed']['value'],1)
            self.assertEqual(m['typed_scopes']['p']['included_ids'],['o0','o2','o3'])
            self.assertNotIn('ARI',values);self.assertNotIn('PairPRF',values)
            self.assertFalse(m['reference_request']['requested'])
            self.assertEqual(values['CHD']['support']['operation_count'],4)
            with patch('mono2micro_eval.engine.evidence.load',side_effect=AssertionError('No raw reread')):
                report_only(root/'packet',root/'report.html')
            self.assertEqual((root/'report.html').read_bytes(),(root/'packet/report.html').read_bytes())
            export_wide(root/'packet', root/'wide')
            for name in ('PANEL_RESULTS.csv', 'report.html'):
                self.assertEqual((root/'wide'/name).read_bytes(), (root/'packet'/name).read_bytes())
            self.assertNotEqual(values['ICP']['comparability_key'],values['ICP_method']['comparability_key'])

    def test_nonjava_no_classic_and_empty_typed_not_perfect(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=self.fixture(root,unit='FILE')
            for op in ev['operations']:op['signature_known']=False
            _,m,rows=self.execute(root,req,ev)
            self.assertNotIn('NED-classic',{r['family'] for r in rows})
            r=next(r for r in rows if r['family']=='CHM_fixed_typed')
            self.assertIsNone(r['value']);self.assertEqual(r['reason_code'],'NO_ELIGIBLE_TYPED_OPERATIONS')
            self.assertFalse(m['typed_scopes']['p']['activated'])

    def test_mo2om_safe_capture_and_hard_from_same_parent(self):
        matrix=np.array([[.6,.3,.1],[.19,.18,.17],[0,0,0],[.2,.2,.1]],dtype=np.float32)
        native=[[0,1],[-1],[-1],[0,1]]; original=matrix.tobytes()
        hard,desc=mo2om_conditions(matrix,.2,[0,1,2],native)
        self.assertEqual(hard,[0,0,0,0]);self.assertEqual(desc['exact_max_ties'],2);self.assertEqual(desc['all_zero_rows'],1)
        self.assertEqual(matrix.tobytes(),original)
        for broken in (matrix.astype(int),np.array([[float('nan'),0,0]],dtype=float)):
            with self.assertRaises(InputError):mo2om_conditions(broken,.2,[0,1,2],native)
        with self.assertRaises(InputError):mo2om_conditions(matrix,.2,[1,0,2],native)
        with self.assertRaises(InputError):mo2om_conditions(matrix,.2,[0,1,2],[[0]]*4)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=self.fixture(root)
            assignment={'microservices':native};save(root,'assignment.json',assignment);save(root,'order.json',{f'e{i}':{} for i in range(4)})
            np.save(root/'matrix.npy',matrix,allow_pickle=False);raw=(root/'matrix.npy').read_bytes()
            save(root,'settings.json',dict(alpha=.8,tau=.2,K=3));save(root,'producer.json',{'fixture':'pre-threshold copy'})
            capture=dict(schema='soft-memberships-v1',class_order=[f'e{i}' for i in range(4)],requested_alpha=.8,requested_threshold=.2,requested_k=3,
                records=[dict(alpha=.8,threshold=.2,k=3,arrays={'combined':dict(shape=[4,3],dtype=matrix.dtype.str,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))},
                    thresholded_memberships=native,primary_result={'sha256':hashlib.sha256((root/'assignment.json').read_bytes()).hexdigest()})])
            capture['class_order_sha256']=hashlib.sha256((json.dumps(capture['class_order'],separators=(',',':'))+'\n').encode()).hexdigest()
            save(root,'capture.json',capture)
            req['runs'][0].update(method_id='mo2om',native_format_id='mo2om-v1',artifacts={'assignment':'assignment.json','axis':'order.json'},
                dual_view=dict(capture='capture.json',settings='settings.json',matrix={'path':'matrix.npy'},capture_stage='COMBINED_PRE_THRESHOLD_COPY',producer_sources=['producer.json']))
            _,m,rows=self.execute(root,req,ev)
            self.assertEqual(m['native_overlap']['saved']['hard_occupied_K'],1)
            self.assertEqual(next(r for r in rows if r['family']=='NED-R')['value'],0)
            self.assertTrue(all(r['condition']=='hard_argmax' for r in rows));self.assertTrue(all(r['candidate_id']=='native' for r in rows))
            self.assertEqual((root/'matrix.npy').read_bytes(),raw)

    def test_magnet_plurality_zero_vote_and_independent_operations(self):
        for incomplete in (False,True):
            with self.subTest(incomplete=incomplete),tempfile.TemporaryDirectory() as td:
                root=Path(td);req,ev=self.fixture(root)
                ev['populations']['TYPE']=['A','B','C','D']
                owners={'o0':'A','o1':'A','o2':'B','o3':'B','x':'C','y':'C','z':'D'}
                for op in ev['operations']:op['owner_id']=owners[op['id']]
                ev['populations']['EXECUTABLE']=list(owners);ev['executable_owners']=owners
                ev['graphs']['TYPE']['positive_pairs']=[['A','B',1]]
                labels=[0,1,0,0,1,1,1];axis=[{'canonical_id':k} for k in owners]
                if incomplete:axis=axis[:-1];labels=labels[:-1]
                save(root,'nodes.json',axis);sha=hashlib.sha256((root/'nodes.json').read_bytes()).hexdigest()
                save(root,'hard.json',dict(k=3,node_axis_sha256=sha,labels=labels))
                save(root,'readback.json',dict(selected_k=3,candidates=[dict(k=3,artifact='hard.json')]))
                groups=default_groups(axis,labels);(root/'selected.csv').write_text('\n'.join(','.join(v) for v in groups),encoding='utf-8')
                req['runs'][0]=dict(run_id='saved',subject_id='p',method_id='magnet',native_format_id='magnet-v1',
                    artifacts={'assignment':'selected.csv','axis':'nodes.json','readback':'readback.json'},known_omitted_ids=['z'] if incomplete else [])
                _,m,rows=self.execute(root,req,ev)
                desc=m['projections']['saved'];self.assertEqual(desc['ties'],1)
                self.assertEqual(desc['moved_voting_operations'],1)
                self.assertEqual(desc['zero_vote_cases']['UNANIMOUS_NONVOTING_CHILD_OWNER'],1 if incomplete else 2)
                self.assertEqual(desc['unresolved_owner_ids'],['D'] if incomplete else [])
                self.assertEqual(next(r for r in rows if r['family']=='ICP_method')['status'],'VALUE')
                self.assertEqual(next(r for r in rows if r['family']=='NED-R' and r['scope_policy']=='full')['status'],'UNAVAILABLE' if incomplete else 'VALUE')
                self.assertTrue(all(r['candidate_id']=='k-3' for r in rows))

    def test_explicit_signature_intake(self):
        r=python_signature('def f(x: list[str]) -> None:\n    inferred = 1','f',['x'])
        self.assertTrue(r['signature_known']);self.assertEqual(r['input_atoms'],['list[str]','x']);self.assertEqual(r['output_atoms'],[])
        self.assertFalse(python_signature('def f(x):\n    return 1','f',['x'])['signature_known'])
        self.assertIn('signature_error',python_signature('def g(x: int) -> int:\n pass','f',['x']))
        d=dict(entity_id='c',implicit=False,parameter_ids=[],executable_kind='CONSTRUCTOR')
        self.assertTrue(explicit_js_signature(d,{})['signature_known'])
        d['executable_kind']='FUNCTION';self.assertFalse(explicit_js_signature(d,{})['signature_known'])

    def test_partial_denominator_and_no_operation_upsampling(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=self.fixture(root)
            ev['graphs'].pop('OPERATION')
            save(root,'assignment.json',{'level':'class','partitions':[{'name':'0','classes':['e0','e1','e2']}]})
            req['runs'][0]['known_omitted_ids']=['e3']
            _,_,rows=self.execute(root,req,ev)
            full=next(r for r in rows if r['family']=='NED-R' and r['scope_policy']=='full')
            partial=next(r for r in rows if r['family']=='NED-R' and r['scope_policy']=='assigned_only_v1')
            self.assertIsNone(full['value']);self.assertEqual(partial['support']['N'],3)
            self.assertEqual(partial['scope_status'],'PARTIAL');self.assertFalse(partial['main_table_eligible'])
            self.assertEqual(next(r for r in rows if r['family']=='ICP_method')['reason_code'],'INCOMPLETE_HARD_ASSIGNMENT')
            self.assertTrue(any(r['family']=='ICP' and r['status']=='UNDEFINED' for r in rows))

    def test_invalid_binding_precedes_missing_graph(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=self.fixture(root)
            ev['graphs']={}
            save(root,'assignment.json',{'level':'class','partitions':[{'name':'0','classes':['e0','e1','e2','e3','unknown']}]})
            code,_,rows=self.execute(root,req,ev)
            self.assertEqual(code,3)
            self.assertTrue(all(r['status']=='INVALID' for r in rows if r['family'] in ('SM','ICP','IFN','NED-R')))

    def test_missing_zero_operation_source_stays_partial(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=self.fixture(root)
            ev['operations']=[o for o in ev['operations'] if o['id']!='o3']
            ev['populations']['OPERATION']=['o0','o1','o2']
            ev['graphs']['OPERATION']['positive_pairs']=[['o0','o1',1]]
            save(root,'assignment.json',{'level':'class','partitions':[{'name':'0','classes':['e0','e1']},{'name':'1','classes':['e2']}]})
            req['runs'][0]['known_omitted_ids']=['e3']
            _,_,rows=self.execute(root,req,ev)
            for family in ('CHD','CHM'):
                full=next(r for r in rows if r['family']==family and r['scope_policy']=='full')
                self.assertEqual(full['reason_code'],'INCOMPLETE_SOURCE_PARTITION');self.assertFalse(full['main_table_eligible'])
                self.assertTrue(any(r['family']==family and r['scope_policy']=='assigned_only_v1' and r['status']=='VALUE' for r in rows))
            self.assertEqual(next(r for r in rows if r['family']=='ICP_method')['status'],'VALUE')


def default_groups(axis,labels):
    groups={}
    for row,label in zip(axis,labels):groups.setdefault(label,[]).append(row['canonical_id'])
    return list(groups.values())
