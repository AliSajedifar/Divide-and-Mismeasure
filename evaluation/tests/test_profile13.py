"""Focused profile-1.3 arithmetic and raw adapter/view regression checks."""
import copy
import json
import math
from pathlib import Path
import tempfile
import unittest
from mono2micro_eval.engine import evaluate, read_request
from mono2micro_eval.contracts import digest, InputError
from mono2micro_eval.metrics.structural import structural
from mono2micro_eval.metrics.cohesion import cohesion
from mono2micro_eval.metrics.reference import reference
from mono2micro_eval.metrics.size import ned
from mono2micro_eval.alignment_reporting import COLUMNS, matrix_records, render_alignment
from mono2micro_eval import views
from tests import test_cli_reporting as integration_helpers

class Profile13Tests(unittest.TestCase):
    def test_owner_contradiction_cannot_escape_through_partial_diagnostics(self):
        for partial, conflict in ((False, True), (True, True), (True, False)):
            with self.subTest(partial=partial, conflict=conflict), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp); request,path=integration_helpers.IntegrationTests().request(root)
                data=json.loads(Path(request['projects'][0]['evidence']['path']).read_bytes())
                data['executable_owners']={o['id']:o['owner_id'] for o in data['operations']}
                if conflict: data['executable_owners']['op:a']='tree:B'
                assignment=json.loads(Path(request['runs'][0]['artifacts']['assignment']['path']).read_bytes())
                if partial:
                    assignment['partitions'][1]['classes'].remove('tree:D')
                    request['runs'][0]['known_omitted_ids']=['tree:D']
                (root/'evidence.json').write_text(json.dumps(data),encoding='utf-8')
                (root/'assignment.json').write_text(json.dumps(assignment),encoding='utf-8')
                request['projects'][0]['evidence']={'path':'evidence.json'}
                request['runs'][0]['artifacts']['assignment']={'path':'assignment.json'}
                path.write_text(json.dumps(request),encoding='utf-8'); out=root/'packet'
                self.assertEqual(evaluate(path,out),3 if conflict else 0)
                packet=json.loads((out/'manifest.json').read_bytes())
                rows=integration_helpers.IntegrationTests().rows(out)
                for row in rows:
                    view=packet['views'][row['view_id']]
                    if row['family'] in ('CHD','CHM'):
                        if conflict:
                            self.assertEqual(view['policy'],'full')
                            self.assertEqual(row['reason_code'],'CONTRADICTORY_OWNER_LINK')
                            self.assertEqual(row['status'],'INVALID'); self.assertIsNone(row['value'])
                            self.assertIsNone(row['raw_value']); self.assertEqual(view['scored_count'],0)
                            self.assertFalse(row['main_table_eligible']); self.assertFalse(row['summary_eligible'])
                        elif view['policy']=='assigned_only_v1':
                            self.assertEqual(row['value'],1); self.assertEqual(view['scored_count'],3)
                            self.assertFalse(row['main_table_eligible']); self.assertFalse(row['summary_eligible'])
                    if row['family'] in ('SM','ICP','IFN','NED'):
                        self.assertEqual(row['status'],'UNAVAILABLE' if partial and view['policy']=='full' else 'VALUE')
                diagnostics=[r for r in rows if r['family'] in ('CHD','CHM') and packet['views'][r['view_id']]['policy']=='assigned_only_v1']
                self.assertEqual(len(diagnostics),2 if partial and not conflict else 0)
        # Direct executable memberships consume no class-owner lift, including partials.
        for omit in (False, True):
            with self.subTest(direct_executable=True, partial=omit), tempfile.TemporaryDirectory() as tmp:
                packet,rows=self.magnet_fixture(Path(tmp),[0,1] if omit else [0,1,1],omit=omit,owner_conflict=True)
                for family in ('CHD','CHM'):
                    relevant=[r for r in rows if r['family']==family]
                    self.assertEqual(len(relevant),2 if omit else 1)
                    for row in relevant:
                        view=packet['views'][row['view_id']]
                        self.assertEqual(view['membership_policy'],'DIRECT_EXECUTABLE')
                        self.assertEqual(row['status'],'UNAVAILABLE' if omit and view['policy']=='full' else 'VALUE')
                        if row['status']=='VALUE': self.assertEqual(row['value'],1)

    def test_malformed_owner_is_local_and_blocked_views_do_not_claim_scoring(self):
        bound=dict(unit='EXECUTABLE',base={'e'},membership={'e':'s'},assigned={'e'},issues=[],known_omitted=set(),unassigned=set(),unaccounted=set(),input_fingerprint='fixture',hard_established=True,native_descriptors={'canonical_membership_pairs':[['e','s']]})
        ev=dict(units={'TYPE':{'T'},'EXECUTABLE':{'e'}},operations={'e':{'owner_id':'T'}},inventory_complete=True,executable_owners={'e':[]},owner_issue={'status':'INVALID','reason_code':'INVALID_EXECUTABLE_OWNER_MAP'})
        admitted=views.class_bound(bound,ev)
        self.assertEqual(admitted['issues'][0]['reason_code'],'INVALID_EXECUTABLE_OWNER_MAP')
        self.assertEqual(views.build(bound,ev)[1]['adaptation'],'NATIVE_OPERATION_VIEW')
        partial=dict(bound,unit='TYPE',base={'T','U'},membership={'T':'s'},assigned={'T'},known_omitted={'U'})
        ev.pop('owner_issue');ev['operations']={'o':{'owner_id':'T'}}
        built=views.build(partial,ev)
        entity=next(v for v in built if v['panel']=='entity' and v['policy']=='full')
        diagnostic=next(v for v in built if v['panel']=='entity' and v['policy']=='assigned_only_v1')
        operation=next(v for v in built if v['panel']=='operation')
        self.assertEqual(entity['assigned_count'],1);self.assertEqual(entity['scored'],set())
        self.assertEqual(diagnostic['scored'],{'T'});self.assertEqual(operation['adaptation'],'ADAPTED_OPERATION_VIEW')

    def test_appendix_graph_cases(self):
        cases = [
            ([0,0,1,1], [(1,2,1)], (-.125,1,.5)),
            ([0,0,1,1], [(0,1,1),(2,3,1),(1,2,1)], (.125,1/3,.5)),
            ([0,0,1,1], [(0,1,1),(1,2,4)], (0,(1+math.log(4))/(2+math.log(4)),.5)),
            ([0,0,1,1], [(0,2,1),(1,2,1)], (-.25,1,.5)),
            ([0,0,1,1], [(2,0,1),(2,1,1)], (-.25,1,1)),
            ([0,0,1,1], [], (0,None,0)),
            ([0,0], [(0,1,1)], (None,0,0)),
            ([0,1], [(0,0,10)], (0,None,0)),
            ([0,1], [(0,1,1)], (-.5,1,.5)),
            ([], [], (None,None,None)),
        ]
        for labels, edges, expected in cases:
            result = structural({str(i):str(s) for i,s in enumerate(labels)}, [(str(u),str(v),c) for u,v,c in edges])
            for family, value in zip(('SM','ICP','IFN'), expected):
                if value is None: self.assertEqual(result[family]['status'], 'UNDEFINED')
                else: self.assertAlmostEqual(result[family]['value'], value, delta=1e-12)

    def test_defined_cohesion_and_reference_domains(self):
        operations = {str(i):dict(name=n, inventory_known=True, signature_known=True, input_atoms=[], output_atoms=[]) for i,n in enumerate(['__','___'])}
        result = cohesion(operations, {'0':'S','1':'S'}, {'S'})
        self.assertEqual((result['status'],result['value'],result['reason_code']), ('VALUE',1,None))
        self.assertIn('NO_LEXICAL_EVIDENCE', result['evidence_flags'])
        signature = cohesion(operations, {'0':'S','1':'S'}, {'S'}, True)
        self.assertEqual(signature['value'],1); self.assertNotIn('NO_LEXICAL_EVIDENCE',signature['evidence_flags'])
        singleton = cohesion(operations, {'0':'S'}, {'S','zero'})
        self.assertEqual(singleton['support']['services_with_zero_operations'],1)
        self.assertIn('NO_COMPARABLE_OPERATION_PAIRS',singleton['evidence_flags'])
        for n, expected in ((4,1),(5,0),(20,0),(21,1)):
            self.assertEqual(ned({str(i):'S' for i in range(n)},'TYPE',{'policy_id':'fixture','semantics':'JAVA_CLASS'})['value'],expected)
        singles = {'a':'0','b':'1','c':'2'}; one = dict.fromkeys(singles,'all')
        both = reference(singles,singles)
        self.assertEqual(both['ARI']['value'],1)
        self.assertTrue(all(both[c]['status']=='UNDEFINED' for c in ('precision','recall','f1')))
        self.assertEqual(reference(singles,one)['f1']['value'],0)
        self.assertEqual(reference(one,singles)['f1']['value'],0)

    def magnet_fixture(self, root, labels, zero_class=False, omit=False, owner_conflict=False):
        request, path = integration_helpers.IntegrationTests().request(root)
        project = request['projects'][0]; project['source_snapshot_id']='fixture:magnet'
        types = ['A','B'] + (['Z'] if zero_class else [])
        ops = [dict(id=e,owner_id=t,name='getItem',inventory_known=True,signature_known=True,input_atoms=[],output_atoms=[]) for e,t in [('a0','A'),('a1','A'),('b0','B')]]
        data = dict(schema_version='mono2micro_project_evidence_v1',source_snapshot_id='fixture:magnet',populations={'TYPE':types,'EXECUTABLE':['a0','a1','b0']},inventory_complete=True,operations=ops,executable_owners={o['id']:o['owner_id'] for o in ops},unit_policies={'TYPE':{'policy_id':'synthetic_java_v1','semantics':'JAVA_CLASS'}},graphs={'TYPE':{'available':True,'count_mode':'CALLSITE_TARGET_ENTITY','positive_pairs':[['A','B',4]]}})
        def write(name, value): (root/name).write_text(json.dumps(value),encoding='utf-8')
        if owner_conflict: data['executable_owners']['a0']='B'
        write('evidence.json',data);project['evidence']={'path':'evidence.json'}
        write('reference.json',dict(schema_version='mono2micro_fixed_reference_v1',policy_id='fixture',source_snapshot_id='fixture:magnet',unit='TYPE',population=types,labels=dict.fromkeys(types,'business')));project['reference']={'path':'reference.json'}
        ids=['a0','a1','b0'] if not omit else ['a0','b0']
        write('axis.json',[{'canonical_id':e} for e in ids])
        write('hard.json',{'k':2,'node_axis_sha256':digest((root/'axis.json').read_bytes()),'labels':labels})
        write('readback.json',{'selected_k':2,'candidates':[{'k':2,'artifact':{'path':'hard.json'}}]})
        groups=[[e for e,s in zip(ids,labels) if s==k] for k in sorted(set(labels))]
        (root/'selected.csv').write_text('\n'.join(','.join(g) for g in groups)+'\n')
        request['runs']=[dict(run_id='magnet/fixture',method_id='magnet',subject_id='orchard',native_format_id='magnet-v1',artifacts={'assignment':{'path':'selected.csv'},'axis':{'path':'axis.json'},'readback':{'path':'readback.json'}},binding={'kind':'direct_ids'},known_omitted_ids=['a1'] if omit else [])]
        write('request.json',request)
        out=root/'packet';self.assertEqual(evaluate(path,out),3 if owner_conflict else 0)
        return json.loads((out/'manifest.json').read_bytes()),[json.loads(line) for line in (out/'results.jsonl').read_text().splitlines()]

    def test_real_magnet_adapter_split_rejected_cohesion_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest, rows = self.magnet_fixture(Path(tmp),[0,1,1])
            by={r['family']:r for r in rows}
            for family in ('SM','ICP','IFN','NED','ARI'):
                self.assertEqual(by[family]['reason_code'],'NO_COMPATIBLE_HARD_CLASS_VIEW')
                self.assertIsNone(by[family]['value'])
            self.assertEqual(manifest['views'][by['SM']['view_id']]['unit'],'TYPE')
            self.assertEqual(by['CHD']['value'],1)
            self.assertEqual(manifest['views'][by['CHD']['view_id']]['K_active'],2)
            self.assertEqual(manifest['views'][by['ARI']['view_id']]['scored_count'],0)

    def test_lossless_owner_lift_and_no_invention_for_missing_evidence(self):
        for zero, omit in ((False,False),(True,False),(False,True)):
            with self.subTest(zero=zero,omit=omit), tempfile.TemporaryDirectory() as tmp:
                manifest,rows=self.magnet_fixture(Path(tmp),[0,1] if omit else [0,0,1],zero,omit)
                sm=next(r for r in rows if r['family']=='SM')
                if zero or omit: self.assertEqual(sm['reason_code'],'NO_COMPATIBLE_HARD_CLASS_VIEW')
                else: self.assertEqual(sm['value'],-.5)

    def test_eligibility_and_group_order_without_historical_reinterpretation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);request,path=integration_helpers.IntegrationTests().request(root)
            data=json.loads(Path(request['projects'][0]['evidence']['path']).read_bytes())
            for op in data['operations']: op['name']='__'
            (root/'evidence.json').write_text(json.dumps(data));request['projects'][0]['evidence']={'path':'evidence.json'}
            path.write_text(json.dumps(request));out=root/'packet';self.assertEqual(evaluate(path,out),0)
            m=json.loads((out/'manifest.json').read_bytes());rows=[json.loads(x) for x in (out/'results.jsonl').read_text().splitlines()]
            chd=next(r for r in rows if r['family']=='CHD')
            self.assertTrue(chd['main_table_eligible']);self.assertFalse(chd['summary_eligible']);self.assertEqual(chd['value'],1)
            keys=list(matrix_records(m,rows,True)[0]);self.assertEqual([k for k in keys if k in COLUMNS],list(COLUMNS))
            html=render_alignment(m,rows);self.assertLess(html.index('Class-Level Structure and Size'),html.index('Service-Level Cohesion'));self.assertIn('1\u2020',html)
            request['profile_id']='mono2micro_static_candidate_v1.2';path.write_text(json.dumps(request))
            with self.assertRaisesRegex(InputError,'HISTORICAL_PROFILE'): read_request(path)

if __name__ == '__main__': unittest.main()
