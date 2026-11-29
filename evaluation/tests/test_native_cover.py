"""Focused native-cover controls; bounded FoodFrenzy observations retain independent expectations."""
from collections import Counter
import copy
import json
import math
from pathlib import Path
import unittest
from mono2micro_eval.contracts import Candidate, InputError
from mono2micro_eval.metrics.cover import structural_cover, cohesion_cover, operation_cache, reference_cover, type_cover_size
from mono2micro_eval.metrics.structural import structural
from mono2micro_eval.metrics.cohesion import cohesion
from mono2micro_eval.metrics.reference import reference
from mono2micro_eval.cover_data import build_cover_views
from mono2micro_eval.cover_engine import score_candidate

ROOT=Path(__file__).resolve().parents[1]
EXAMPLES=ROOT/'tests/fixtures'


class CoverArithmeticTests(unittest.TestCase):
    def test_hard_reduction_and_relabeling(self):
        hard={'a':'red','b':'red','c':'blue','d':'blue'}
        edges=[('a','b',3),('a','c',2),('b','c',1),('d','a',1),('a','a',8)]
        cover={e:{s} for e,s in hard.items()}
        old=structural(hard,edges);new=structural_cover(cover,edges)
        ids={e:'entity-'+str(10-i) for i,e in enumerate(hard)};services={'red':'Z','blue':'A'}
        renamed=structural_cover({ids[e]:{services[s]} for e,s in hard.items()},[(ids[u],ids[v],n) for u,v,n in reversed(edges)])
        for f in old:
            if f == 'ICP':
                self.assertNotAlmostEqual(old[f]['value'],new[f]['value'])  # 1.3 ln(c)+1 differs from historical cover log1p.
                expected = (math.log1p(2)+2*math.log1p(1))/(math.log1p(3)+math.log1p(2)+2*math.log1p(1))
                self.assertAlmostEqual(new[f]['value'],expected)
            else: self.assertAlmostEqual(old[f]['value'],new[f]['value'])
            self.assertAlmostEqual(new[f]['value'],renamed[f]['value'])
        ops={e:dict(name='setUser' if e in 'ac' else 'getUser',inventory_known=True,signature_known=True,input_atoms=['id'],output_atoms=[] if e=='d' else ['User']) for e in hard}
        for signature in (False,True):
            self.assertAlmostEqual(cohesion(ops,hard,set(hard.values()),signature)['value'],cohesion_cover(cover,operation_cache(ops),signature)['value'])

    def test_overlap_direction_log_before_expansion_and_duplicates(self):
        cover={'u':['A','B','A'],'v':['B','C'],'empty':[]}
        result=structural_cover(cover,[('u','v',3),('u','u',7),('empty','v',4)])
        self.assertAlmostEqual(result['SM']['value'],-.25)
        self.assertAlmostEqual(result['ICP']['value'],.75)
        self.assertAlmostEqual(result['IFN']['value'],2/3)
        s=result['ICP']['support'];self.assertEqual(s['expanded_incidence_count'],4)
        self.assertAlmostEqual(s['expanded_incidence_weight'],4*math.log1p(3))
        self.assertEqual(s['provider_counts'],{'A':0,'B':1,'C':1})
        self.assertEqual(s['excluded_abstention_callsite_mass'],4)
        self.assertEqual(s['excluded_source_diagonal_callsite_mass'],7)
        both=structural_cover({'u':{'A','B'},'v':{'A','B'}},[('u','v',1)])
        self.assertEqual(both['ICP']['value'],.5)
        self.assertEqual(both['IFN']['value'],1)
        with self.assertRaises(InputError):structural_cover(cover,[('u','v',1),('u','v',1)])

    def test_known_degeneracies_do_not_mask_missing_evidence(self):
        c={'u':{'A'},'v':{'A'}}
        result=structural_cover(c,[('u','v',2)])
        self.assertEqual(result['SM']['value'],0)
        self.assertEqual(result['SM']['convention_code'],'SINGLE_SERVICE_ZERO_BASELINE')
        self.assertEqual(result['SM']['support']['intra_density_mean'],.25)
        self.assertTrue(structural_cover(c,[])['ICP']['is_convention'])
        self.assertIsNone(structural_cover(c,[],False)['ICP']['value'])
        self.assertIsNone(structural_cover({'u':set()},[])['SM']['value'])
        ops={'u':dict(name='___',inventory_known=True,signature_known=True,input_atoms=[],output_atoms=[]),'v':dict(name='___',inventory_known=True,signature_known=True,input_atoms=[],output_atoms=[])}
        self.assertEqual(cohesion_cover(c,operation_cache(ops))['convention_code'],'NO_LEXICAL_EVIDENCE')
        singleton=cohesion_cover({'u':{'a'},'v':{'b'}},operation_cache(ops))
        self.assertEqual(singleton['value'],1)
        self.assertEqual(singleton['convention_code'],'ALL_OPERATION_SERVICES_SINGLETONS')
        ops['v']['signature_known']=False
        self.assertIsNone(cohesion_cover(c,operation_cache(ops),True)['value'])
        ops['u']['name']=None
        self.assertIsNone(cohesion_cover(c,operation_cache(ops))['value'])

    def test_omega_hard_reduction_multiplicity_and_fixed_empty(self):
        labels={'a':'r','b':'r','c':'s','d':'s'};hard={'a':'x','b':'y','c':'x','d':'y'}
        result=reference_cover({e:{s} for e,s in hard.items()},labels)
        self.assertEqual(result['Omega']['value'],reference(hard,labels)['ARI']['value'])
        self.assertLess(result['Omega']['value'],0)
        multiple=reference_cover({'a':{'x','y'},'b':{'x','y'}},{'a':'r','b':'r'})
        self.assertEqual(multiple['Omega']['value'],0)
        self.assertEqual(multiple['f1']['value'],1)
        self.assertEqual(multiple['Omega']['support']['predicted_share_histogram'],{2:1})
        empty=reference_cover({e:set() for e in labels},labels)
        self.assertEqual(empty['precision']['value'],0)
        self.assertTrue(empty['precision']['is_convention'])
        self.assertFalse(empty['recall']['is_convention'])
        support=empty['Omega']['support'];self.assertEqual(sum(support[k] for k in ('TP','FP','FN','TN')),6)
        self.assertEqual(support['known_empty_reference_entities'],4)
        with self.assertRaises(InputError):reference_cover({'a':set()},labels)
        exact=reference_cover({'a':set(),'b':set()},{'a':'r','b':'s'})
        self.assertEqual(exact['Omega']['convention_code'],'EXACT_DEGENERATE_PAIR_AGREEMENT')
        self.assertEqual(exact['f1']['convention_code'],'ZERO_PAIR_DENOMINATOR')
        renamed=reference_cover({e+'1':{'service-'+s for s in services} for e,services in {'a':{'x','y'},'b':{'x','y'}}.items()},{'a1':'renamed','b1':'renamed'})
        self.assertEqual(renamed['Omega']['value'],multiple['Omega']['value'])

    def test_direct_magnet_operations_and_owner_type_union(self):
        ev={'units':{'TYPE':{'T','U'}},'operations':{'e1':{'owner_id':'T'},'e2':{'owner_id':'T'}},'executable_owners':{'e1':'T','e2':'T','implicit':'U'}}
        pairs=[('e1','A'),('e1','A'),('e2','B'),('implicit','C')]
        bound={'native_descriptors':{'canonical_membership_pairs':pairs,'unresolved_native_rows':[]},'issues':[],'unaccounted':set(),'base':{'e1','e2','implicit'},'assigned':{'e1','e2','implicit'}}
        candidate=Candidate('c',[(e,s,i) for i,(e,s) in enumerate(pairs)],unit='EXECUTABLE')
        types,ops,coverage=build_cover_views(candidate,bound,ev)
        self.assertEqual(types,{'T':{'A','B'},'U':{'C'}})
        self.assertEqual(ops,{'e1':{'A'},'e2':{'B'}})
        self.assertEqual(coverage['K_op'],2);self.assertEqual(coverage['TYPE_cover_K'],3)
        self.assertEqual(coverage['native_groups_outside_operation_panel'],['C'])
        self.assertEqual(type_cover_size(types)['support']['membership_mass'],3)
        unknown=copy.deepcopy(bound);unknown['native_descriptors']['unresolved_native_rows']=[{'native_key':'unknown'}]
        with self.assertRaises(InputError):build_cover_views(candidate,unknown,ev)


