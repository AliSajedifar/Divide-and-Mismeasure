"""Artifact, reader and packet validation."""
import copy
import json
import math
from pathlib import Path
import tempfile
import unittest
import warnings
import zipfile
from unittest.mock import patch
from mono2micro_eval.artifacts import Artifacts
from mono2micro_eval.contracts import Candidate, InputError, PROFILE, digest
from mono2micro_eval import evidence
from mono2micro_eval.adapters import data_centric, hierdec, magnet, monoembed, mo2om, msextractor
from mono2micro_eval.cli import main
from mono2micro_eval.engine import evaluate
from mono2micro_eval.mapping import bind
from mono2micro_eval.metrics.cohesion import cohesion
from mono2micro_eval.presentation import render
from mono2micro_eval.reporting import report_only

ROOT = Path(__file__).resolve().parents[1]

def put(folder, name, value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    (folder/name).write_bytes(raw)
    return name

def ordinary(folder):
    request = json.loads((ROOT/'manifests/ordinary-example-static-v1_3.json').read_bytes())
    for key in ('evidence','reference'):
        request['projects'][0][key]['path'] = str((ROOT/'manifests'/request['projects'][0][key]['path']).resolve())
    request['runs'][0]['artifacts']['assignment'] = str(ROOT/'tests/fixtures/ordinary-assignment.json')
    return request

def java_fixture():
    entities=[{'id':x,'name':x,'kind':'TYPE','inclusion_state':'INCLUDED'} for x in ('A','B','C')]
    executables=[]; declarations=[]
    for oid, owner, name, kind in (('a','A','Alpha','CONSTRUCTOR'),('b','B','Beta','CONSTRUCTOR'),('c','C','fetch','METHOD')):
        entities.append({'id':oid,'kind':'EXECUTABLE','inclusion_state':'INCLUDED','name':'<init>' if kind=='CONSTRUCTOR' else name})
        executables.append({'entity_id':oid,'owner_type_id':owner,'executable_kind':kind,'implicit':False,'origin':'HANDWRITTEN','source_parameter_types':[], 'declaration_span':{'file_id':'file','start_utf8_byte':0,'end_utf8_byte':10}})
        declarations.append({'kind':'EXECUTABLE_DETAIL','base_entity_id':oid,'name':name,'exact_name_slice':name,'return_type_syntax':'void'})
    return {'analysis':{'schema_version':'2.1','achieved_mode':'SYNTHETIC'},'repository_snapshots':[{'id':'snapshot'}], 'entities':entities,'executables':executables,'coverage':{'conserved':True,'conservation_checks':{'entity.declaration':True,'relation.invocation':True}},'invocation_sites':[],'relations':[], 'extensions':[{'namespace':'org.mono2micro.java.staticsemantics','payload':{'declarations':declarations,'coverage_families':[{'family':'declaration.EXECUTABLE_DETAIL','observed_native':3,'terminal_count':3,'emitted':3}]}}]}

class ConsolidatedTests(unittest.TestCase):
    def test_constructor_names_signature_isolation_and_observed_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); data=java_fixture(); put(folder,'java.json',data)
            raw=(folder/'java.json').read_bytes(); put(folder,'done.json',{'canonicalSha256':digest(raw),'outcome':'SUCCESS'})
            project={'source_snapshot_id':'snapshot','evidence_format':'java-canonical-2.1','completion':'done.json'}
            with zipfile.ZipFile(folder/'java.zip','w') as z: z.writestr('payload.json',raw)
            baseline=None
            for ref in ('java.json',{'path':'java.json','sha256':digest(raw)}, {'path':'java.json'}, {'path':'java.json','member':None}, {'path':'java.zip','member':'payload.json'}):
                ev=evidence.load(dict(project,evidence=ref),Artifacts(folder))
                self.assertEqual(cohesion(ev['operations'],{'a':'s','b':'s','c':'t'},{'s','t'})['value'],.5)
                self.assertEqual(cohesion(ev['operations'],{'a':'s','b':'s','c':'t'},{'s','t'},True)['value'],1)
                self.assertEqual(len(ev['operations']),3); self.assertEqual(ev['graphs']['TYPE'],[])
                if baseline is None: baseline=ev['fingerprints']
                else: self.assertEqual(ev['fingerprints'],baseline)
            project.update(evidence='java.json',inventory_complete=True); project.pop('completion')
            for state in ('missing','conflict','signature','method-only'):
                changed=copy.deepcopy(data); detail=changed['extensions'][0]['payload']['declarations'][0]
                if state=='missing': detail.pop('name')
                elif state=='conflict': detail['exact_name_slice']='Other'
                elif state=='signature': changed['extensions'][0]['payload']['coverage_families']=[]
                else:
                    changed['executables']=[x for x in changed['executables'] if x['executable_kind']=='METHOD']; changed['entities']=[x for x in changed['entities'] if x['id'] not in ('a','b')]; changed['extensions']=[]
                put(folder,'java.json',changed); ev=evidence.load(project,Artifacts(folder))
                members={oid:('t' if oid=='c' else 's') for oid in ev['operations']}
                chd=cohesion(ev['operations'],members,set(members.values())); chm=cohesion(ev['operations'],members,set(members.values()),True)
                self.assertEqual(chd['status'],{'missing':'UNAVAILABLE','conflict':'INVALID','signature':'VALUE','method-only':'VALUE'}[state])
                if state in ('missing','conflict'):
                    self.assertEqual(chm['value'],1); self.assertEqual(ev['fingerprints']['CHM'],baseline['CHM']); self.assertNotEqual(ev['fingerprints']['CHD'],baseline['CHD'])
                if state=='signature': self.assertEqual(chd['value'],.5); self.assertEqual(chm['status'],'UNAVAILABLE'); self.assertEqual(ev['fingerprints']['CHD'],baseline['CHD'])
                if state=='method-only': self.assertEqual(ev['operations']['c']['name'],'fetch')

    def test_java_digest_findings_continue_independent_project(self):
        for bad in ('expected','receipt'):
            with self.subTest(bad=bad), tempfile.TemporaryDirectory() as tmp:
                folder=Path(tmp); request=ordinary(folder); put(folder,'java.json',java_fixture()); sha=digest((folder/'java.json').read_bytes())
                put(folder,'done.json',{'canonicalSha256':'0'*64 if bad=='receipt' else sha,'outcome':'SUCCESS'})
                project={'subject_id':'java','source_snapshot_id':'snapshot','evidence_format':'java-canonical-2.1','evidence':{'path':'java.json','sha256':'0'*64 if bad=='expected' else sha},'completion':'done.json'}
                request['projects'].insert(0,project); run=copy.deepcopy(request['runs'][0]); run.update(subject_id='java',run_id='bad-java'); request['runs'].insert(0,run)
                put(folder,'request.json',request); self.assertEqual(evaluate(folder/'request.json',folder/'out'),3)
                packet=json.loads((folder/'out/manifest.json').read_bytes()); self.assertEqual(packet['processing_state'],'COMPLETED'); self.assertEqual(packet['runs'][1]['result_count'],10)
                self.assertEqual(packet['runs'][0]['issue']['reason_code'],'ARTIFACT_DIGEST_MISMATCH' if bad=='expected' else 'COMPLETION_DIGEST_MISMATCH')

    def test_archive_identity_ambiguity_and_alias_positive_controls(self):
        raw=b'{"x":1}'; sha=digest(raw)
        cases=[('duplicate-payload',{}, [('x',raw),('x',raw)],'x'),('duplicate-manifest',{}, [('MANIFEST.json',b'{}'),('x',raw)],'x'),('logical-conflict',{'logical_files':[{'name':'a','payload':'x'},{'name':'a','payload':'y'}]}, [('x',raw),('y',raw)],'a'),('digest-conflict',{'payloads':[{'path':'x','sha256':sha},{'path':'x','sha256':'0'*64}]}, [('x',raw)],'x'),('size-conflict',{'payloads':[{'path':'x','bytes':len(raw)},{'path':'x','bytes':999}]}, [('x',raw)],'x'),('alias-conflict',{'aliases':[{'name':'a','target':'x'},{'name':'a','target':'y'}]}, [('x',raw),('y',raw)],'a')]
        with tempfile.TemporaryDirectory() as tmp, warnings.catch_warnings():
            warnings.simplefilter('ignore',UserWarning); folder=Path(tmp)
            for name,manifest,entries,member in cases:
                with self.subTest(case=name):
                    with zipfile.ZipFile(folder/'bad.zip','w') as z:
                        z.writestr('MANIFEST.json',json.dumps(manifest))
                        for path,value in entries: z.writestr(path,value)
                    with self.assertRaisesRegex(InputError,'AMBIGUOUS_ARCHIVE'): Artifacts(folder).read({'path':'bad.zip','member':member,'sha256':sha})
            with zipfile.ZipFile(folder/'good.zip','w') as z:
                z.writestr('MANIFEST.json',json.dumps({'payloads':[{'path':'x','sha256':sha,'bytes':len(raw)}], 'aliases':[{'name':'a','target':'x'},{'name':'b','target':'x'}], 'logical_files':[{'name':'unrelated','payload':'q'},{'name':'unrelated','payload':'r'}]})); z.writestr('x',raw)
            store=Artifacts(folder)
            for member in ('x','a','b'): self.assertEqual(store.read({'path':'good.zip','member':member}),raw)

    def test_optional_text_and_duplicate_groups(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); put(folder,'a.txt',b'cluster: 0\nA\n'); put(folder,'stage',b'\xff'); store=Artifacts(folder)
            for ref in ('stage',{'path':'stage'},{'path':'stage','member':None}):
                run={'artifacts':{'assignment':'a.txt','table_stages':[ref]}}
                self.assertEqual(data_centric.read(run,store)[0].memberships,[('A','0',None)])
                self.assertEqual(run['_auxiliary_findings'][0]['reason_code'],'INVALID_TEXT_ENCODING')
                self.assertEqual(run['_auxiliary_findings'][0]['scope'],'TABLE_STAGE')
            put(folder,'stage',b'valid'); self.assertEqual(data_centric.read({'artifacts':{'assignment':'a.txt','table_stages':[{'path':'stage','member':None}]}},Artifacts(folder))[0].memberships,[('A','0',None)])
            put(folder,'a.txt',b'cluster: 0\nA\ncluster: 0\nB\n')
            with self.assertRaisesRegex(InputError,'DUPLICATE_NATIVE_GROUP'): data_centric.read({'artifacts':{'assignment':'a.txt'}},Artifacts(folder))
            put(folder,'ms.json',{'level':'class','partitions':[{'name':'a','classes':['A']},{'name':'a','classes':['B']}]})
            with self.assertRaisesRegex(InputError,'DUPLICATE_NATIVE_GROUP'): msextractor.read({'artifacts':{'assignment':'ms.json'}},Artifacts(folder))
            put(folder,'mo.json',{'microservices':[[0,0]]}); put(folder,'axis.json',{'A':{}})
            c=mo2om.read({'artifacts':{'assignment':'mo.json','axis':'axis.json'}},Artifacts(folder))[0]
            bound=bind(c,{'method_id':'mo2om'},{'units':{'TYPE':{'A'}}},None)
            self.assertFalse(bound['issues']); self.assertEqual(bound['duplicate_memberships'],1); self.assertEqual(bound['membership'],{'A':'0'})
            self.assertEqual(c.metadata['native_grammar_observations'][0]['labels'],[0,0])

    def test_reader_dependency_boundaries_and_candidate_continuation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); put(folder,'ms',{'level':'class','partitions':[]}); put(folder,'ms-axis',{'entries':[]}); put(folder,'check',{'class_calls.parquet':{}})
            put(folder,'me',[{'names':['A'],'clusters':[0]}]); put(folder,'runtime',[]); put(folder,'mo',{'microservices':[]}); put(folder,'dc',b'cluster: 0\nA\n'); put(folder,'side',{}); put(folder,'axis', [{'canonical_id':'a'}])
            cases=[(msextractor,{'assignment':'ms','axis':'ms-axis'},'UNAVAILABLE'),(msextractor,{'assignment':'ms','axis':'ms-axis','axis_check':'check'},'UNAVAILABLE'),(mo2om,{'assignment':'mo'},'UNAVAILABLE'),(monoembed,{'assignment':'me','runtime_rows':'runtime'},'UNAVAILABLE'),(data_centric,{'assignment':'dc','selected_source_assignment':'side'},'INVALID'),(data_centric,{'assignment':'dc','native_row_source':'dc'},'UNAVAILABLE')]
            for reader,artifacts,status in cases:
                with self.subTest(reader=reader.__name__,artifacts=artifacts), self.assertRaises(InputError) as raised: reader.read({'artifacts':artifacts},Artifacts(folder))
                self.assertEqual(raised.exception.status,status)
            put(folder,'hard',{'k':2,'node_axis_sha256':digest((folder/'axis').read_bytes()),'labels':[0]}); put(folder,'rb',{'selected_k':2,'candidates':[{}, {'k':True},{'k':1},{'k':2,'artifact':'hard'}]}); put(folder,'selected',b'a\n')
            run={'artifacts':{'assignment':'selected','axis':'axis','readback':'rb'}}; candidates=magnet.read(run,Artifacts(folder))
            self.assertEqual([c.candidate_id for c in candidates],['k-1','k-2']); self.assertEqual(candidates[0].issues[0]['status'],'UNAVAILABLE'); self.assertTrue(candidates[1].representative)
            self.assertEqual(len(run['_auxiliary_findings']),2)
            with self.assertRaisesRegex(InputError,'BINDING_ARTIFACT_NOT_AVAILABLE'): bind(Candidate('x',[]),{'binding':{'kind':'preserved-axis-v1'}},{'units':{'TYPE':set()}},Artifacts(folder))

    def test_monoembed_fit_is_selected_candidate_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); put(folder,'a',[{'names':['A','B'],'clusters':[0,0]},{'names':['A','B'],'clusters':[0,1]}]); put(folder,'fit',{'labels':[0,1]})
            base={'artifacts':{'assignment':'a','selection':'fit'}}
            for index in (1,None,True,9):
                run=copy.deepcopy(base)
                if index is not None: run['selected_index']=index
                candidates=monoembed.read(run,Artifacts(folder)); self.assertTrue(all(not c.issues for c in candidates))
                self.assertEqual([i for i,c in enumerate(candidates) if c.representative],[1] if type(index) is int and index==1 else [])
                self.assertIsNone(candidates[0].metadata['ap_outcome'])
            run=dict(base,selected_index=0); candidates=monoembed.read(run,Artifacts(folder))
            self.assertEqual(candidates[0].issues[0]['reason_code'],'NATIVE_SELECTION_MISMATCH'); self.assertFalse(candidates[1].issues)

    def test_hierarchy_missing_selection_blank_lines_and_noise(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); put(folder,'a',b'layer number,A,B\n\nlayer 0,0,1\nlayer 1,0,0\n\n'); put(folder,'done',{'status':'COMPLETED','exit_code':0})
            valid={'clustering_hps':{'atoms':['A','B'],'strategy':'alternating_epsilon','epsilon_step':.05},'hyperparameters':{'sum':{'epsilon':.05}}}
            for metadata,status in (({},'UNAVAILABLE'),({'clustering_hps':{}},'UNAVAILABLE'),({'clustering_hps':[]},'INVALID'),(valid,None)):
                put(folder,'meta',metadata); run={'artifacts':{'assignment':'a','metadata':'meta','completion':'done'}}; cuts=hierdec.read(run,Artifacts(folder))
                self.assertEqual(len(cuts),2); self.assertTrue(all(not c.issues for c in cuts)); self.assertEqual(cuts[-1].representative,status is None)
                if status: self.assertEqual(run['_auxiliary_findings'][0]['status'],status)
            put(folder,'a',b'layer number,A,B\nlayer 0,0,1\nlayer 1,-1,0\n')
            for include,status in ((None,'UNAVAILABLE'),(False,'INVALID'),(True,None)):
                meta=copy.deepcopy(valid)
                if include is not None: meta['clustering_hps']['include_outliers']=include
                put(folder,'meta',meta); cuts=hierdec.read(run,Artifacts(folder))
                self.assertEqual(cuts[-1].issues[0]['status'] if cuts[-1].issues else None,status)
            put(folder,'a',b'layer number,A,B\nlayer 0,0,1\n,,\n'); cuts=hierdec.read(run,Artifacts(folder)); self.assertEqual(len(cuts),2); self.assertTrue(cuts[-1].issues)

    def test_missing_collision_is_unavailable_and_graph_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); request=ordinary(folder); request['metrics']=['CHD']; request['runs'][0].update(method_id='data-centric',native_format_id='data-centric-v1')
            put(folder,'dc',b'cluster: 0\nsame\nsame\n'); request['runs'][0]['artifacts']={'assignment':'dc'}
            records=[{'native_key':'same','native_ordinal':i,'canonical_entity_id':'tree:'+v,'mapping_status':'EXACT','record_role':'NATIVE','native_axis_kind':'SOURCE_NATIVE_ROW'} for i,v in enumerate('AB')]
            request['runs'][0]['binding']={'kind':'r10-ledger','records':records}; put(folder,'request',request)
            self.assertEqual(main(['evaluate','--manifest',str(folder/'request'),'--out',str(folder/'out')]),0)
            packet=json.loads((folder/'out/manifest.json').read_bytes()); self.assertEqual([x['reason_code'] for x in packet['findings']],['COLLISION_MEMBERSHIP_PROOF_MISSING'])
            self.assertNotIn('0 / 4', (folder/'out/report.html').read_text(encoding='utf-8'))
            for graph_state in ('absent', 'unavailable', 'unsupported', 'valid'):
                for invalid_identity in (False, True):
                    with self.subTest(graph=graph_state, invalid_identity=invalid_identity):
                        request=ordinary(folder); data=json.loads((ROOT/'tests/fixtures/ordinary-evidence.json').read_bytes())
                        if graph_state=='absent': data['graphs']={}
                        elif graph_state=='unavailable': data['graphs']['TYPE']['available']=False
                        elif graph_state=='unsupported': data['graphs']['TYPE']['count_mode']='UNSUPPORTED'
                        # Optional signature faults must not contaminate graph metrics.
                        data['operations'][0]['signature_known']=False
                        data['operations'][1]['signature_known']='invalid'
                        put(folder,'evidence',data); request['projects'][0]['evidence']='evidence'
                        request['metrics']=['SM','ICP','IFN']
                        assignment=json.loads((ROOT/'tests/fixtures/ordinary-assignment.json').read_bytes())
                        if invalid_identity: assignment['partitions'][0]['classes'].append('unknown')
                        put(folder,'assignment',assignment); request['runs'][0]['artifacts']['assignment']='assignment'
                        put(folder,'request',request); out=folder/f'graph-{graph_state}-{invalid_identity}'
                        self.assertEqual(evaluate(folder/'request',out),3 if invalid_identity else 0)
                        packet=json.loads((out/'manifest.json').read_bytes())
                        rows=[json.loads(line) for line in (out/'results.jsonl').read_text().splitlines()]
                        for row in rows:
                            self.assertEqual(row['status'],'INVALID' if invalid_identity else 'VALUE' if graph_state=='valid' else 'UNAVAILABLE')
                            if invalid_identity:
                                self.assertEqual(row['reason_code'],'UNRESOLVED_NATIVE_ID')
                                self.assertIsNone(row['value']); self.assertIsNone(row['raw_value'])
                                self.assertEqual(packet['views'][row['view_id']]['scored_count'],0)
                                self.assertFalse(row['summary_eligible'])
                                if graph_state!='valid':
                                    reason='UNSUPPORTED_COUNT_MODE' if graph_state=='unsupported' else 'CALL_GRAPH_NOT_AVAILABLE'
                                    self.assertIn({'status':'UNAVAILABLE','reason_code':reason},[{k:i[k] for k in ('status','reason_code')} for i in row['support']['issues']])
                        if not invalid_identity and graph_state=='valid':
                            by={r['family']:r for r in rows}
                            self.assertEqual(by['SM']['value'],.125); self.assertEqual(by['IFN']['value'],.5)
                            self.assertAlmostEqual(by['ICP']['value'],(1+math.log(2))/(3+math.log(2)+math.log(3)))

    def test_phase_exit_codes_request_identity_and_report_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); request=ordinary(folder); put(folder,'request',request); raw=(folder/'request').read_bytes()
            out=folder/'out'; replay=folder/'replay'; replay.write_text('historical')
            args=['evaluate','--manifest',str(folder/'request'),'--out',str(out)]
            self.assertEqual(main(args+['--replay',str(replay)]),2); self.assertFalse(out.exists())
            for target in (out,out/'inside',folder):
                self.assertEqual(main(args+['--replay',str(target)]),2); self.assertFalse(out.exists())
            self.assertEqual(main(['evaluate','--manifest',str(folder/'missing'),'--out',str(out)]),2); self.assertFalse(out.exists())
            self.assertEqual(main(args+['--candidate-scope','all-exported','--run',request['runs'][0]['run_id']]),0)
            packet=json.loads((out/'manifest.json').read_bytes()); self.assertEqual(packet['request_artifact']['observed_sha256'],digest(raw)); self.assertEqual(packet['request_artifact']['observed_bytes'],len(raw)); self.assertEqual(packet['effective_options']['candidate_scope'],'all-exported')
            self.assertEqual(main(args),2); self.assertEqual(main(['report','--results',str(folder/'missing'),'--out',str(folder/'report')]),2)
            self.assertEqual(main(['report','--results',str(out),'--out',str(replay)]),2)
            with patch('mono2micro_eval.engine.structural',side_effect=RuntimeError('internal')):
                self.assertEqual(main(['evaluate','--manifest',str(folder/'request'),'--out',str(folder/'internal')]),1)
            self.assertEqual(json.loads((folder/'internal/manifest.json').read_bytes())['processing_state'],'INTERRUPTED')
            original_open = Path.open
            def fail_output(path, mode='r', *args, **kwargs):
                if path == folder/'write' and mode == 'x':
                    raise OSError('write failure')
                return original_open(path, mode, *args, **kwargs)
            with patch.object(Path, 'open', fail_output):
                self.assertEqual(main(['report','--results',str(out),'--out',str(folder/'write')]),1)
            rows=[json.loads(line) for line in (out/'results.jsonl').read_text().splitlines()]; html=render(packet,rows)
            self.assertIn('Constructor source-name mapping is corrected',html); self.assertIn('Secondary size',html); self.assertIn('OPERATION population',html)
            for key in ('request_artifact','effective_options','chd_name_policy'): packet.pop(key)
            packet['profile_id'] = 'mono2micro_static_candidate_v1.2'  # Synthetic historical render fixture.
            packet['profile_version'] = '1.2'
            put(out,'manifest.json',packet)
            for row in rows:
                row.pop('profile_id')  # Historical rows carry only the version.
                row['profile_version'] = '1.2'
            (out/'results.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
            with patch('mono2micro_eval.evidence.load',side_effect=AssertionError('No raw input')): report_only(out,folder/'older.html')
            html=(folder/'older.html').read_text(encoding='utf-8'); self.assertIn('no correction is backfilled',html); self.assertNotIn('Earlier 0.2.1 Java CHD values',html)

    def test_collision_observation_groups_and_malformed_proof(self):
        from mono2micro_eval.mapping import collision_memberships
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); put(folder,'premise',b'raw proof premise'); put(folder,'graph',{'nodes':[0,1]})
            identities=[{'canonical_entity_id':x} for x in ('A','B')]
            put(folder,'decisions',{'records':[{'native_key':'same','candidate_native_rows':[0,1],'assignment_ordinal':i,'native_cluster':'s','candidate_identities':identities} for i in range(2)]})
            proof={'policy_id':'same_service_collision_v1','producer_property':'COMPLETE_AT_MOST_ONCE_ROW_EMISSION','premises':[{'path':'premise','sha256':digest(b'raw proof premise')}],'graph':'graph','closure_decisions':'decisions'}
            put(folder,'proof',proof); receipt_hash=digest((folder/'proof').read_bytes())
            rows=[{'native_key':'same','native_ordinal':i,'canonical_entity_id':x} for i,x in enumerate(('A','B'))]
            memberships,meta=collision_memberships([('same','s',None)]*2,rows,'proof',Artifacts(folder))
            self.assertEqual(memberships,{'A':'s','B':'s'}); self.assertEqual(meta['receipt_artifact']['observed_sha256'],receipt_hash)
            self.assertEqual(meta['receipt_artifact']['original_locator'],'proof'); self.assertIsNone(meta['occurrence_to_row_assignment'])
            self.assertEqual(meta['collision_groups'],[{'native_key':'same','candidate_source_ordinals':[0,1],'candidate_canonical_ids':['A','B'],'output_occurrence_ordinals':[0,1],'common_service':'s'}])
            for value in ({},dict(proof,premises=[{}]),dict(proof,graph=[])):
                put(folder,'proof',value)
                with self.assertRaises(InputError): collision_memberships([('same','s',None)]*2,rows,'proof',Artifacts(folder))

if __name__ == '__main__': unittest.main()
