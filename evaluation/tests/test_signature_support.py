import copy,json,unittest
from pathlib import Path
from mono2micro_eval.publication_metrics import complete_signature,chm_e
from mono2micro_eval.source_entity import cover_measure
from mono2micro_eval.report_repair import unknown_support,select_display
from mono2micro_eval.contracts import InputError
E=Path(__file__).resolve().parent.parent

class ReportRepair(unittest.TestCase):
    def setUp(self):
        self.op=json.loads((E/'tests/fixtures/go-operation.json').read_bytes())

    def test_real_Go_witness_and_genuine_unknown_and_empty(self):
        explicit=copy.deepcopy(self.op);unknown=copy.deepcopy(explicit);unknown['signature_evidence']['parameters'][0]['type']=None
        empty=copy.deepcopy(explicit);empty['signature_evidence']={'parameters':[],'returns':[]}
        for op,unknown_count in [(explicit,0),(unknown,1),(empty,0)]:
            # AddPet(p *Pet) has no return. Missing types use an operation-local token.
            atoms = (set() if op is empty else {'p', ('CHM_E_UNKNOWN_V1',op['id'],'UNKNOWN_PARAMETER_TYPE',0)} if op is unknown else {'p','*Pet'})
            after=complete_signature(op)
            self.assertEqual((atoms,set()),after[:2]);self.assertEqual(after[2]['actual_unknown_operation_count'],unknown_count)
            self.assertEqual(after[2]['signature_completion_path_operation_count'],1)
            op2=copy.deepcopy(op);op2['id']='second';ops={op['id']:op,'second':op2};membership={k:'0' for k in ops}
            new=chm_e(ops,membership,['0'])
            self.assertEqual((2/3 if op is unknown else 1,'VALUE'),(new['value'],new['status']))
            self.assertEqual(new['support']['unknown_operation_count'],unknown_count*2)
            self.assertEqual('CONSERVATIVE_NONMATCHING_UNKNOWN_SIGNATURE_EVIDENCE' in new.get('evidence_flags',[]),bool(unknown_count))
        self.assertEqual(complete_signature(empty)[0:2],(set(),set()))

    def test_cover_unique_unknown_denominator_not_replicas(self):
        op=copy.deepcopy(self.op);op['owner_id']='a';bad=copy.deepcopy(op);bad['id']='bad';bad['owner_id']='b';bad['signature_evidence']['returns']=None
        graph=dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[['a','b',1]])
        r,_=cover_measure({op['id']:op,'bad':bad},{'a':['0','1'],'b':['1']},graph,{'a','b'})
        s=r['CHM_E']['support'];self.assertEqual(s['operation_count'],2);self.assertEqual(s['operation_membership_count'],3)
        self.assertEqual(s['unknown_operation_count'],1);self.assertEqual(s['signature_completion_path_operation_count'],2)

    def test_serialized_partial_binding_support_and_negative_parents(self):
        p=dict(result_id='full',result_fingerprint='full-fp',row_id='row',metric='CHM_E',status='UNAVAILABLE',value=None,scope_status='FULL',reason_code='INCOMPLETE_SOURCE_ASSIGNMENT',record_role='MAIN_OBLIGATION',U_assigned=8,U_base=10,source_snapshot_id='source',native_output_sha256='native',unit='TYPE',policy_id='policy',support={})
        d=dict(p,result_id='diagnostic',result_fingerprint='diag-fp',status='VALUE',value=.25,scope_status='PARTIAL',reason_code=None,record_role='ASSIGNED_ONLY_DIAGNOSTIC',support={'operation_pair_count':3})
        overlay={'diagnostic':dict(parent_result_fingerprint='diag-fp',value=.25,status='VALUE',support_delta=unknown_support({self.op['id']:self.op}),metadata_id='new-support')}
        row=dict(cohort='PetClinicC0',row_id='row',display='MAGNET-Source',CHM_E_result_id='full',CHM_E_partial_result_id='diagnostic')
        packed=json.loads(json.dumps(dict(canonical={'full':p,'diagnostic':d},overlay=overlay,row=row)))
        selected,ledger=select_display(packed['row'],'CHM_E',packed['canonical'],packed['overlay'])
        self.assertEqual(selected['support']['unknown_operation_count'],0);self.assertEqual(ledger['marker'],'p:')
        self.assertEqual(ledger['primary_status'],'UNAVAILABLE');self.assertEqual(ledger['display_result_id'],'diagnostic')
        self.assertFalse(ledger['summary_eligible']);self.assertIsNone(p['value'])
        broken=copy.deepcopy(d);broken['native_output_sha256']='different'
        with self.assertRaises(InputError):select_display(row,'CHM_E',{'full':p,'diagnostic':broken})
        chosen,_=select_display(row,'CHM_E',{'full':dict(p,reason_code='INVALID_CALL_GRAPH'),'diagnostic':d})
        self.assertEqual(chosen['result_id'],'full')

if __name__=='__main__':unittest.main()
