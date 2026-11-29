"""Write and independently read back the seven concrete adapted carriers."""
import csv
import json
from pathlib import Path
import numpy as np
from ..core.serialization import write_json,write_ordered_json,write_jsonl,read_jsonl,write_csv,write_npy,write_adjacency_npz,read_adjacency_npz,write_parquet,read_parquet_matrix
from .policy import check,identity,read,canonical
from .contract import contract
from .expected_boundaries import carrier_expectations

COMMON={'units':'unit-map.jsonl','documents':'source-documents.jsonl','scope':'scope.jsonl','dispositions':'invocation-dispositions.jsonl','groups':'authored-groups.jsonl'}

def dcp_views(schema,units):
    table_text={};owners=[]
    for obj in schema['objects']:
        refs=[r for r in schema['relationships'] if r['source']==obj['name'] and r['kind'] in ('MODEL_REFERENCE','EXPLICIT_SQL_FOREIGN_KEY') and r['endpoint_status']=='KNOWN_LOCAL']
        table_text[obj['name']]={'columns':[c['path'] for c in obj['columns']],'primaryKey':obj['primary_key'],'foreignKeys':list(dict.fromkeys(p for r in refs for p in r['source_paths']))}
    for unit in units:
        names=[obj['name'] for obj in schema['objects'] if any(w['file_id']==unit['file_id'] for w in obj['owners'])]
        owners.append({'alias':unit['alias'],'file_id':unit['file_id'],'path':unit['path'],'canonical_sha256':unit['canonical_sha256'],'schema_objects':names,'owner_count':len(names),'source_carrier':'governed-source-view/'+unit['alias']+'.txt'})
    inventory={'original_candidates':schema['trace'],'effective_object_names':[o['name'] for o in schema['objects']],'uncertainty':schema['uncertainty'],'original_candidate_count':len(schema['trace']),'effective_object_count':len(schema['objects']),'relationship_uses':len(schema['relationships']),'objects_without_admitted_owners':[o['name'] for o in schema['objects'] if not any(o['name'] in r['schema_objects'] for r in owners)],'labels':None,'conflicts':None,'all_unseeded':None}
    return table_text,owners,inventory

