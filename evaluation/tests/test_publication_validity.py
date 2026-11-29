"""Focused publication sidecar and sensitivity invariants; no campaign execution."""
from pathlib import Path
import json
import unittest
from mono2micro_eval.publication_validity import (
    ROLES, COMMON, cohesion_eligibility, matched_cover_inputs, overlap_conventions, plurality_order)

ROOT=Path(__file__).resolve().parents[1]
def records(name):
    return json.loads((ROOT/'tests/fixtures/publication-support.json').read_bytes())[name]


class PublicationValidityTests(unittest.TestCase):
    def test_scope_and_roles_for_all_existing_conditions(self):
        values=records('roles')
        self.assertEqual(len({r['original_display'] for r in values}),8)
        for row in values:
            self.assertEqual(row['publication_role'],ROLES.get(row['original_display'],COMMON))
            self.assertEqual(row['scope_status'],'FULL' if float(row['assignment_coverage'])==1 else 'PARTIAL')
            self.assertEqual(row['main_table_eligible']=='True',row['publication_role']==COMMON)
            self.assertLessEqual(int(row['panel_count']),int(row['full_inventory_count']))
            gates=json.loads(row['metric_eligibility'])
            if row['language'] in ['js','python']:
                self.assertFalse(gates['CHM_E']['summary_eligible'])
            self.assertTrue(row['graph_fingerprint'] and row['scored_population_id'])

    def test_cohesion_pair_rules_without_fallback_cutoff(self):
        no_pairs={'operation_pair_count':0,'lexical_pair_count_with_nonempty_union':0}
        self.assertTrue(cohesion_eligibility('CHD',no_pairs)['main_table_eligible'])
        self.assertFalse(cohesion_eligibility('CHD',no_pairs)['summary_eligible'])
        empty_pairs={'operation_pair_count':3,'lexical_pair_count_with_nonempty_union':0}
        self.assertFalse(cohesion_eligibility('CHD',empty_pairs)['summary_eligible'])
        self.assertTrue(cohesion_eligibility('CHM_E',empty_pairs)['summary_eligible'])
        self.assertFalse(cohesion_eligibility('CHM_E',empty_pairs,unknown_count=1)['main_table_eligible'])
        mixed=dict(operation_pair_count=1,lexical_pair_count_with_nonempty_union=1,services_with_one_operation=99)
        self.assertTrue(cohesion_eligibility('CHD',mixed)['summary_eligible'])

    def test_cohesion_support_mass(self):
        for r in records('support'):
            expected=(int(r['services_with_zero_operations'])+int(r['services_with_one_operation']))/int(r['active_service_count'])
            self.assertEqual(float(r['fallback_service_fraction']),expected)
            self.assertEqual(float(r['CHD_fallback_contribution_mass']),expected)
            self.assertEqual(int(r['named_operation_count']),int(r['typed_operation_count'])+int(r['unknown_signature_count']))

    def test_matched_population_and_induction(self):
        hard={'u':'A','v':'B','z':'A'};cover={'u':['A','B'],'v':['B'],'z':[]}
        graph={'positive_pairs':[['u','v',3],['z','v',8]]};ops={'a':{'owner_id':'u'},'b':{'owner_id':'z'}}
        m,g,o=matched_cover_inputs(hard,cover,graph,ops)
        self.assertEqual(m,{'u':'A','v':'B'});self.assertEqual(g['positive_pairs'],[['u','v',3]])
        self.assertEqual(o,{'a':{'owner_id':'u'}})
        for r in records('matched'):
            self.assertEqual(r['graph_fingerprint'],r['overlap_induced_graph_fingerprint'])
            self.assertEqual(r['operation_evidence_fingerprint'],r['overlap_operation_evidence_fingerprint'])

    def test_supplied_overlap_definitions_and_onehot(self):
        g={'positive_pairs':[['u','v',5]]};v=overlap_conventions({'u':['A','B'],'v':['B','C']},g)
        self.assertAlmostEqual(v['colocation_v23']['SM'],1/12)
        self.assertEqual(v['colocation_v23']['Static_ICP'],0)
        self.assertEqual(v['caller_replica']['Static_ICP'],.5)
        self.assertEqual(v['replication_eval']['Static_ICP'],.25)
        for cover in [{'u':['A'],'v':['B']},{'u':['A'],'v':['A'],'z':['B']}]:
            oh=overlap_conventions(cover,g)
            self.assertEqual(oh['colocation_v23'],oh['caller_replica'])
            self.assertEqual(oh['colocation_v23'],oh['replication_eval'])

    def test_affinity_free_order_is_recorded_not_lexicographic(self):
        owners={'a':'u','b':'u','c':'v'};native={'a':'10','b':'2','c':'2'}
        first,s=plurality_order(owners,native,['10','2'])
        last,t=plurality_order(dict(reversed(list(owners.items()))),native,['10','2'],True)
        self.assertEqual(first,{'u':'10','v':'2'});self.assertEqual(last,{'u':'2','v':'2'})
        self.assertEqual(s['moved_callable_count'],1);self.assertEqual(s['moved_callable_count'],t['moved_callable_count'])
        self.assertEqual(s['affinity_resolved_ties'],0)



if __name__=='__main__':unittest.main()
