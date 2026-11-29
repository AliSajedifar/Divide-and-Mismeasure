import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from tests.fixtures import helper_config
from adapter.stream import Store, ingest
from adapter import python, java, go, javascript
from common.io import ROOT, write_json
from tests.fixtures import source


class Readers(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.store=Store(self.root/'scratch')
        self.config=helper_config()

    def tearDown(self):
        self.temp.cleanup()

    def test_python_test_modules_class_call_and_channel_failure(self):
        for f in (source('fa','tests/a.py','value = TargetClass()\n','python'),source('fb','tests/b.py','class TargetClass: pass\n','python')):
            self.store.add('source_files',f)
        for e in [dict(id='ma',kind='MODULE',file_id='fa'),dict(id='mb',kind='MODULE',file_id='fb'),dict(id='cl',kind='TYPE',file_id='fb',owner_id='mb')]: self.store.add('entities',e)
        call=dict(id='a1',kind='INVOKES_DECLARED',question='CALLABLE_DECLARATION',status='RESOLVED_LOCAL',completeness='COMPLETE_WITHIN_CONTEXT',unknown_remainder=False,target=dict(address_kind='ENTITY',locality='LOCAL',id='cl'),site=dict(id='s',file_id='fa',kind='CALL',span=[8,21],owner_id='ma'))
        self.store.add('relations',call)
        self.store.add('invocation_sites',dict(id='mirror'))
        entities,calls,trace,_=python.read(self.store,self.config,{})
        self.assertEqual({e['native_role'] for e in entities},{'TEST'})
        self.assertEqual(calls['edges'][0]['site_count'],1)
        self.assertEqual((calls['edges'][0]['source_id'],calls['edges'][0]['target_id']),('ma','mb'))
        self.assertTrue(all(e['lexical']['state']=='observed_nonempty' for e in entities))
        broken=copy.deepcopy(call); broken['target']['id']='absent'; broken['id']='a2'
        self.store.add('relations',broken)
        entities,calls,_,_=python.read(self.store,self.config,{})
        self.assertEqual(len(entities),2)
        # C01/C06: a claimed-local target absent from the native registry is
        # contradictory evidence, even when the other call and both modules are sound.
        self.assertEqual(calls['state_contract'], 'call-channel-state-v1.1')
        self.assertEqual(calls['state'], 'invalid')
        self.assertEqual(calls['mapping_diagnostics']['counts']['invalid'], 1)
        self.assertIn('absent', calls['reason_codes'][0])
        self.assertTrue(all(e['lexical']['state']=='observed_nonempty' for e in entities))
        self.assertEqual(calls['edges'],[])

    def test_go_receiver_file_and_import_alias(self):
        text='package demo\nimport alias "pkg"\nfunc First(){ Value() }\n'
        for f in (source('fa','tests/a.go',text,'go'),source('fb','b.go','package demo\nfunc Value(){}','go')):
            self.store.add('file',dict(id=f.pop('id'),family='file',data=f))
        self.store.add('declaration',dict(id='target',family='declaration',data=dict(file=dict(id='fb',scope='LOCAL'),owner=dict(id='receiver-in-fa'),kind='METHOD')))
        def occ(i,kind,start,end,**kw):
            self.store.add('occurrence',dict(id=i,family='occurrence',data=dict(kind=kind,file=dict(id='fa',scope='LOCAL'),span=dict(start=start,end=end,file=dict(id='fa',scope='LOCAL')),**kw)))
        occ('import','IMPORT',13,31)
        for name,role in [('demo','PACKAGE'),('alias','DECLARATION'),('First','DECLARATION'),('Value','USE')]:
            start=text.index(name);occ(name,'IDENTIFIER',start,start+len(name),source_text=name,role=role)
        occ('call','CALL',44,51,binding=dict(status='BOUND',target=dict(scope='LOCAL',id='target')),dispatch=dict(kind='INTERFACE',status='UNKNOWN'))
        entities,calls,_,_=go.read(self.store,self.config,{})
        self.assertEqual(calls['edges'][0]['target_id'],'fb')
        self.assertEqual(next(e for e in entities if e['id']=='fa')['lexical']['tokens'],{'first':1,'value':1})
        self.assertEqual(len(entities),2)

    def test_java_nested_calls_and_method_reference(self):
        text='class Outer { class Inner { void invoke(){ invoke(); } } }'
        file=source('f','Main.java',text,'java');file['source_root_id']='sr'
        self.store.add('source_files',file)
        self.store.add('source_roots',dict(id='sr',build_unit_id='bu'))
        self.store.add('build_units',dict(id='bu',compiler_level='21',compiler_options={}))
        def span(a,b): return dict(file_id='f',start_utf8_byte=a,end_utf8_byte=b,start_original_byte=a,end_original_byte=b)
        for e in [dict(id='outer',kind='TYPE',span=span(0,len(text))),dict(id='inner',kind='TYPE',owner_id='outer',span=span(14,len(text)-2)),dict(id='method',kind='EXECUTABLE',owner_id='inner',span=span(28,53))]:
            self.store.add('entities',dict(file_id='f',inclusion_state='INCLUDED',**e))
        declared=dict(status='RESOLVED_LOCAL',target=dict(reference_kind='LOCAL',stable_id='method'))
        for i,kind in [('call','METHOD_CALL'),('ref','METHOD_REFERENCE')]:
            self.store.add('invocation_sites',dict(id=i,kind=kind,file_id='f',caller_id='method',span=span(42,50),declared_target=declared))
            self.store.add('relations',dict(id='r'+i,kind='INVOKES_DECLARED',site_id=i,source_id='method',target_reference=declared['target'],declared_target=declared))
        entities,calls,_,_=java.read(self.store,self.config,{})
        self.assertEqual(calls['edges'],[dict(source_id='inner',target_id='inner',site_count=1,context_ids=[])])
        self.assertEqual(calls['exclusions']['noncall_site'],1)
        self.assertEqual(next(e for e in entities if e['id']=='inner')['lexical']['tokens']['invoke'],2)
        self.assertNotIn('invoke',next(e for e in entities if e['id']=='outer')['lexical']['tokens'])

    def test_js_late_headers_context_union_zero_container_and_stream_discard(self):
        texts={'src':'import Hidden from "pkg"; const resultName = targetName();','one':'function targetName(){}','two':'function otherName(){}','mark':'<template><div>markup</div></template>'}
        files=[source(f, f+'.vue' if f=='mark' else f+'.js',text,'javascript') for f,text in texts.items()]
        profiles=[dict(id='profile',parse_goal='MODULE',jsx=False)]
        contexts=[dict(id=c,syntax_profile_id='profile') for c in ('c1','c2','c3')]
        members=[]; exts=[]
        for f in files:
            fid=f['id']; span=dict(file_id=fid,start_utf8_byte=0,end_utf8_byte=len(texts[fid]),start_original_byte=0,end_original_byte=len(texts[fid]))
            region=dict(id='r'+fid,file_id=fid,context_ids=[] if fid=='mark' else ['c1','c2','c3'],admission='DEFERRED' if fid=='mark' else 'INCLUDED',language='VUE_TEMPLATE' if fid=='mark' else 'JAVASCRIPT',region_form='CONTIGUOUS',content_span=span)
            pus=[]
            for c in (() if fid=='mark' else ('c1','c2','c3')):
                members.append(dict(id=fid+c,file_id=fid,context_id=c,region_ids=['r'+fid],inclusion_state='INCLUDED'))
                pus.append(dict(id='p'+fid+c,file_id=fid,context_id=c,region_ids=['r'+fid],parse_status='PARSED_FULL',syntax_profile_id='profile'))
            maps=[]
            if fid=='src':
                virtual='function wrapperName(){'+texts[fid]+'}'
                pre=len('function wrapperName(){')
                maps=[dict(segments=[dict(kind='SYNTHETIC',virtual_start_utf16=0,virtual_end_utf16=pre),dict(kind='SOURCE',virtual_start_utf16=pre,virtual_end_utf16=pre+len(texts[fid]),source_span=span),dict(kind='SYNTHETIC',virtual_start_utf16=pre+len(texts[fid]),virtual_end_utf16=len(virtual))],virtual_text=virtual,virtual_text_sha256=hashlib.sha256(virtual.encode()).hexdigest(),virtual_utf16_length=len(virtual),id='map',file_id=fid,context_id='c3',region_ids=['rsrc'])]
                # Import inside a wrapper would be invalid: use authored text without imports for this mapped unit.
                virtual=' '*pre+texts[fid]+'; wrapperName();'
                maps[0].update(virtual_text=virtual,virtual_text_sha256=hashlib.sha256(virtual.encode()).hexdigest(),virtual_utf16_length=len(virtual))
                maps[0]['segments'][-1]['virtual_end_utf16']=len(virtual)
                pus[-1]['source_map_id']='map'
            exts.append(dict(payload=dict(regions=[region],parse_units=pus,source_maps=maps,discarded_candidates=[{'unused':['x']*20} for _ in range(2000)] if fid=='mark' else [],source_file_id=fid,payload_kind='SOURCE_SEMANTICS',container_coverage='PARTIAL' if fid=='mark' else 'FULL')))
        exts.append(dict(payload=dict(memberships=members,syntax_profiles=profiles,contexts=contexts,payload_kind='CONTEXT_CATALOG')))
        entities=[dict(id='caller'+c,kind='PROGRAM',file_id='src',context_id=c,region_id='rsrc') for c in ('c1','c2','c3')]
        entities += [dict(id='target'+c,kind='EXECUTABLE',file_id='two' if c=='c3' else 'one',context_id=c,region_id='rtwo' if c=='c3' else 'rone') for c in ('c1','c2','c3')]
        callstart=texts['src'].index('targetName')
        sites=[dict(id='site'+c,kind='CALL',file_id='src',context_id=c,region_id='rsrc',caller_id='caller'+c,span=dict(file_id='src',start_original_byte=callstart,end_original_byte=callstart+12),declared_target=dict(status='RESOLVED_LOCAL',candidate_completeness='COMPLETE',target=dict(reference_kind='LOCAL',stable_id='target'+c)),runtime_dispatch=dict(status='UNKNOWN')) for c in ('c1','c2','c3')]
        unresolved=copy.deepcopy(sites[0]);unresolved['id']='unresolved';unresolved['declared_target']['status']='UNRESOLVED';sites.append(unresolved)
        bundle=dict(invocation_sites=sites,extensions=exts,entities=entities,source_files=files,analysis={})
        native=self.root/'native.json';write_json(native,bundle)
        receipt=ingest(native,self.store,'javascript')
        self.assertEqual(receipt['canonical_pass_count'],1)
        self.assertEqual(receipt['read_bytes'],native.stat().st_size)
        self.assertLess(receipt['scratch_bytes'],native.stat().st_size//3)
        frozen=self.root/'frozen.json';write_json(frozen,dict(entries=[dict(path=f['path'],disposition='REQUIRED_NATIVE_SOURCE',semantic_input=True,sha256=f['original_hash']) for f in files]))
        units,calls,traces,_=javascript.read(self.store,self.config,dict(frozen_inventory=str(frozen)))
        self.assertEqual(len(units),4)
        self.assertEqual(calls['state'],'available',calls)
        self.assertEqual([(e['target_id'],e['site_count']) for e in calls['edges']],[('one',1),('two',1)])
        self.assertEqual(calls['context_union_different_target_sites'],1)
        src=next(u for u in units if u['id']=='src')
        self.assertEqual(src['lexical']['state'],'observed_nonempty',src['lexical'])
        self.assertEqual(src['lexical']['tokens'],{'name':2,'result':1,'target':1})
        self.assertNotIn('wrapper',src['lexical']['tokens'])
        self.assertEqual(next(u for u in units if u['id']=='mark')['lexical']['state'],'observed_empty')
        self.assertTrue(any(t['kind']=='context_segment' for t in traces))