def write_package(root,method,native,projected,schema,implementation):
    root=Path(root);root.mkdir(parents=True,exist_ok=False);p=projected;axis=p['axes']
    for key,path in COMMON.items():write_jsonl(root/path,p[key])
    write_json(root/'native-input-binding.json',native.binding);write_json(root/'observation.json',p['observation']);write_json(root/'implementation-binding.json',implementation)
    c=contract(method,native.subject)
    if schema is not None and method=='data-centric':c['dcp_mode']=schema['mode'];c['dcp_boundary']=schema['boundary']
    write_json(root/'input-contract.json',c)
    if method in ('rldec','msextractor','hierdec'):write_json(root/'vocabulary-manifest.json',p['vocabulary'])
    if method in ('rldec','msextractor'):
        write_parquet(root/'class_tfidf.parquet',p['T'],axis,p['vocabulary']['terms']);write_parquet(root/('class_interactions.parquet' if method=='rldec' else 'class_calls.parquet'),p['I'],axis,axis)
        if method=='rldec':write_parquet(root/'class_word_count.parquet',p['S'],axis,axis)
    elif method=='mo2om':
        write_parquet(root/'file_calls.parquet',p['I'],axis,axis);write_jsonl(root/'call-occurrences.jsonl',[g for g in p['groups'] if g['contributes']])
    elif method=='hierdec':
        write_npy(root/'structural/class_calls.npy',p['I']);write_npy(root/'semantic/class_tfidf.npy',p['T'])
        for folder in ['structural','semantic']:write_json(root/folder/'class_names.json',axis)
        write_json(root/'hierdec-input.json',{'granularity':'PHYSICAL_SOURCE','atoms':axis,'structural':'structural/class_calls.npy','semantic':'semantic/class_tfidf.npy','vocabulary':'vocabulary-manifest.json'})
    elif method=='magnet':
        write_csv(root/'nodes.csv',p['nodes'],['ordinal','alias','entity_id','context_id','file_id','owner_id','native_pointer']);write_jsonl(root/'occurrences.jsonl',p['occurrences']);write_jsonl(root/'method-documents.jsonl',p['method_documents']);write_adjacency_npz(root/'adjacency.npz',p['A'])
        ids={r['entity_id'] for r in p['nodes']}
        write_jsonl(root/'magnet-dispositions.jsonl',[{'invocation_id':r['id'],'disposition':r['disposition'] if r['target_id'] is None else ('CALLER_NOT_ADMITTED_EXECUTABLE' if r['caller_id'] not in ids else ('TARGET_NOT_ADMITTED_EXECUTABLE' if r['target_id'] not in ids else 'SCOPED_EXECUTABLE_OCCURRENCE'))} for r in p['dispositions']])
        write_json(root/'adapted-runner-contract.json',{'mode':'JS_STATIC_ADJACENCY_ABLATION_V1','adjacency':'adjacency.npz','node_axis':'nodes.csv','documents':'method-documents.jsonl','features':None,'models':'NOT_RUN','diagonal':'ZERO','dtype':'float64','isolate_policy':'RETAIN_ALL_REAL_ADMITTED_EXECUTABLES'})
    elif method=='monoembed':write_ordered_json(root/'analysis'/native.subject/'typeData.json',[{'serviceName':'NO_NAME_FOUND_0','fullName':d['alias'],'content':d['content']} for d in p['documents']])
    elif method=='data-centric':
        check(schema is not None,'DCP cannot emit without source schema');data,owners,inventory=dcp_views(schema,p['units'])
        write_ordered_json(root/'data.json',data);write_json(root/'table-order.json',[o['name'] for o in schema['objects']]);write_json(root/'relationships.json',schema['relationships']);write_json(root/'schema.json',schema);write_json(root/'dcp-evidence-inventory.json',inventory);write_json(root/'source-view-manifest.json',owners)
        folder=root/'governed-source-view';folder.mkdir()
        for d in p['documents']:(folder/(d['alias']+'.txt')).write_bytes(d['content'].encode())
    else:raise ValueError('unregistered method')
    manifest={'format':'JS_ADAPTED_PACKAGE_MANIFEST_V1','method':method,'subject':native.subject,'implementation_id':implementation['identity'],'members':members(root)};write_json(root/'manifest.json',manifest)
    return manifest

def members(root,exclude=('manifest.json','verification-receipt.json')):
    result={}
    for path in sorted(Path(root).rglob('*')):
        check(not path.is_symlink(),'package symlink forbidden')
        if path.is_file() and path.relative_to(root).as_posix() not in exclude:result[path.relative_to(root).as_posix()]=identity(path)
    return result

