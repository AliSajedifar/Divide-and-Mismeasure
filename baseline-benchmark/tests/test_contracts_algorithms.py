import copy
import math
import unittest
from common.contracts import ContractError, integer, validate_input
from common.io import digest
from common.partition import canonical_memberships, conditioning, make_partition
from org_parent.run import run as org
from random_controls.run import allocate, balanced
from leiden_call.run import graph_edges, run as leiden
from tfidf_km_id.run import fit_text, run as kmeans
from tests.fixtures import normalized


class ContractsAlgorithms(unittest.TestCase):
    def test_exact_u_zero_root_and_sizes(self):
        d = validate_input(normalized())
        labels, _ = org(d)
        self.assertEqual(labels, ['.', 'a/common', 'b/common', 'b/common'])
        p = make_partition(d, 'ORG-PARENT', 'fixture', labels)
        self.assertEqual(p['assignments'][0]['cluster_id'], 0)
        self.assertEqual(conditioning(d, p), [2, 1, 1])
        for bad in (True, 0, 5, 2.0):
            with self.assertRaises(ContractError): integer(bad, 'K', 1, 4)
        for ids, labs in [(['a','a'],[0,1]), (['a'],[]), (['a'],[None])]:
            with self.assertRaises(ContractError): canonical_memberships(ids,labs)
        for change in ('duplicate','missing','unknown'):
            q=copy.deepcopy(p)
            if change=='duplicate': q['assignments'][1]['entity_id']='0'
            elif change=='missing': q['assignments'].pop()
            else: q['assignments'][1]['entity_id']='unknown'
            q['candidate_id']=digest({k:v for k,v in q.items() if k!='candidate_id'})
            with self.assertRaises(ContractError): conditioning(d,q)
        a,_=allocate(4,balanced(4,3),0)
        b,_=allocate(4,balanced(4,3),0)
        self.assertEqual(a,b)
        self.assertEqual(sorted(__import__('collections').Counter(a).values()),[1,1,2])

    def test_reciprocity_and_isolates(self):
        d=normalized()
        self.assertEqual(graph_edges(d),{(0,1):2,(1,2):1})
        labels,diag=leiden(d,0)
        self.assertEqual(len(labels),4)
        self.assertNotIn(labels[3],labels[:3])
        self.assertEqual(diag['n_isolates'],1)
        d['calls']['edges']=[]
        labels,diag=leiden(d,0)
        self.assertEqual(labels,list(range(4)))
        self.assertTrue(diag['degenerate'])

    def test_manual_tfidf_zero_and_duplicates(self):
        d=normalized()
        matrix,vocab=fit_text(d)
        self.assertEqual(vocab,['alpha','beta'])
        a=(1+math.log(2))*(math.log(5/4)+1)
        b=math.log(5/2)+1
        self.assertAlmostEqual(matrix[0,0],a/math.sqrt(a*a+b*b))
        self.assertAlmostEqual(matrix[0,1],b/math.sqrt(a*a+b*b))
        self.assertEqual(matrix[2].nnz,0)
        self.assertEqual((matrix[1]-matrix[3]).nnz,0)
        labels,diag=kmeans(matrix,4,0)
        self.assertEqual(len(labels),4)
        self.assertTrue(diag['degenerate'])
        self.assertEqual(len(set(labels)),3)
