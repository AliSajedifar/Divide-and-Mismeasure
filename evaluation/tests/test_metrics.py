import unittest
from math import log
from mono2micro_eval.metrics.structural import structural
from mono2micro_eval.metrics.cohesion import cohesion, tokens
from mono2micro_eval.metrics.reference import reference
from mono2micro_eval.metrics.size import ned
from mono2micro_eval.contracts import InputError

class MetricTests(unittest.TestCase):
    def test_ordered_density_aggregation_and_provider_direction(self):
        membership={'a':'s0','b':'s0','c':'s1'}
        edges=[('a','b',3),('a','c',2),('b','c',1)]
        result=structural(membership,edges)
        self.assertAlmostEqual(result['SM']['value'],.125-.5)
        self.assertAlmostEqual(result['ICP']['value'],((1+log(2))+(1+log(1)))/((1+log(3))+(1+log(2))+(1+log(1))))
        self.assertEqual(result['IFN']['value'],.5)
        reverse=structural(membership,[(b,a,n) for a,b,n in edges])
        self.assertEqual(reverse['SM']['value'],result['SM']['value'])
        self.assertEqual(reverse['IFN']['value'],1)
        diagonal=structural(membership,edges+[('a','a',1000)])
        self.assertEqual(diagonal,result)

    def test_structural_empty_single_and_invalid_counts(self):
        r=structural({'x':'a','y':'b'},[])
        self.assertEqual(r['SM']['value'],0);self.assertEqual(r['IFN']['value'],0)
        self.assertEqual(r['ICP']['status'],'UNDEFINED')
        r=structural({'x':'a','y':'a'},[('x','y',1)])
        self.assertEqual(r['SM']['status'],'UNDEFINED');self.assertEqual(r['ICP']['value'],0)
        for count in (True,-1,1.5,float('nan')):
            with self.assertRaises(InputError):structural({'x':'a','y':'b'},[('x','y',count)])
        with self.assertRaises(InputError):structural({'x':'a','y':'b'},[('x','y',1),('x','y',2)])

    def test_tokenizer_and_cohesion_support(self):
        for text, expected in [('getUserID',{'get','User','ID'}),('URLValue',{'URL','Value'}),('get_user',{'get','user'}),('__',set())]:
            self.assertEqual(tokens(text),expected)
        with self.assertRaises(InputError):tokens(' ')
        def ops(names):return {str(i):{'id':str(i),'name':n,'inventory_known':True,'signature_known':True,'input_atoms':[],'output_atoms':[]} for i,n in enumerate(names)}
        r=cohesion(ops(['alpha','beta']),{'0':'s','1':'s'},{'s','zero'})
        self.assertEqual(r['value'],.5);self.assertEqual(r['support']['services_with_zero_operations'],1)
        r=cohesion(ops(['__','__']),{'0':'s','1':'s'},{'s'})
        self.assertEqual(r['status'],'VALUE');self.assertEqual(r['value'],1);self.assertIn('NO_LEXICAL_EVIDENCE',r['evidence_flags'])
        r=cohesion(ops(['__','__']),{'0':'s','1':'s'},{'s'},True)
        self.assertEqual(r['value'],1)
        r=cohesion(ops(['x']),{'0':'s'},{'s'})
        self.assertIsNone(r['reason_code']);self.assertEqual(r['value'],1);self.assertIn('NO_COMPARABLE_OPERATION_PAIRS',r['evidence_flags'])
        x=ops(['x']);x['0']['signature_known']=False
        self.assertEqual(cohesion(x,{'0':'s'},{'s'},True)['status'],'UNAVAILABLE')
        # Exact evidence grouping must preserve multiplicities: 3 equal pairs / 6 total.
        self.assertEqual(cohesion(ops(['a','a','a','b']),{str(i):'s' for i in range(4)},{'s'})['value'],.5)

    def test_size_endpoints_and_weighting(self):
        policy = {'policy_id': 'synthetic_java_class_fixture_v1', 'semantics': 'JAVA_CLASS'}
        for n in (5,20):self.assertEqual(ned({str(i):'s' for i in range(n)},'TYPE',policy)['value'],0)
        m={};i=0
        for j,n in enumerate((6,6,6,100)):
            for _ in range(n):m[str(i)]=str(j);i+=1
        self.assertEqual(ned(m,'TYPE',policy)['value'],100/118)
        self.assertEqual(ned(m,'EXECUTABLE')['reason_code'],'UNJUSTIFIED_SIZE_BAND_UNIT')

    def test_reference_components_and_permutations(self):
        singleton={'a':'r0','b':'r1','c':'r2'};one={k:'all' for k in singleton}
        r=reference(singleton,singleton)
        self.assertEqual(r['ARI']['value'],1);self.assertEqual(r['f1']['status'],'UNDEFINED')
        r=reference(singleton,one)
        self.assertEqual(r['precision']['status'],'UNDEFINED');self.assertEqual(r['recall']['value'],0);self.assertEqual(r['f1']['value'],0)
        reverse=reference(one,singleton)
        self.assertEqual(reverse['recall']['status'],'UNDEFINED');self.assertEqual(reverse['precision']['value'],0)
        a={'a':'x','b':'x','c':'y','d':'y'};b={'a':'L','b':'L','c':'Q','d':'Q'}
        self.assertEqual(reference(a,b)['ARI']['value'],1)
        self.assertEqual(reference({'a':'x'},{'a':'r'})['ARI']['status'],'UNDEFINED')
        with self.assertRaises(InputError):reference({'a':'x'},{'b':'r'})

if __name__=='__main__':unittest.main()
