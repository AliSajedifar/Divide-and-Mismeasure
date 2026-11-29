import unittest
from mono2micro_eval.adapters.hierdec import read as hierarchy
from mono2micro_eval.mapping import bind,collision_memberships
from mono2micro_eval.contracts import Candidate, InputError, digest
from mono2micro_eval.adapters.data_centric import ordinal_memberships, preserved_digest

class Store:
    def __init__(self,data):self.data=data
    def read(self,key):return self.data[key['path'] if isinstance(key,dict) else key]
    def json(self,key,with_observation=False):
        value=self.read(key)
        return (value, {'observed_sha256':'fixture-receipt'}) if with_observation else value

class ReaderTests(unittest.TestCase):
    def test_actual_preservation_digest_basis_and_ordinals(self):
        from mono2micro_eval.contracts import digest
        source=b'Same: first\nSame: second\n';sha=digest(source)
        axis=[{'native_row_ordinal':i,'node_id':i,'display_name':'same','source_row_text':text,'source_row_sha256':preserved_digest(text),'source_row_identity':{'file_sha256':sha,'row_ordinal':i}} for i,text in enumerate(source.decode().splitlines(keepends=True))]
        partition=[[0,0],[1,1]]
        trials={'schema':'louvain-trial-partitions-v1','axis':axis,'node_axis_sha256':preserved_digest(axis),'graph_sha256':'bound-graph','source':{'sha256':sha},'selected_trial_index':0,'trials':[{'partition':partition}]}
        side={'schema':'selected-source-assignment-v1','rows':[dict(row,selected_source_group_id=i) for i,row in enumerate(axis)],'node_axis_sha256':preserved_digest(axis),'graph_sha256':'bound-graph','native_row_source':{'sha256':sha},'selected_trial_index':0,'selected_partition_sha256':preserved_digest(partition)}
        result=ordinal_memberships(side,trials,source,[('same','0',None),('same','1',None)])
        self.assertEqual(result,[('same','0',0),('same','1',1)])
        side['rows'][1]['source_row_text']='Changed'
        with self.assertRaises(InputError):ordinal_memberships(side,trials,source,[])

    def test_selected_retry_uses_the_effective_file(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from mono2micro_eval.adapters.selection import select_attempt
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = dict(directory=str(root/'attempt-1'), number=1, completed=True)
            second = dict(directory=str(root/'attempt-2'), number=2, completed=True)
            row = dict(route='LOCAL', effective_result={'path':str(root/'attempt-2/result.json')},
                       physical_attempts=[first, second])
            self.assertEqual(select_attempt(row)['number'], 2)
            row['physical_attempts'].reverse()
            self.assertEqual(select_attempt(row)['number'], 2)
            second['completed'] = False
            with self.assertRaisesRegex(InputError, 'SELECTED_ATTEMPT_INCOMPLETE'):
                select_attempt(row)
            row['physical_attempts'].append(dict(directory=str(root), completed=True))
            with self.assertRaisesRegex(InputError, 'SELECTED_ATTEMPT_CONTAINMENT'):
                select_attempt(row)

    def test_identified_cut_without_terminal_representative(self):
        run={'artifacts':{'assignment':'csv','metadata':'meta','completion':'done'}}
        store=Store({'csv':b'layer number,A,B\nlayer 0,0,1\nlayer 1,0,0\n','meta':{'clustering_hps':{'atoms':['A','B']}},'done':{'status':'INTERRUPTED','exit_code':1}})
        cuts=hierarchy(run,store)
        self.assertEqual(len(cuts),2);self.assertTrue(all(not c.representative and not c.issues for c in cuts))
        store.data['done']={'status':'COMPLETED','exit_code':0}
        self.assertFalse(hierarchy(run,store)[-1].representative)
        store.data['meta'].update(hyperparameters={'sum': {'epsilon': .05}})
        store.data['meta']['clustering_hps'].update(strategy='alternating_epsilon', epsilon_step=.05)
        self.assertTrue(hierarchy(run,store)[-1].representative)

    def test_binding_permutation_noise_and_conflict(self):
        rows=[{'native_key':'A','native_ordinal':0,'canonical_entity_id':'ID-A','mapping_status':'EXACT'},{'native_key':'B','native_ordinal':1,'canonical_entity_id':'ID-B','mapping_status':'EXACT'}]
        for row in rows:row.update(record_role='NATIVE')
        run={'method_id':'msextractor','binding':{'kind':'r10-ledger','records':rows}}
        ev={'units':{'TYPE':{'ID-A','ID-B'}}}
        c=Candidate('x',[('A',None,0),('B','0',1)])
        result=bind(c,run,ev,None);self.assertEqual(result['membership'],{'ID-B':'0'});self.assertEqual(result['unassigned'],{'ID-A'})
        bad=bind(Candidate('bad',[('B','0',0),('A','1',1)]),run,ev,None)
        self.assertTrue(any(i['reason_code']=='NATIVE_AXIS_ALIGNMENT_MISMATCH' for i in bad['issues']))
        dup=bind(Candidate('dup',[('A','0',None),('A','0',None),('B','1',None)]),run,ev,None)
        self.assertEqual(dup['duplicate_memberships'],1)

    def test_bounded_invariance_requires_proof_and_same_service(self):
        rows=[{'native_key':'same','native_ordinal':0,'canonical_entity_id':'A'},{'native_key':'same','native_ordinal':1,'canonical_entity_id':'B'}]
        receipt={'policy_id':'same_service_collision_v1','producer_property':'COMPLETE_AT_MOST_ONCE_ROW_EMISSION','premises':[{'path':'premise','sha256':digest(b'bound source')}],'graph':'graph','closure_decisions':'decisions'}
        store=Store({'receipt':receipt,'premise':b'bound source','graph':{'nodes':[0,1]},'decisions':{'records':[{'native_key':'same','candidate_native_rows':[0,1],'assignment_ordinal':i,'native_cluster':'s','candidate_identities':[{'canonical_entity_id':'A'},{'canonical_entity_id':'B'}]} for i in range(2)]}})
        values=[('same','s',None),('same','s',None)]
        got,meta=collision_memberships(values,rows,'receipt',store)
        self.assertEqual(got,{'A':'s','B':'s'});self.assertIsNone(meta['occurrence_to_row_assignment'])
        for bad,rec in ((values,None),([('same','s',None),('same','t',None)],'receipt'),(values[:1],'receipt')):
            with self.assertRaises(InputError):collision_memberships(bad,rows,rec,store)

if __name__=='__main__':unittest.main()
