"""Focused discriminating JS fixture and resealed publication negatives."""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from m2m_adapters.javascript_adapter.native import unique,Native
from m2m_adapters.javascript_adapter.policy import canonical,sha,span_bytes,document,read
from m2m_adapters.javascript_adapter.projection import produce,collapse
from m2m_adapters.javascript_adapter.expected import reconstruct
from m2m_adapters.javascript_adapter.dcp import collect
from m2m_adapters.javascript_adapter.dcp_expected import reconstruct_dcp
from m2m_adapters.javascript_adapter.package import write_package,verify_package,members
from m2m_adapters.javascript_adapter.custody import final_guard
from m2m_adapters.core.serialization import write_parquet,write_json,read_parquet_matrix

def span(fid,a,b):return dict(file_id=fid,start_utf8_byte=a,end_utf8_byte=b,start_original_byte=a,end_original_byte=b)

class Fixture:
    short='vue';subject='js-fixture';binding={'fixture':True}
    def __init__(self):
        self.texts={
            'a':b'alphaBeta gammaDelta epsilonZeta omegaSigma',
            'b':b'Gamma beta Delta',
            'empty':b'',
            'creator':b"this.tables = ['alpha', 'beta']; capitalizeAndClean(table); `CREATE TABLE IF NOT EXISTS ${tableName} (?)`; tableFields.join(', ')",
            'info1':b"module.exports = { fields: ['id INT PRIMARY KEY', 'name TEXT'] }",
            'info2':b"module.exports = { fields: ['id INT PRIMARY KEY', 'alpha_id INT', 'foreign key (alpha_id) references alpha(id) on delete cascade'] }",
            'utils':b'capitalizeAndClean: name => name',
        };paths=['a.js','b.js','empty.json','server/db/Database.js','server/db/AlphaInfo.js','server/db/BetaInfo.js','server/utils/index.js'];self.data={};self.source_meta={}
        files=[]
        for (fid,body),path in zip(self.texts.items(),paths):
            f=dict(id=fid,path=path,ownership='FIRST_PARTY',source_set_role='PRODUCTION',inclusion_state='INCLUDED',acquisition_status='ACQUIRED',decode_status='DECODED',component_role='UNKNOWN',origin='HANDWRITTEN',original_hash=sha(body),original_byte_length=len(body),_pointer='/source_files/'+str(len(files)));files.append(f);self.source_meta[fid]={'id':fid,'path':path,'files':[{'role':'original','bytes':len(body)}]}
        self.data['source_files']=files;self.data['contexts']=[dict(id=c,purpose='PRODUCTION') for c in ['c1','c2']];self.data['memberships']=[dict(file_id=f,context_id=c,inclusion_state='INCLUDED') for f in self.texts for c in ['c1','c2']]
        entities=[]
        for c in ['c1','c2']:
            for fid in ['a','b']:
                entities.append(dict(id='p'+fid+c,kind='PROGRAM',file_id=fid,context_id=c,region_id='r'+fid,span=span(fid,0,len(self.texts[fid])),_pointer='/entities/'+str(len(entities))))
                entities.append(dict(id='e'+fid+c,kind='EXECUTABLE',file_id=fid,context_id=c,region_id='r'+fid,span=span(fid,0,len(self.texts[fid])),owner_id='p'+fid+c,origin='HANDWRITTEN',_pointer='/entities/'+str(len(entities))))
        self.data['entities']=entities;self.data['executables']=[dict(entity_id=e['id'],implicit=False) for e in entities if e['kind']=='EXECUTABLE'];sites=[]
        def add(c,a,b,target,status='RESOLVED_LOCAL',kind='CALL',caller=None):
            resolved={'status':status,'candidate_completeness':'COMPLETE' if status=='RESOLVED_LOCAL' else 'UNENUMERATED','candidates':[]}
            if status=='RESOLVED_LOCAL':resolved['target']={'reference_kind':'LOCAL','stable_id':target}
            sites.append(dict(id='s'+str(len(sites)),_pointer='/invocation_sites/'+str(len(sites)),file_id='a',context_id=c,region_id='ra',kind=kind,caller_id=caller or 'ea'+c,span=span('a',a,b),declared_target=resolved,runtime_dispatch={'status':'UNKNOWN','candidates':[],'candidate_completeness':'UNENUMERATED'}))
        add('c1',0,1,'ebc1');add('c2',0,1,'ebc2') # one authored agreement
        add('c1',1,2,'ebc1');add('c2',1,2,None,'UNRESOLVED') # partial support, not promotion
        add('c1',2,3,'ebc1');add('c2',2,3,'eac2') # conflict suppressed
        add('c1',3,4,'ebc1');add('c1',3,4,'ebc1') # same-context collision suppressed
        add('c1',4,5,None,'RECOVERED_PARTIAL');add('c1',5,6,None,'UNRESOLVED','DYNAMIC_IMPORT')
        add('c1',6,7,'ebc1',caller='pac1') # actual PROGRAM contributes only physical edge
        self.data['invocation_sites']=sites;self.data['parse_units']=[{}];self.validation={'counts':{'parse_units':1,'candidate_terminal_pairs':11}}
        self.db=sqlite3.connect(':memory:');self.db.execute('CREATE TABLE records(family TEXT,id TEXT,pointer TEXT,data TEXT)')
        self.db.executemany('INSERT INTO records VALUES(?,?,?,?)',[('source_files',f['id'],f['_pointer'],'{}') for f in files]);self.db.executemany('INSERT INTO records VALUES(?,?,?,?)',[('native_candidate_universe',str(i),'','{}') for i in range(11)])
    def rows(self,family):return iter(copy.deepcopy(self.data.get(family,[])))
    def table(self,family,key='id'):return unique(self.rows(family),key)
    def source(self,fid,role='canonical_utf8'):return self.texts[fid]
    def by_path(self,path):
        fid=next(k for k,v in self.source_meta.items() if v['path']==path);return fid,self.texts[fid]

