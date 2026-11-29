import unittest
from math import log
from mono2micro_eval.source_entity import source_view,hard_measure,cover_measure,cover_structural,size_metrics,COLS
from mono2micro_eval.magnet_source_affinity import project
from mono2micro_eval.contracts import InputError

def graph(edges):return dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=edges)
def ops():
    return {o:dict(id=o,owner_id=s,name=n,inventory_known=True,signature_known=True,input_atoms=[n],output_atoms=['int'])
        for o,s,n in [('a','u','get_value'),('b','u','set_value'),('c','v','get_value'),('d','w','other')]}

class SourceRestorationTests(unittest.TestCase):
    def test_source_population_and_count_aggregation(self):
        view=dict(subject_id='x',owners={'a':'u','b':'u','c':'v'},population_ids=['a','b','c'],graph=graph([['a','c',2],['b','c',3],['a','b',9]]),
            evidence_view_fingerprint='x',scope_id='callables',audit={})
        v=source_view(view,{'u','v','z'},'java')
        self.assertEqual(v['population_ids'],['u','v']);self.assertEqual(v['graph']['positive_pairs'],[['u','v',5]])
        self.assertEqual(v['excluded_no_callable_source_ids'],['z']);self.assertEqual(v['source_coverage'],2/3)
        self.assertEqual(v['excluded_graph_counts']['same_owner_call_count'],9)

    def test_one_hot_all_seven(self):
        m={'u':'A','v':'B','w':'A'};g=graph([['u','v',2],['v','w',1],['u','w',3]])
        named={o:m[op['owner_id']] for o,op in ops().items()}
        h=hard_measure(ops(),m,g,named);c,_=cover_measure(ops(),{o:[s] for o,s in m.items()},g,set(m))
        for col in COLS:self.assertEqual(h[col]['value'],c[col]['value'],col)

    def test_colocation_hand_examples(self):
        for m,diagonal,cross,boundary,ifn in [({'u':['A','B'],'v':['A','B']},{'A':.5,'B':.5},{},0.,0.),
            ({'u':['A','B'],'v':['B','C']},{'B':1.},{},0.,0.),
            ({'u':['A','B'],'v':['C','D']},{},{('A','C'):.25,('A','D'):.25,('B','C'):.25,('B','D'):.25},1.,.5)]:
            r,_,_=cover_structural(m,graph([['u','v',5]]),set(m))
            blocks={(a,b):v for a,b,v in r['SM']['support']['blocks'] if v}
            self.assertEqual(blocks,{**{(s,s):v for s,v in diagonal.items()},**cross})
            self.assertEqual(r['Static_ICP']['value'],boundary);self.assertEqual(r['IFN']['value'],ifn)
            self.assertEqual(r['SM']['support']['block_mass'],1.)
            if diagonal=={'A':.5,'B':.5}:self.assertEqual(r['SM']['value'],.125)
            if diagonal=={'B':1.}:self.assertEqual(r['SM']['value'],1/12)
            if cross:self.assertEqual(r['SM']['value'],-1/12)

    def test_provider_dedup_unassigned_and_order(self):
        m={'u':['A','B'],'v':['C','D'],'w':['B','A'],'x':[]}
        edges=[['u','v',2],['w','v',9],['x','v',1]]
        a,cov=cover_measure({},m,graph(edges),set(m))
        b,_=cover_measure({},dict(reversed(list(m.items()))),graph(list(reversed(edges))),set(m))
        self.assertEqual(cov['coverage'],.75);self.assertEqual(cov['membership_mass'],6)
        self.assertEqual(a['IFN']['value'],.5)
        self.assertEqual(a['IFN']['support']['provider_ids'],{'A':[],'B':[],'C':['v'],'D':['v']})
        for col in COLS:self.assertEqual(a[col]['value'],b[col]['value'])
        labels={'A':'Z','B':'W','C':'Y','D':'X'}
        renamed,_=cover_measure({}, {u:[labels[s] for s in ss] for u,ss in m.items()},graph(edges),set(m))
        for col in COLS:self.assertAlmostEqual(a[col]['value'],renamed[col]['value'],places=14)

    def test_replicated_cohesion_unknown_identity(self):
        o=ops();o['a'].update(signature_known=False,signature_evidence=dict(parameters=None,returns=None))
        c,s=cover_measure(o,{'u':['A','B'],'v':['B'],'w':['A']},graph([]),{'u','v','w'})
        self.assertEqual(c['CHM_E']['support']['operation_count'],4)
        self.assertEqual(c['CHM_E']['support']['operation_membership_count'],6)
        self.assertEqual(c['CHM_E']['support']['unknown_operation_count'],1)
        self.assertEqual(c['CHM_E']['support']['operation_pair_count'],6)
        self.assertEqual(s['membership_mass'],4)

    def test_size_inclusive_and_membership_denominator(self):
        s=size_metrics([4,5,20,21]);self.assertEqual(s['NED_5_20']['value'],.5)
        self.assertEqual(size_metrics([5,15])['NED_R']['value'],0.)
        _,s=cover_measure({}, {'u':['A','B'],'v':['A'],'w':['B']},graph([]),{'u','v','w'})
        self.assertEqual(s['membership_mass'],4)

    def test_zero_weight_requires_valid_graph(self):
        m={'a':['A'],'b':['B']};r,_,_=cover_structural(m,graph([]),set(m))
        self.assertEqual(r['Static_ICP']['value'],0.)
        for key in ['available','valid','complete']:
            g=graph([]);g[key]=False
            with self.assertRaises(InputError):cover_structural(m,g,set(m))
        with self.assertRaises(InputError):cover_structural(m,graph([['a','b',0]]),set(m))

    def test_affinity_then_stable_order_and_sensitivity(self):
        owners={'a':'u','b':'u','c':'v','d':'w'};native={'a':'A','b':'B','c':'B','d':'A'}
        g=graph([['a','c',4],['a','d',1],['a','b',100]])
        m,s=project(owners,native,g,{'u','v','w'},['A','B'])
        self.assertEqual(m['u'],'B');self.assertEqual(s['affinity_resolved_ties'],1);self.assertEqual(s['moved_callable_count'],1)
        record=s['source_votes'][0];self.assertEqual(record['affinity']['B'],1+log(4))
        z=graph([]);p,ss=project(owners,native,z,{'u','v','w'},['A','B'])
        q,_=project(owners,native,z,{'u','v','w'},['A','B'],reverse=True)
        self.assertEqual(p['u'],'A');self.assertEqual(q['u'],'B');self.assertEqual(ss['stable_order_resolved_ties'],1)
        pm,ps=project(dict(reversed(list(owners.items()))),native,graph(list(reversed(g['positive_pairs']))),{'w','v','u'},['A','B'])
        self.assertEqual(pm,m);self.assertEqual(ps,s)
        rename={'A':'Y','B':'X'}
        rm,_=project(owners,{o:rename[v] for o,v in native.items()},g,{'u','v','w'},['Y','X'])
        self.assertEqual(rm,{u:rename[v] for u,v in m.items()})

    def test_source_cohesion_uses_projected_partition_and_zero_services(self):
        m={'u':'A','v':'A','w':'B','x':'C'};named={o:m[op['owner_id']] for o,op in ops().items()}
        r=hard_measure(ops(),m,graph([]),named)
        self.assertEqual(r['CHM_E']['support']['services_with_zero_operations'],1)
        self.assertEqual(r['CHM_E']['support']['K'],3)
        self.assertEqual(r['CHM_E']['support']['operation_pair_count'],3)

if __name__=='__main__':unittest.main()
