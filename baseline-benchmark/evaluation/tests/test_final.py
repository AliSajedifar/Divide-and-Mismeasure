"""Small checks of the exact production entry points used by BL-F01."""
import copy
import sys
import unittest
from evaluation.final_contract import CONFIG, KEYS, SLOTS, dispatch
from evaluation.final_evidence import json_data_only
from evaluation.final_vendor.contracts import stable, InputError
from evaluation.final_vendor.publication_metrics import complete_signature, unknown_token, chm_e
from evaluation.final_vendor.source_entity import size_metrics, hard_measure, cover_measure
from evaluation.final_vendor.report_repair import unknown_support, select_display

def op(oid,owner='a',parameters=None,returns=None):
    return dict(id=oid,owner_id=owner,name='getItem',inventory_known=True,signature_known=False,
                signature_evidence=dict(parameters=parameters,returns=returns))

def evidence():
    return dict(population_ids=['a','b'],operations={},
        inventories={u:dict(state='complete',eligible_operation_count=0) for u in ['a','b']},
        graph=dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[]))

class FinalChecks(unittest.TestCase):
    def test_relative_endpoints_and_mass(self):
        self.assertEqual(size_metrics([2,4,6])['NED_R']['value'],0)
        self.assertEqual(size_metrics([5,5,5,15])['NED_R']['value'],.5)
        self.assertEqual(size_metrics([5,20])['NED_5_20']['value'],0)
    def test_size_independent_of_operations_graph_and_unit(self):
        ev=evidence();ev['inventories']['a']['state']='unknown';ev['graph']['available']=False;ev['unit']='MODULE'
        r=dispatch({'a':'0','b':'1'},ev)
        self.assertEqual(r['NED_5_20']['value'],1);self.assertEqual(r['NED_R']['value'],0)
        self.assertEqual(r['CHD']['status'],'UNAVAILABLE');self.assertEqual(r['Static_ICP']['status'],'UNAVAILABLE')
    def test_zero_observed_versus_incomplete_graph(self):
        ev=evidence();r=dispatch({'a':'0','b':'1'},ev)
        self.assertEqual(r['Static_ICP']['value'],0)
        self.assertIn('ZERO_OBSERVED_CALL_WEIGHT_CONVENTION',r['Static_ICP']['evidence_flags'])
        ev['graph']['complete']=False
        self.assertEqual(dispatch({'a':'0','b':'1'},ev)['Static_ICP']['status'],'UNAVAILABLE')
    def test_k1_sm_is_undefined(self):
        r=dispatch({'a':'0','b':'0'},evidence())
        self.assertEqual(r['SM']['status'],'UNDEFINED');self.assertEqual(r['Static_ICP']['value'],0)
    def test_typed_nonmatching_unknowns(self):
        a=complete_signature(op('x'));b=complete_signature(op('y'))
        self.assertFalse(a[0]&b[0]);self.assertNotEqual(unknown_token('x','UNKNOWN_INPUT_SIGNATURE'),str(unknown_token('x','UNKNOWN_INPUT_SIGNATURE')))
    def test_known_empty_versus_unknown_returns(self):
        ops={x:op(x,parameters=[dict(name='x',type=t)],returns=[]) for x,t in [('one','A'),('two','B')]}
        m={'one':'0','two':'0'}
        self.assertAlmostEqual(chm_e(ops,m,['0'])['value'],2/3)
        for o in ops.values():o['signature_evidence']['returns']=None
        self.assertAlmostEqual(chm_e(ops,m,['0'])['value'],1/6)
    def test_explicit_completion_has_actual_U_zero(self):
        s=unknown_support({'a':op('a',parameters=[dict(name='x',type='T')],returns=[])})
        self.assertEqual(s['signature_completion_path_operation_count'],1)
        self.assertEqual(s['unknown_signature_fraction'],0)
        self.assertIsNone(unknown_support({})['unknown_signature_fraction'])
    def test_cover_onehot_and_unique_U(self):
        ops={'x':op('x','a'),'y':op('y','b')};g=evidence()['graph'];g['positive_pairs']=[['a','b',3]]
        hard=hard_measure(ops,{'a':'0','b':'1'},g,{'x':'0','y':'1'})
        cover,_=cover_measure(ops,{'a':['0'],'b':['1']},g,['a','b'])
        for metric in KEYS:self.assertEqual(hard[metric]['value'],cover[metric]['value'])
        cover,_=cover_measure(ops,{'a':['0','1'],'b':['1']},g,['a','b'])
        self.assertEqual(cover['CHM_E']['support']['unknown_operation_count'],2)
        self.assertEqual(cover['CHM_E']['support']['operation_membership_count'],3)
    def test_data_inventory_requires_actual_json_bytes(self):
        self.assertEqual(json_data_only(b'{// comment\n"x":1}')['comment_count'],1)
        with self.assertRaises(ValueError):json_data_only(b'function name() {}')
    def test_active_seven_no_reference_loader(self):
        import evaluation.run
        self.assertEqual(evaluation.run.SLOTS,['SM','Static ICP','IFN','NED-5-20','NED-R','CHD','CHM-E'])
        self.assertFalse(CONFIG['reference_metrics_enabled']);self.assertFalse(CONFIG['ai_agreement_enabled'])
        self.assertNotIn('evaluation.references',sys.modules)
        self.assertEqual(list(dispatch({'a':'0','b':'1'},evidence())),KEYS)
    def test_changed_evidence_or_code_invalidates_identity(self):
        ev=evidence(); first=stable([CONFIG,ev,'code1'])
        ev['operations']['x']=op('x')
        self.assertNotEqual(first,stable([CONFIG,ev,'code1']))
        self.assertNotEqual(first,stable([CONFIG,evidence(),'code2']))

if __name__=='__main__': unittest.main()
