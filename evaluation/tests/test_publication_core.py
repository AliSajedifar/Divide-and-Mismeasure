"""Production-path publication convention and evidence-completion fixtures."""
import json
import unittest
from copy import deepcopy

from mono2micro_eval.contracts import stable
from mono2micro_eval.metrics.structural import structural
from mono2micro_eval.metrics.cohesion import cohesion
from mono2micro_eval.publication_metrics import chm_e, complete_signature, publication_structural, signature_serialization
from mono2micro_eval.publication_evidence import collect_calls, signature_facts


class PublicationCoreTests(unittest.TestCase):
    def graph(self, edges):
        return dict(available=True, valid=True, complete=True, positive_pairs=edges, count_mode='CALLSITE_TARGET_ENTITY')

    def test_positive_weight_exact_parity(self):
        m={'a':'0','b':'0','c':'1'};edges=[['a','b',7],['b','c',2]]
        actual=publication_structural(m,self.graph(edges),set(m))
        for f,r in structural(m,edges).items(): self.assertEqual(actual[f]['value'],r['value'])

    def test_zero_only_with_complete_valid_graph(self):
        m={'a':'0','b':'1'};graph=self.graph([])
        result=publication_structural(m,graph,m)['ICP']
        self.assertEqual(result['value'],0.0)
        self.assertEqual(result['support']['total_weight'],0)
        self.assertIn('ZERO_OBSERVED_CALL_WEIGHT_CONVENTION',result['evidence_flags'])
        for bad in [None,dict(graph,available=False),dict(graph,complete=False),dict(graph,valid=False),self.graph([['a','missing',1]]),self.graph([['a','b',-1]])]:
            self.assertNotEqual(publication_structural(m,bad,m)['ICP']['status'],'VALUE')

    def op(self,oid,**kwargs):return dict(id=oid,inventory_known=True,signature_known=True,input_atoms=[],output_atoms=[],**kwargs)

    def test_complete_signatures_and_known_empty_parity(self):
        ops={x:self.op(x) for x in 'abc'};ops['b']['input_atoms']=['item','Map<X,Y>'];ops['b']['output_atoms']=['bool']
        m={'a':'0','b':'0','c':'1'}
        self.assertAlmostEqual(chm_e(ops,m,{'0','1'})['value'],cohesion(ops,m,{'0','1'},True)['value'],delta=1e-12)
        self.assertEqual(complete_signature(ops['a'])[:2],(set(),set()))

    def test_unknown_types_nonmatching_preserve_atoms_and_positions(self):
        ops={x:dict(id=x,inventory_known=True,signature_known=False,signature_evidence={'parameters':[{'name':'item','type':None},{'name':'arg','type':'Any'}],'returns':[None,None]}) for x in 'ab'}
        a=complete_signature(ops['a']);b=complete_signature(ops['b'])
        self.assertEqual(a[0]&b[0],{'item','arg','Any'})
        self.assertFalse(a[1]&b[1]);self.assertEqual(len(a[1]),2)
        self.assertNotEqual(a[0],set());self.assertEqual(a[2]['unknown_parameter_type_count'],1)

    def test_whole_unknown_deterministic_and_not_empty(self):
        ops={x:dict(id=x,inventory_known=True,signature_known=False) for x in 'ab'}
        m={'a':'0','b':'0'};one=chm_e(ops,m,{'0'});two=chm_e(dict(reversed(list(ops.items()))),dict(reversed(list(m.items()))),{'0'})
        self.assertEqual(one['value'],0);self.assertEqual(stable(one),stable(two));self.assertEqual(json.dumps(one,sort_keys=True),json.dumps(two,sort_keys=True))
        a=complete_signature(ops['a']);self.assertTrue(a[0]);self.assertTrue(a[1])
        self.assertEqual(stable(signature_serialization(*a[:2])),stable(signature_serialization(*complete_signature(ops['a'])[:2])))

    def test_service_macro_fallback_and_invalid_evidence(self):
        ops={'a':dict(id='a',inventory_known=True,signature_known=False)}
        r=chm_e(ops,{'a':'one'},{'one','zero'})
        self.assertEqual(r['value'],1);self.assertEqual(r['support']['services_with_zero_operations'],1)
        self.assertEqual(r['support']['services_with_one_operation'],1);self.assertEqual(r['support']['operation_pair_count'],0)
        ops['a']['signature_error']={'status':'INVALID'};self.assertEqual(chm_e(ops,{'a':'one'},{'one'})['status'],'INVALID')

    def test_explicit_looking_token_string_cannot_collide(self):
        op=dict(id='a',inventory_known=True,signature_known=False)
        a,b,_=complete_signature(op)
        literal=str(next(iter(a)))
        other=self.op('b');other['input_atoms']=[literal]
        self.assertFalse(a & complete_signature(other)[0])

    def test_structural_serialization_is_order_independent(self):
        m={'a':'0','b':'1','c':'1'};g=self.graph([['a','b',3],['b','c',2]])
        one=publication_structural(m,g,m)
        two=publication_structural(dict(reversed(list(m.items()))),dict(g,positive_pairs=list(reversed(g['positive_pairs']))),m)
        self.assertEqual(json.dumps(one,sort_keys=True),json.dumps(two,sort_keys=True))

    def test_scoped_calls_restore_real_anonymous_endpoints_only(self):
        records=[dict(invocation_id='i1',caller_id='named',target_id='anon',resolution={'status':'RESOLVED_LOCAL','target':{'stable_id':'anon'}}),
                 dict(invocation_id='i2',caller_id='named',target_id=None,resolution={'status':'UNRESOLVED'}),
                 dict(invocation_id='i3',caller_id='file-container',target_id='named',resolution={'status':'RESOLVED_LOCAL','target':{'stable_id':'named'}})]
        pairs,old,audit=collect_calls(records,{'named','anon'},{'named'},'js-conservation')
        self.assertEqual(pairs,[['named','anon',1]]);self.assertEqual(old,[])
        self.assertEqual(audit['observed_record_count'],3);self.assertEqual(audit['accepted_occurrences'],1)

    def test_js_known_empty_and_unknown_return_intake(self):
        op=dict(id='a',inventory_known=True,signature_known=False)
        fact=dict(native_kind='METHOD',parameter_ids=[],parameters=[],explicit_parameter_types=[],explicit_return_type=None,signature={})
        ready=signature_facts(op,fact,'js');a,b,count=complete_signature(ready)
        self.assertEqual(a,set());self.assertTrue(b);self.assertEqual(count['unknown_return_signature_count'],1)
        fact['native_kind']='CONSTRUCTOR';ready=signature_facts(op,fact,'js')
        self.assertEqual(complete_signature(ready)[:2],(set(),set()))

    def test_python_partial_atoms_preserved_exactly(self):
        op=dict(id='a',inventory_known=True,signature_known=False)
        fact={'signature':{'explicit_signature':{'parameter_names':['arg','tail'],'parameter_types':['Map[str, X]',None],'return_type':'None'}}}
        a,b,count=complete_signature(signature_facts(op,fact,'python'))
        self.assertTrue({'arg','tail','Map[str, X]'}<=a);self.assertEqual(b,set())
        self.assertEqual(count['unknown_parameter_type_count'],1)


if __name__=='__main__':unittest.main()