class FoodFrenzyProductionTests(unittest.TestCase):
    def test_real_production_views_match_supplied_bounded_example(self):
        data=json.loads((EXAMPLES/'foodfrenzy.json').read_bytes())
        expected=json.loads((EXAMPLES/'foodfrenzy-expected.json').read_bytes())
        ops={op['id']:op for op in data['operations']}
        for op in expected['operations']:
            self.assertEqual({k:ops[op['id']][k] for k in op},op)
        labels={key:tuple(label) for key,label in data['labels'].items()}
        observations={(r['site_id'],r['source_id'],r['target_id']) for r in data['calls']}
        self.assertEqual(len(observations),50)
        counts=Counter((u,v) for _,u,v in observations)
        ev=dict(units={'TYPE':set(data['types'])},operations=ops,executable_owners=data['owners'],
                operation_graph=[(u,v,n) for (u,v),n in counts.items()],operation_graph_scope={},
                cover_operation_cache=operation_cache(ops),cover_service_cache={},
                count_modes={'EXECUTABLE':'CALLSITE_TARGET_ENTITY'},
                unit_policies={'TYPE':{'semantics':'JAVA_CLASS','policy_id':'java_class'}})
        for row in data['candidates']:
            method=row['method_id']
            with self.subTest(method=method):
                pairs=row['canonical_membership_pairs']
                assigned={e for e,_ in pairs}
                base=set(data['owners']) if row['native_unit']=='EXECUTABLE' else set(data['types'])
                candidate=Candidate(row['candidate_id'],[(e,s,None) for e,s in pairs],unit=row['native_unit'])
                bound=dict(native_descriptors={'canonical_membership_pairs':pairs,'unresolved_native_rows':[]},
                           base=base,assigned=assigned,unaccounted=set(),issues=[])
                types,members,coverage=build_cover_views(candidate,bound,ev)
                self.assertEqual({e:sorted(ss) for e,ss in types.items()},expected['memberships'][method])
                actual=score_candidate(types,members,coverage,ev,labels)
                for family,key in [('Omega','Omega'),('precision','PairPrecision'),('recall','PairRecall'),('f1','PairF1')]:
                    self.assertAlmostEqual(actual[family]['value'],expected['reference'][method][key],places=12)
                if method=='mo2om':
                    self.assertTrue(all(r['value'] is not None for r in actual.values()))
                    for f,k in [('CHD','CHD'),('CHM','CHM'),('NED','NED_TYPE_cover')]:
                        self.assertAlmostEqual(actual[f]['value'],expected['intrinsic'][k],places=12)
                    self.assertEqual(coverage['assigned_operations'],95)
                    self.assertEqual(coverage['operation_membership_mass'],124)
                    self.assertEqual(actual['Omega']['support']['TP'],15)
