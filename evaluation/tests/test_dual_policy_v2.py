"""Focused v2 formula, scope and condition checks."""
import json, tempfile, unittest
from pathlib import Path
from tests import test_dual_views
from tests.test_dual_views import save
from mono2micro_eval.completed_metrics import cover_extension, POLICY_V2
from mono2micro_eval.dual_views import typed_scope, relative_ned
from mono2micro_eval.metrics.cohesion import cohesion
from mono2micro_eval.metrics.structural import structural

class CompletedCampaignTests(unittest.TestCase):
    def test_operation_panel_is_base_arithmetic_on_operations(self):
        fixture=test_dual_views.DualViewTests()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=fixture.fixture(root);req['study_policy_id']=POLICY_V2
            req['runs'][0].update(slot_id='java/msextractor/p',primary_vs_alternative_vs_diagnostic='primary')
            req['projects'][0]['language']='java'
            _,manifest,rows=fixture.execute(root,req,ev);by={r['family']:r for r in rows}
            membership={'o0':'0','o1':'0','o2':'0','o3':'1'}
            reference=structural(membership,ev['graphs']['OPERATION']['positive_pairs'],'CALLSITE_TARGET_ENTITY')
            for name in ('SM','ICP','IFN'):self.assertEqual(by[name+'_method']['value'],reference[name]['value'])
            self.assertEqual(by['NED-R_method']['value'],relative_ned([3,1])['value'])
            self.assertEqual(by['CHD_method']['value'],cohesion({o['id']:o for o in ev['operations']},membership,{'0','1'})['value'])
            self.assertEqual(by['CHM_method_full']['value'],by['CHM_method_fixed_typed']['value'])
            self.assertEqual(len(rows),15)
            self.assertEqual(len({r['result_id'] for r in rows}),15)
            self.assertEqual(manifest['study_policy']['policy_id'],POLICY_V2)

    def cover_fixture(self,pairs):
        ops={f'o{i}':dict(id=f'o{i}',owner_id=f'e{i}',name=n,inventory_known=True,signature_known=True,input_atoms=[n],output_atoms=[]) for i,n in enumerate(['getA','getB','setC'])}
        ev=dict(operations=ops,inventory_complete=True,fingerprints={'CHM':'fixture'})
        ev['_typed']=typed_scope(ev)
        bound=dict(base={'e0','e1','e2'},unit='TYPE',native_descriptors={'canonical_membership_pairs':pairs},issues=[],unassigned=set(),known_omitted=set(),unaccounted=set())
        return ev,bound

    def test_cover_disjoint_parity_dedup_and_cross_overlap(self):
        ev,b=self.cover_fixture([('e0','a'),('e1','a'),('e2','b'),('e0','a')])
        out={f:r for v,f,r,p in cover_extension(ev,b)}
        m={'o0':'a','o1':'a','o2':'b'}
        self.assertEqual(out['CHD_cover']['value'],cohesion(ev['operations'],m,{'a','b'})['value'])
        self.assertEqual(out['CHM_cover_full']['value'],cohesion(ev['operations'],m,{'a','b'},True)['value'])
        self.assertEqual(out['NED-R_cover']['support']['membership_mass'],3)
        b['native_descriptors']['canonical_membership_pairs'].append(('e0','b'))
        out={f:r for v,f,r,p in cover_extension(ev,b)}
        self.assertEqual(out['NED-R_cover']['support']['membership_mass'],4)
        self.assertEqual(out['NED-R_cover']['support']['unique_assigned_count'],3)
        self.assertEqual(out['CHD_cover']['support']['operation_count'],4)
        self.assertEqual(out['CHD_cover']['support']['operation_pair_count'],2)

    def test_unknown_signature_and_empty_typed_distinct(self):
        ev,b=self.cover_fixture([('e0','a'),('e1','a')])
        ev['operations']['o1']['signature_known']=False;ev['_typed']=typed_scope(ev)
        out={f:r for v,f,r,p in cover_extension(ev,b)}
        self.assertEqual(out['CHM_cover_full']['status'],'UNAVAILABLE')
        self.assertEqual(out['CHM_cover_fixed_typed']['value'],1)
        for op in ev['operations'].values():op['signature_known']=False
        ev['_typed']=typed_scope(ev);out={f:r for v,f,r,p in cover_extension(ev,b)}
        self.assertEqual(out['CHM_cover_fixed_typed']['reason_code'],'NO_ELIGIBLE_TYPED_OPERATIONS')
        self.assertIsNone(out['CHM_cover_fixed_typed']['value'])

    def test_selector_children_have_separate_ids(self):
        fixture=test_dual_views.DualViewTests()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);req,ev=fixture.fixture(root);req['study_policy_id']=POLICY_V2
            req['runs'][0]['slot_id']='java/msextractor/p'
            child=dict(req['runs'][0],run_id='saved/selector-child',primary_vs_alternative_vs_diagnostic='alternative',selector_condition='alternate')
            req['runs'].append(child)
            _,manifest,rows=fixture.execute(root,req,ev)
            self.assertEqual(len(rows),30);self.assertEqual(len({r['result_id'] for r in rows}),30)
            self.assertEqual(sum(r['primary_vs_alternative_vs_diagnostic']=='alternative' for r in rows),15)

if __name__=='__main__':unittest.main()
