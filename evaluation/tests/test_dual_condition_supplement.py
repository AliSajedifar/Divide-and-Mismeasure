"""Scientific invariants of the two additive, saved-parent conditions."""
import unittest
from copy import deepcopy

from mono2micro_eval import fractional_overlap as overlap, magnet_source as source
from mono2micro_eval.contracts import InputError, stable
from mono2micro_eval.publication_metrics import publication_structural, chm_e
from mono2micro_eval.metrics.cohesion import cohesion
from mono2micro_eval.dual_views import relative_ned


class DualConditionSupplementTests(unittest.TestCase):
    def graph(self,edges):return dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=edges)
    def ops(self):
        return {o:dict(id=o,owner_id=x,name=name,inventory_known=True,signature_known=False,
            signature_evidence={'parameters':[{'name':'arg','type':None}],'returns':None})
            for o,x,name in [('a','x','getItem'),('b','x','setItem'),('c','y','fetchUser')]}

    def test_mass_conservation_unassigned_and_edge_blocks(self):
        cover={'a':{'0','1','2'},'b':{'0','1'},'c':set()}
        _,mass,s=overlap.cover_support(cover,set(cover));self.assertEqual(sum(mass.values()),2)
        self.assertEqual(s['unassigned_ids'],['c']);self.assertEqual(s['membership_count'],5)
        r=overlap.fractional_structural(cover,self.graph([['a','b',3],['b','c',2]]),set(cover))
        self.assertEqual(r['SM']['support']['edge_block_mass'],1)
        self.assertEqual(r['SM']['support']['excluded_unassigned_endpoint_pairs'],1)

    def test_all_six_one_hot_reduction(self):
        ops=self.ops();hard={'a':'0','b':'0','c':'1'};cover={o:{s} for o,s in hard.items()};g=self.graph([['a','b',4],['b','c',2]])
        actual=overlap.measure(ops,cover,cover,g,set(ops));s=publication_structural(hard,g,set(ops))
        expected=dict(SM=s['SM'],Static_ICP=s['ICP'],IFN=s['IFN'],NED_R=relative_ned([2,1]),
            CHD=cohesion(ops,hard,{'0','1'}),CHM_E=chm_e(ops,hard,{'0','1'}))
        for name in expected:self.assertAlmostEqual(actual[name]['value'],expected[name]['value'],delta=1e-12)

    def test_fractional_provider_exposure_uses_distinct_predecessors(self):
        m={'u':{'A','B'},'w':{'A'},'v':{'A','B'}};g=self.graph([['u','v',1],['w','v',3]])
        r=overlap.fractional_structural(m,g,set(m))['IFN']
        self.assertEqual(r['value'],.375)
        g['positive_pairs'][0][2]=100
        self.assertEqual(overlap.fractional_structural(m,g,set(m))['IFN']['value'],.375)

    def test_record_and_entity_service_label_permutation(self):
        ops=self.ops();m={'a':{'0','1'},'b':{'0'},'c':{'1'}};g=self.graph([['a','b',2],['c','a',1]])
        original=overlap.measure(ops,m,m,g,set(ops))
        order=lambda s:{'0':'Z','1':'X'}[s];rename=lambda s:'renamed-'+s
        newops={rename(o):dict(v,id=rename(o)) for o,v in reversed(list(ops.items()))}
        newm={rename(o):{order(s) for s in ss} for o,ss in reversed(list(m.items()))}
        newg=self.graph([[rename(a),rename(b),n] for a,b,n in reversed(g['positive_pairs'])])
        actual=overlap.measure(newops,newm,newm,newg,set(newops))
        for name in original:self.assertAlmostEqual(original[name]['value'],actual[name]['value'],delta=1e-12)

    def test_inclusive_rational_size_boundary(self):
        m={'a':{'A'},'b':{'A','B'},**{str(i):{'B'} for i in range(4)}}
        r=overlap.fractional_ned(m,set(m));self.assertEqual(r['value'],0)
        self.assertEqual(r['support']['exact_service_mass'],{'A':[3,2],'B':[9,2]})

    def test_zero_convention_and_invalid_graph(self):
        m={'a':{'0'},'b':{'1'}};g=self.graph([])
        r=overlap.fractional_structural(m,g,set(m))['Static_ICP']
        self.assertEqual(r['value'],0);self.assertIn('ZERO_OBSERVED_CALL_WEIGHT_CONVENTION',r['evidence_flags'])
        for bad in [None,dict(g,complete=False),self.graph([['a','missing',1]])]:
            with self.assertRaises(InputError):overlap.fractional_structural(m,bad,set(m))

    def test_plurality_ties_order_invariance_and_minimum_movement(self):
        owners={'a':'x','b':'x','c':'y','d':'y','e':'y'};native={'a':'2','b':'10','c':'2','d':'10','e':'10'}
        p,s=source.project(owners,native,{'x','y','empty'},['10','2'])
        self.assertEqual(p,{'x':'10','y':'10'});self.assertEqual(s['moved_callable_count'],2)
        self.assertEqual(s['plurality_tie_count'],1);self.assertEqual(s['split_source_count'],2)
        self.assertEqual(s['excluded_no_callable_source_ids'],['empty'])
        q,t=source.project(dict(reversed(list(owners.items()))),dict(reversed(list(native.items()))),{'empty','y','x'},['10','2'])
        self.assertEqual(stable([p,s]),stable([q,t]))

    def test_source_pair_aggregation_precedes_log_transform(self):
        owners={'a':'x','b':'x','c':'y'};g=self.graph([['a','c',3],['b','c',4],['c','a',2],['a','b',9]])
        sg,s=source.aggregate_source_graph(g,owners)
        self.assertEqual(sg['positive_pairs'],[['x','y',7],['y','x',2]])
        self.assertEqual(s['same_source_call_count_excluded'],9)
        self.assertEqual(s['cross_source_call_count'],9)

    def test_source_cohesion_uses_projected_labels_and_retains_empty_services(self):
        ops=self.ops();projected={'x':'0','y':'0','z':'1'}
        r,n=source.measure(ops,projected,self.graph([['x','y',2]]))
        self.assertEqual(set(n.values()),{'0'})
        self.assertEqual(r['CHM_E']['support']['services_with_zero_operations'],1)
        self.assertEqual(r['CHM_E']['support']['lexical_macro_K'],2)
        self.assertEqual(r['CHD']['value'],cohesion(ops,n,{'0','1'})['value'])


if __name__=='__main__':unittest.main()