def verify_package(root,method,native,expected,schema,implementation):
    root=Path(root);e=expected; axis=e['axes']; expected_names=set(COMMON.values())|{'native-input-binding.json','observation.json','implementation-binding.json','input-contract.json'}
    def obj(path,wanted):expected_names.add(path);check(read(root/path)==wanted,'independent JSON mismatch: '+path)
    def lines(path,wanted):expected_names.add(path);check(list(read_jsonl(root/path))==wanted,'independent provenance/document/order mismatch: '+path)
    def array(path,wanted,rows=None,cols=None):
        expected_names.add(path)
        if rows is not None:
            values,r,c=read_parquet_matrix(root/path);check(list(r)==list(rows) and list(c)==list(cols),'independent Parquet axes: '+path)
        elif path.endswith('.npz'):values=read_adjacency_npz(root/path)
        else:values=np.load(root/path,allow_pickle=False)
        check(values.dtype==np.float64 and values.shape==wanted.shape and np.isfinite(values).all(),'numeric representation: '+path)
        exact=('calls' in path or 'interactions' in path or path.endswith('.npz'))
        check(np.array_equal(values,wanted) if exact else np.allclose(values,wanted,rtol=1e-12,atol=1e-14),'independent numeric values: '+path)
    for key,path in COMMON.items():lines(path,e[key])
    obj('native-input-binding.json',native.binding);obj('observation.json',e['observation']);obj('implementation-binding.json',implementation)
    c=contract(method,native.subject)
    if schema is not None and method=='data-centric':c['dcp_mode']=schema['mode'];c['dcp_boundary']=schema['boundary']
    obj('input-contract.json',c)
    if method in ('rldec','msextractor','hierdec'):obj('vocabulary-manifest.json',e['vocabulary'])
    if method in ('rldec','msextractor'):
        array('class_tfidf.parquet',e['T'],axis,e['vocabulary']['terms']);array('class_interactions.parquet' if method=='rldec' else 'class_calls.parquet',e['I'],axis,axis)
        if method=='rldec':array('class_word_count.parquet',e['S'],axis,axis)
    elif method=='mo2om':array('file_calls.parquet',e['I'],axis,axis);lines('call-occurrences.jsonl',[r for r in e['groups'] if r['contributes']])
    elif method=='hierdec':
        array('structural/class_calls.npy',e['I']);array('semantic/class_tfidf.npy',e['T']);obj('structural/class_names.json',axis);obj('semantic/class_names.json',axis);obj('hierdec-input.json',{'granularity':'PHYSICAL_SOURCE','atoms':axis,'structural':'structural/class_calls.npy','semantic':'semantic/class_tfidf.npy','vocabulary':'vocabulary-manifest.json'})
    elif method=='magnet':
        expected_names.add('nodes.csv')
        with (root/'nodes.csv').open(newline='',encoding='utf8') as stream:actual=list(csv.DictReader(stream))
        check(actual==[{k:str(v) for k,v in row.items()} for row in e['nodes']],'independent executable axes');lines('occurrences.jsonl',e['occurrences']);lines('method-documents.jsonl',e['method_documents']);array('adjacency.npz',e['A'])
        identifiers={r['entity_id'] for r in e['nodes']};rows=[]
        for r in e['dispositions']:
            disposition=r['disposition']
            if r['target_id'] is not None:disposition='CALLER_NOT_ADMITTED_EXECUTABLE' if r['caller_id'] not in identifiers else 'TARGET_NOT_ADMITTED_EXECUTABLE' if r['target_id'] not in identifiers else 'SCOPED_EXECUTABLE_OCCURRENCE'
            rows.append({'invocation_id':r['id'],'disposition':disposition})
        lines('magnet-dispositions.jsonl',rows);obj('adapted-runner-contract.json',{'mode':'JS_STATIC_ADJACENCY_ABLATION_V1','adjacency':'adjacency.npz','node_axis':'nodes.csv','documents':'method-documents.jsonl','features':None,'models':'NOT_RUN','diagonal':'ZERO','dtype':'float64','isolate_policy':'RETAIN_ALL_REAL_ADMITTED_EXECUTABLES'})
    elif method=='monoembed':obj('analysis/'+native.subject+'/typeData.json',[{'serviceName':'NO_NAME_FOUND_0','fullName':d['alias'],'content':d['content']} for d in e['documents']])
    elif method=='data-centric':
        # Verifier-owned relation filtering, token order, owner joins and inventory.
        data,owners,inventory=carrier_expectations(schema,e['units']);obj('data.json',data);obj('table-order.json',[o['name'] for o in schema['objects']]);obj('relationships.json',schema['relationships']);obj('schema.json',schema);obj('dcp-evidence-inventory.json',inventory);obj('source-view-manifest.json',owners)
        check(list(read(root/'data.json'))==list(data),'DCP object order')
        for d in e['documents']:
            name='governed-source-view/'+d['alias']+'.txt';expected_names.add(name);check((root/name).read_bytes()==d['content'].encode(),'governed source exact bytes')
    actual=members(root);check(set(actual)==expected_names,'unknown/missing normative package members');manifest=read(root/'manifest.json')
    check(manifest=={'format':'JS_ADAPTED_PACKAGE_MANIFEST_V1','method':method,'subject':native.subject,'implementation_id':implementation['identity'],'members':actual},'package manifest binding')
    return {'status':'PASS_INDEPENDENT_ADAPTED_INPUT','method':method,'subject':native.subject,'manifest':identity(root/'manifest.json'),'implementation_id':implementation['identity'],'observation':e['observation'],'source':'Fresh independent raw-native/source projection; no writer-derived oracle','generic_producer_closure':'NOT_REMEASURED','method_execution':'NOT_RUN'}