class JavaScriptAdapterTests(unittest.TestCase):
    def setUp(self):
        self.native=Fixture();self.p=produce(self.native);self.e=reconstruct(self.native);self.impl={'identity':'fixture-implementation'};self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
    def tearDown(self):self.native.db.close();self.temp.cleanup()
    def package(self,method):
        path=self.root/method;schema=collect(self.native,self.root) if method=='data-centric' else None;expected=reconstruct_dcp(self.native,self.root) if method=='data-centric' else None
        write_package(path,method,self.native,self.p,schema,self.impl);return path,expected
    def reseal(self,path):
        m=read(path/'manifest.json');m['members']=members(path);write_json(path/'manifest.json',m)
    def test_rich_projection_conservation_and_unknowns(self):
        for key in self.p:
            if isinstance(self.p[key],np.ndarray):np.testing.assert_allclose(self.p[key],self.e[key],rtol=1e-12,atol=1e-14)
            else:self.assertEqual(self.p[key],self.e[key],key)
        self.assertEqual(int(self.p['I'].sum()),3);self.assertEqual(len(self.p['nodes']),4);self.assertEqual(self.p['A'].diagonal().sum(),0)
        decisions=self.p['observation']['authored_group_dispositions'];self.assertEqual(decisions['SAME_CONTEXT_COLLISION_NO_AGGREGATION'],1);self.assertEqual(decisions['CONFLICTING_DECLARATIONS_NO_AGGREGATION'],1);self.assertEqual(decisions['PARTIAL_CONTEXT_STATIC_SUPPORT'],1)
        self.assertTrue(all(w['runtime_dispatch']['status']=='UNKNOWN' for w in self.p['dispositions']));self.assertEqual(len(self.p['units']),7)
    def test_empty_document_and_no_postfilter_renormalization(self):
        i=next(i for i,u in enumerate(self.p['units']) if u['file_id']=='empty');self.assertFalse(self.p['T'][i].any())
        keep=self.p['vocabulary']['retained_similarity_columns'];np.testing.assert_allclose(self.p['S'],self.p['T'][:,keep]@self.p['T'][:,keep].T)
    def test_source_coordinates_and_composite_generated_exclusion(self):
        body='A😀éZ'.encode();s=span('x',1,5);self.assertEqual(span_bytes(body,s),'😀'.encode())
        with self.assertRaises(UnicodeDecodeError):span_bytes(body,span('x',2,5))
        with self.assertRaises(ValueError):span_bytes(body,span('x',0,99))
        doc,inserted=document(body,{'source_segments':[{'kind':'SOURCE','source_span':span('x',0,1)},{'kind':'SYNTHETIC'},{'kind':'SOURCE','source_span':span('x',5,7)}]});self.assertEqual(doc,'A\né'.encode());self.assertEqual(inserted,[{'after_segment':0,'utf8':'\n'}])
        self.assertEqual(b'\xef\xbb\xbf'+body,(b'\xef\xbb\xbf'+body).decode('utf-8').encode())
    def test_duplicate_definition_rejected_before_dictionary(self):
        with self.assertRaisesRegex(ValueError,'duplicate'):unique([{'id':'a'},{'id':'a'}])
        raw=object.__new__(Native);raw.db=sqlite3.connect(':memory:');raw.db.execute('CREATE TABLE records(id TEXT)');raw.db.executemany('INSERT INTO records VALUES(?)',[('a',),('a',)])
        with self.assertRaisesRegex(ValueError,'duplicate native definition'):raw.validate()
        raw.db.close()
    def native_fixture(self):
        for f in self.native.data['source_files']:f['canonical_utf8_length']=len(self.native.texts[f['id']])
        self.native.data['regions']=[dict(id='r'+fid,file_id=fid,context_ids=['c1','c2']) for fid in self.native.texts]
        for m in self.native.data['memberships']:m['region_ids']=['r'+m['file_id']]
    def test_promised_local_missing_and_wrong_kind_rejected(self):
        self.native_fixture();site=self.native.data['invocation_sites'][0];site['declared_target']['target']['stable_id']='missing'
        with self.assertRaisesRegex(ValueError,'promised local target missing'):Native.validate(self.native)
        site['declared_target']['target']['stable_id']='pac1'
        with self.assertRaisesRegex(ValueError,'declared callable target kind'):Native.validate(self.native)
    def test_owner_context_and_cycle_rejected_before_filtering(self):
        self.native_fixture();entity=next(e for e in self.native.data['entities'] if e['id']=='eac1');entity['owner_id']='pbc2'
        with self.assertRaisesRegex(ValueError,'owner file/context'):Native.validate(self.native)
        entity['owner_id']='eac1'
        with self.assertRaisesRegex(ValueError,'owner cycle'):Native.validate(self.native)
    def test_new_class_and_module_mirror_channels(self):
        entity=copy.deepcopy(next(e for e in self.native.data['entities'] if e['id']=='ebc1'));entity.update(id='class-b',kind='CLASS');self.native.data['entities'].append(entity)
        site=self.native.data['invocation_sites'][-1];site['kind']='NEW';site['declared_target']['target']['stable_id']='class-b'
        self.native.data['relations']=[dict(source='a',target='b',kind='CALL_MIRROR')]*10
        p=produce(self.native);e=reconstruct(self.native);self.assertEqual(p['I'].sum(),3);np.testing.assert_array_equal(p['I'],e['I']);self.assertNotIn('class-b',[r['entity_id'] for r in p['nodes']])
    def test_all_seven_consumer_formats(self):
        for method in ['rldec','mo2om','msextractor','hierdec','magnet','data-centric','monoembed']:
            path,schema=self.package(method);receipt=verify_package(path,method,self.native,self.e,schema,self.impl);self.assertEqual(receipt['status'],'PASS_INDEPENDENT_ADAPTED_INPUT')
    def test_resealed_wrong_numeric_and_axis(self):
        path,schema=self.package('rldec');file=path/'class_interactions.parquet';matrix,rows,cols=read_parquet_matrix(file);matrix[0,0]+=1;write_parquet(file,matrix,rows,cols);self.reseal(path)
        with self.assertRaisesRegex(ValueError,'numeric'):verify_package(path,'rldec',self.native,self.e,schema,self.impl)
        write_parquet(file,self.p['I'],list(reversed(rows)),cols);self.reseal(path)
        with self.assertRaisesRegex(ValueError,'axes'):verify_package(path,'rldec',self.native,self.e,schema,self.impl)
    def test_resealed_wrong_document_provenance_denominator(self):
        path,schema=self.package('mo2om')
        for name,mutate in [('source-documents.jsonl',lambda x:x[0].update(content='wrong')),('authored-groups.jsonl',lambda x:x[0]['witnesses'].append(copy.deepcopy(x[0]['witnesses'][0]))),('observation.json',lambda x:x.update(candidate_terminal_pairs=999))]:
            original=(path/name).read_bytes();islines=name.endswith('.jsonl');obj=[json.loads(line) for line in original.splitlines()] if islines else json.loads(original);mutate(obj);(path/name).write_bytes(b''.join(canonical(r) for r in obj) if islines else canonical(obj));self.reseal(path)
            with self.assertRaises(ValueError):verify_package(path,'mo2om',self.native,self.e,schema,self.impl)
            (path/name).write_bytes(original);self.reseal(path)
    def test_dcp_resealed_duplicate_erased_reordered_and_false_noop_trace(self):
        path,schema=self.package('data-centric');original=read(path/'schema.json')
        def duplicate(s):s['trace'].append(copy.deepcopy(s['trace'][0]))
        def erased(s):s['trace'].pop(0)
        def reordered(s):s['trace'][0],s['trace'][1]=s['trace'][1],s['trace'][0]
        def noop(s):s['trace'][0]['outcome']='NO_OP'
        for mutate in [duplicate,erased,reordered,noop]:
            changed=copy.deepcopy(original);mutate(changed);write_json(path/'schema.json',changed);self.reseal(path)
            with self.assertRaisesRegex(ValueError,'schema.json'):verify_package(path,'data-centric',self.native,self.e,schema,self.impl)
        self.assertEqual(len(original['relationships']),1);self.assertEqual(original['objects'][0]['primary_key'],['id'])
    def test_postverification_payload_and_dependency_guard(self):
        path,schema=self.package('monoembed');receipt=verify_package(path,'monoembed',self.native,self.e,schema,self.impl);(path/'verification-receipt.json').write_bytes(canonical(receipt))
        with patch('m2m_adapters.javascript_adapter.custody.implementation_identity',return_value=self.impl):final_guard(path,receipt,self.impl,[])
        with patch('m2m_adapters.javascript_adapter.custody.implementation_identity',return_value={'identity':'changed'}):
            with self.assertRaisesRegex(ValueError,'dependency changed'):final_guard(path,receipt,self.impl,[])
        (path/'source-documents.jsonl').write_bytes(b'changed')
        with patch('m2m_adapters.javascript_adapter.custody.implementation_identity',return_value=self.impl):
            with self.assertRaisesRegex(ValueError,'payload/membership'):final_guard(path,receipt,self.impl,[])

if __name__=='__main__':unittest.main()
