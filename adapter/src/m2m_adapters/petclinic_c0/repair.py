"""Build only the three blocked C0 cells through current source and method readers."""
from __future__ import annotations
import argparse
import ast
import copy
import datetime
import importlib.util
import json
import sys
from pathlib import Path
import numpy as np

from . import expected, intake, policy, projection, repair_expected, repair_schema
from .cli import implementation
from .common import CONDITION, authenticate, binding, canonical, read, require, sha, write
from ..resources import implementation_file
from .consumers import load_functions
from ..core.serialization import write_jsonl, write_ordered_json, write_parquet, read_parquet_matrix

TARGETS={('java','data-centric'),('python','data-centric'),('java','mo2om')}


def schema_terminals(schema, language, axis):
    tids={t['name']:'table:'+sha((language+'\0'+t['name']).encode()) for t in schema['tables']}
    cids={(t['name'],c['name']):'column:'+sha((language+'\0'+t['name']+'\0'+c['name']).encode()) for t in schema['tables'] for c in t['columns']}
    data={tids[t['name']]:{'name':t['name'],'columns':[{'id':cids[t['name'],c['name']],**c} for c in t['columns']],
                         'primary_key':[cids[t['name'],c] for c in t['primary_key']],'provenance':{k:v for k,v in t.items() if k not in ('name','columns','primary_key')}} for t in schema['tables']}
    order=[tids[t['name']] for t in schema['tables']]
    relationships=[{'id':'fk:'+sha(canonical({'language':language,'ordinal':i,'row':r})), 'source_table':tids[r['source']], 'source_columns':[cids[r['source'],c] for c in r['source_columns']],
                    'target_table':tids[r['target']],'target_columns':[cids[r['target'],c] for c in r['target_columns']], 'kind':r['kind'],'endpoint_status':r['endpoint_status'],'witness':r['witness']} for i,r in enumerate(schema['relationships'])]
    owners=[]
    for uid in axis:
        owned=[tids[t['name']] for t in schema['tables'] if any(o['unit_id']==uid for o in t['owner_records'])]
        owners.append({'id':uid,'table_ids':owned,'state':'KNOWN_DIRECT_DECLARATIONS' if owned else 'KNOWN_NO_DIRECT_DECLARATION',
                       'qualification':'Known only for the direct source-declaration/explicit association contract; runtime/data-access ownership remains unknown'})
    return data,order,relationships,owners


COMMON={'unit-map.jsonl','source-documents.jsonl','native-to-unit.jsonl','evidence-dispositions.jsonl','relation-contributions.jsonl','native-input-binding.json',
        'exposure-contract.json','implementation-binding.json','input-contract.json','observation.json','source-structure-reference.json'}
DCP={'data.json','table-order.json','relationships.json','file-ownership.json','schema.json','dcp-evidence-inventory.json','petclinic-c0-dcp-contract.json'}
MO={'classes.json','class_calls.parquet','petclinic-c0-mo2om-contract.json'}


def seal(root,method):
    names=COMMON|(DCP if method=='data-centric' else MO)
    actual={f.relative_to(root).as_posix() for f in root.rglob('*') if f.is_file()}
    require(actual==names,'repair package normative membership')
    write(root/'manifest.json',{'format':'PETCLINIC_C0_REPAIRED_INPUT_MANIFEST_V1','members':{n:binding(root/n) for n in sorted(names)}})


def emit(root,method,c,p,schema,impl,native):
    root.mkdir(parents=True,exist_ok=False)
    axis=[u['id'] for u in p['units']]
    for name,key in [('unit-map.jsonl','units'),('source-documents.jsonl','documents'),('native-to-unit.jsonl','mapping'),('evidence-dispositions.jsonl','ledger'),('relation-contributions.jsonl','contributions')]:
        write_jsonl(root/name,p[key])
    write(root/'native-input-binding.json',native); write(root/'exposure-contract.json',policy.contract()); write(root/'implementation-binding.json',impl)
    write(root/'observation.json',p['observation'])
    contributions=[{'source':r['source_unit_id'],'target':r['target_unit_id'],'count':r['weight'],'native_id':r['id'],'native_pointer':r['pointer']} for r in p['contributions'] if r['call_channel']]
    write(root/'source-structure-reference.json',{'layer':'C','axis':axis,'contributions':contributions,'semantics':'Existing admitted strong typed C call recipe; not dynamic execution counts'})
    contract={'cohort':'PETCLINIC_C0_CROSS_LANGUAGE_COMPARISON','language':c.language,'native_subject_id':native['native_subject_id'],'exposure':CONDITION,'axis':axis,
              'native_frontend_equivalence':'NOT_CLAIMED','method_execution':'NOT_RUN','documents':'source-documents.jsonl','RLDec':'PAUSED'}
    if method=='data-centric':
        require(schema,'DCP mandatory schema')
        data,order,relations,owners=schema_terminals(schema,c.language,axis)
        for name,value in [('data.json',data),('table-order.json',order),('relationships.json',relations),('file-ownership.json',owners),('schema.json',schema)]: write(root/name,value)
        contract.update(format='PETCLINIC_C0_TYPED_DCP_INPUT_V1',schema_scope=schema['producer'],ownership=schema['ownership_policy'],
                        mandatory=['nonempty source-declared schema','ordered physical FK endpoints','all source columns','exact documents','exact code units','direct ownership including coowners'],
                        label_transfer='UNANIMOUS_ONLY; conflicting labels do not produce a hard seed; no labels calculated here')
        write(root/'petclinic-c0-dcp-contract.json',contract)
        write(root/'dcp-evidence-inventory.json',{'tables':len(data),'columns':sum(len(t['columns']) for t in data.values()),'physical_foreign_keys':len(relations),
              'logical_references':len(schema.get('logical_references',[])),'unknown_native_framework_candidates':len(c.bundle.get('framework_candidates',[])),
              'native_framework_candidates_unchanged':True,'runtime_schema':'UNKNOWN_NOT_EXECUTED','ownership_contract':schema['ownership_policy'],
              'ownerless_tables':[t['name'] for t in schema['tables'] if not t['owner_records']],'source_to_output_validity_is_recall':False})
    else:
        contract.update(format='PETCLINIC_C0_TYPED_MO2OM_INPUT_V1',structural_recipe='ADMITTED_TYPED_METHOD_CALL_C_V1',
                        frontend='Canonical-ID source rows and admitted Java typed C, as explicitly adopted in C0; bypass obsolete native simple-name reparse only for this contract',
                        mandatory=['canonical identity bijection','exact source documents','directed float64 C','actual C0 method input loader'])
        write(root/'petclinic-c0-mo2om-contract.json',contract)
        write_ordered_json(root/'classes.json',{d['id']:{'source':d['content']} for d in p['documents']})
        write_parquet(root/'class_calls.parquet',p['C'],axis,axis)
    contract['method']=method
    contract['treatment']='PETCLINIC_C0_'+('DATA_CENTRIC' if method=='data-centric' else 'MO2OM')+'_ADAPTED_V1'
    contract['repair_frontend_version']='PETCLINIC_C0_THREE_CELL_REPAIR_V1'
    write(root/'input-contract.json',contract)
    seal(root,method)


def verify(root,method,c,e,native,impl,schema_expected=None):
    m=read(root/'manifest.json'); names=COMMON|(DCP if method=='data-centric' else MO)
    require(set(m['members'])==names,'repair missing/extra mandatory member')
    require({p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}==names|{'manifest.json'},'repair package closure')
    for name,spec in m['members'].items(): authenticate(root/name,spec)
    require(read(root/'implementation-binding.json')==impl and read(root/'native-input-binding.json')==native,'repair producer/dependency binding')
    require(read(root/'exposure-contract.json')==policy.contract(),'accepted exposure changed')
    lines=lambda name:[json.loads(x) for x in (root/name).read_text(encoding='utf-8').splitlines() if x.strip()]
    units=lines('unit-map.jsonl'); docs=lines('source-documents.jsonl'); axis=[u['id'] for u in units]
    require(axis==e['axis'] and len(axis)==len(set(axis)),'independent repaired axis')
    require(len(docs)==len(e['docs']),'independent document population')
    for d,w,u in zip(docs,e['docs'],units):
        require(d['id']==w['id'] and d['content']==w['content'] and d['segments']==u['segments']==w['segments'],'independent approved document/segment mismatch')
        require(d['content_sha256']==sha(d['content'].encode()),'document content identity')
    mapping=lines('native-to-unit.jsonl')
    require({r['native_id']:r['unit_id'] for r in mapping}==e['mapping'] and len(mapping)==len(e['mapping']),'independent native-to-unit mapping')
    for row in lines('evidence-dispositions.jsonl'):
        raw=c.bundle
        for bit in row['pointer'].strip('/').split('/'): raw=raw[int(bit)] if isinstance(raw,list) else raw[bit]
        require(raw['id']==row['id'],'native provenance pointer drift')
        status=raw.get('declared_target',raw.get('resolution_status')) if c.language=='java' else {k:raw.get(k) for k in ('status','completeness','unknown_remainder','candidates','cause','guard','type_purpose','route','route_complete')}
        require(row['native_status']==status,'native uncertainty changed')
    structure=read(root/'source-structure-reference.json'); require(structure['axis']==axis and structure['layer']=='C','C recipe/axis')
    actual=np.zeros((len(axis),len(axis))); positions={u:i for i,u in enumerate(axis)}
    for r in structure['contributions']:
        require(r['source'] in positions and r['target'] in positions,'C invalid endpoint'); actual[positions[r['source']],positions[r['target']]]+=r['count']
    require(np.array_equal(actual,e['C']),'independent C contribution mismatch')
    detail={}
    if method=='data-centric':
        schema=read(root/'schema.json'); detail=repair_expected.check_schema(schema,*schema_expected)
        data,order,relations,ownership=(read(root/n) for n in ['data.json','table-order.json','relationships.json','file-ownership.json'])
        # Decode published IDs into source-first expected names instead of trusting writer helpers.
        names_by_id={tid:t['name'] for tid,t in data.items()}
        cols={col['id']:(t['name'],col['name']) for t in data.values() for col in t['columns']}
        actual_tables=[{'name':names_by_id[tid],'columns':[col['name'] for col in data[tid]['columns']],
                        'primary_key':[cols[cid][1] for cid in data[tid]['primary_key']],
                        'owners':sorted(o['id'] for o in ownership if tid in o['table_ids'])} for tid in order]
        require(actual_tables==schema_expected[0],'published DCP table/column/owner mismatch')
        published_rels=[(names_by_id[r['source_table']],[cols[x][1] for x in r['source_columns']],names_by_id[r['target_table']],[cols[x][1] for x in r['target_columns']]) for r in relations]
        require(published_rels==schema_expected[1],'published DCP typed endpoint drift')
        require([o['id'] for o in ownership]==axis,'published DCP ownership axis')
        require(sum(len(t['columns']) for t in data.values())==len(cols),'published duplicate column IDs')
    else:
        matrix,rows,columns=read_parquet_matrix(root/'class_calls.parquet')
        require(rows==columns==axis and matrix.dtype==np.float64 and np.array_equal(matrix,e['C']),'independent Mo2oM matrix')
        classes=read(root/'classes.json');require(list(classes)==axis and [v['source'] for v in classes.values()]==[d['content'] for d in e['docs']],'independent Mo2oM ID/source bijection')
    return {'status':'PASS_INDEPENDENT_REPAIRED_INPUT','language':c.language,'method':method,'manifest':binding(root/'manifest.json'),'units':len(axis),
            'documents':len(docs),'C_shape':list(e['C'].shape),'C_sum':int(e['C'].sum()),'schema':detail,'native_uncertainty':'PRESERVED','exposure':CONDITION,'recall':'NOT_ESTABLISHED','comparison':'NOT_QUALIFIED'}


def input_check(root,method,language,e,method_root):
    manifest=read(root/'manifest.json'); touches=[]
    def member(name):
        require(name in manifest['members'],'reader undeclared member'); authenticate(root/name,manifest['members'][name]); touches.append(name); return root/name
    module_path=method_root/'petclinic_c0_inputs.py'
    spec=importlib.util.spec_from_file_location('petclinic_c0_inputs',module_path); module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    old=sys.modules.get('petclinic_c0_inputs');sys.modules['petclinic_c0_inputs']=module
    observations={}; env={'Path':Path,'read':read,'member':member,'MEMBERS':manifest['members'],'json':json,'ROW':{'language':language},'write':lambda name,value:observations.__setitem__(name,value)}
    functions=[]
    try:
        if method=='data-centric':
            functions.append(load_functions(method_root/'data_centric_worker.py',['contracts'],env))
            result=env['contracts']()
            require(result and result['axis']==e['axis'] and result['texts']==[d['content'] for d in e['docs']],'actual DCP input reader returned wrong documents/axis')
            observations['table_count']=len(result['table_ids']);observations['owner_counts']={u:len(v) for u,v in result['owned'].items()}
        else:
            functions.append(load_functions(method_root/'worker_common.py',['parquet'],env))
            worker=method_root/'mo2om_worker.py'; tree=ast.parse(worker.read_text());main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
            branch=next(n for n in main.body if isinstance(n,ast.If) and 'petclinic-c0-mo2om-contract.json' in ast.unparse(n.test))
            require(len(branch.body)==2,'changed input-only Mo2oM branch boundary')
            exec(compile(ast.Module(body=branch.body,type_ignores=[]),str(worker),'exec'),env)
            require(list(env['classes'])==e['axis'],'real chosen Mo2oM class identity')
            scalar=np.zeros_like(e['C']); totals=e['C'].sum(axis=0)
            for i in range(len(totals)):
                for j in range(i+1,len(totals)):
                    n=int(totals[i]!=0)+int(totals[j]!=0)
                    if n: scalar[i,j]=((e['C'][i,j]/totals[j] if totals[j] else 0)+(e['C'][j,i]/totals[i] if totals[i] else 0))/n
            require(np.allclose(scalar,env['structural'],rtol=1e-14,atol=1e-14),'exact retained typed-frontend normalization')
            functions.append({'path':str(worker),**binding(worker),'boundary':'Only exact C0 input branch; no imports/main/models/native Java parser'})
            observations.update(classes=len(env['classes']),axis=e['axis'],structural_shape=list(scalar.shape),canonical_identity_bijection='PASS',normalization='UNCHANGED_TYPED_FRONTEND_FORMULA')
    finally:
        if old is None:sys.modules.pop('petclinic_c0_inputs',None)
        else:sys.modules['petclinic_c0_inputs']=old
    return {'status':'PASS_ACTUAL_INPUT_ONLY_READER','method':method,'language':language,'functions':functions,'frontend':{'path':str(module_path),**binding(module_path)},
            'members_read':sorted(set(touches)),'observations':observations,'model_imports':0,'parser_extractions':0,'selector_executions':0}


def run(work, root, method_root, cohort_root, reader_python):
    work = work.resolve()
    index=read(root/'PETCLINIC_C0_INPUT_INDEX.json'); before=read(work/'index-before.json')
    require(index==before,'C0 index changed since repair start')
    require({(r['language'],r['method']) for r in index['slots'] if not r.get('package')}==TARGETS,'target selection drift')
    for r in read(work/'brief/MANIFEST.json')['files']: authenticate(work/'brief'/r['path'],r)
    impl=implementation();impl['method_frontends']={p.name:binding(p) for p in [method_root/'petclinic_c0_inputs.py',method_root/'mo2om_worker.py',method_root/'data_centric_worker.py',method_root/'worker_common.py']}
    impl['identity']=sha(canonical({'files':impl['files'],'method_frontends':impl['method_frontends']}))
    write(work/'implementation.json',impl)
    for name in impl['files']:
        p=implementation_file(name); dst=work/'source-snapshot'/name;dst.parent.mkdir(parents=True,exist_ok=True);dst.write_bytes(p.read_bytes())
    contexts={};prepared={};wanted={};schemas={};schema_wanted={}
    evidence=root/index['evidence_root']
    # DCP evidence routes first. Each target language gets exactly one native context.
    for lang in ['java','python']:
        native=next(r['parser'] for r in index['slots'] if r['language']==lang)
        used=['native-package/run-1/canonical-bundle.json','_handoff/provenance/scope-lock.json','_handoff/schemas/bundle.schema.json','_handoff/schemas/java-annotation-occurrence-extension-v1.schema.json','_handoff/schemas/java-static-semantics-extension-v1-schema-r2.json'] if lang=='java' else list(native['members'])
        for name in used: authenticate(root/native['parser_root']/name,native['members'][name])
        c=intake.context(lang,root,work,reader_python);p=projection.project(c);e=expected.reconstruct(c)
        contexts[lang]=c;prepared[lang]=p;wanted[lang]=e
        require([u['id'] for u in p['units']]==e['axis'],'repair independent population')
        if lang=='java':
            s=repair_schema.java_source_schema(c,p,evidence)
            sql_asset=next(a for a in s['assets'] if a['published_source'].endswith('schema.sql'))
            sql=b''.join(Path(sql_asset['published_source']).read_bytes().splitlines(keepends=True)[9:65]).decode()
            se=repair_expected.java_expected(c,e['axis'],sql)
        else:
            fid=next(fid for fid,f in c.files.items() if f['path'].endswith('/models.py'))
            require(len(c.chunks[fid])==1 and c.chunks[fid][0]['start']==0,'complete admitted models schema context required')
            raw=c.chunks[fid][0]['bytes']; units={u['file_id']:u['id'] for u in p['units']}
            registered={ent['name']:ent['id'] for ent in c.entities.values() if ent['file_id']==fid and ent['kind']=='TYPE'}
            class_units={name:units[fid] for name in registered}
            release=read(c.root/'RELEASE_INDEX_EN.json'); meta=next(x for x in release['scope_authorities'] if x['path']=='petclinic-python/README.md')
            readme=cohort_root/meta['path'];authenticate(readme,meta)
            require('SQLAlchemy 2.0.52' in readme.read_text(encoding='utf-8'),'recorded SQLAlchemy version not pinned')
            s=repair_schema.python_source_schema(raw,fid,c.files[fid]['sha256'],class_units,registered,[(x['start'],x['end']) for x in c.chunks[fid]])
            s['version_binding']={'path':str(readme),**binding(readme),'scope_authority':meta,'recorded_version':'2.0.52','direct_flask_sqlalchemy':'3.1.1','fully_locked_environment':False}
            s['unknown_framework_candidates']=len(c.bundle['framework_candidates'])
            se=repair_expected.python_expected(raw,class_units)
            # Only version metadata is copied from README; no instructions or answers.
            write(work/'checks/python-rule-binding.json',{'rules':repair_schema.PYTHON_RULES,'version_binding':s['version_binding'],'metadata_excerpt':readme.read_text(encoding='utf-8').splitlines()[9:14]})
        schemas[lang]=s;schema_wanted[lang]=se
        receipt=repair_expected.check_schema(s,*se);write(work/'checks'/(lang+'-source-schema.json'),receipt);write(work/'checks'/(lang+'-derived-schema.json'),s)
        print(lang+' source schema '+str(receipt),flush=True)
    rows=[]
    for lang,method in [('java','data-centric'),('python','data-centric'),('java','mo2om')]:
        old=next(r for r in index['slots'] if r['language']==lang and r['method']==method)
        out=work/'Inputs'/lang/method/'petclinic-c0/package-repair-r1'
        emit(out,method,contexts[lang],prepared[lang],schemas[lang] if method=='data-centric' else None,impl,old['parser'])
        receipt=verify(out,method,contexts[lang],wanted[lang],old['parser'],impl,schema_wanted[lang] if method=='data-centric' else None)
        receipt['input_only_consumer']=input_check(out,method,lang,wanted[lang],method_root)
        write(out/'verification-receipt.json',receipt);write(work/'checks'/(lang+'-'+method+'-verification.json'),receipt)
        row=copy.deepcopy(old)
        for key in ['missing_requirements','owner','evidence','downstream']:row.pop(key,None)
        rel=out.relative_to(work/'Inputs').as_posix()
        row.update(state='READY_ADAPTED_INPUT_WITH_LIMITS',package=rel,manifest=binding(out/'manifest.json'),verification=binding(out/'verification-receipt.json'),
                   consumer_status='PASS_ACTUAL_INPUT_ONLY_READER',unit_count=receipt['units'],documents='source-documents.jsonl',missing_requirements=[],
                   status_path=lang+'/'+method+'/petclinic-c0/INPUT_STATUS-repair-r1.json',input_contract=rel+'/input-contract.json',axis=rel+'/unit-map.jsonl',
                   approved_document_path=rel+'/source-documents.jsonl',manifest_path=rel+'/manifest.json',verification_path=rel+'/verification-receipt.json',
                   exposure_contract=rel+'/exposure-contract.json',native_binding=rel+'/native-input-binding.json',repair_frontend_version='PETCLINIC_C0_THREE_CELL_REPAIR_V1',
                   limits=['Input-only adapted contract; native method equivalence and runtime behavior not established','All preceding exposure, aggregation, recall and comparison limits remain'],
                   predecessor_status={'path':old['status_path'],**binding(root/old['status_path'])},
                   downstream='No execution authorized. Canonical C0 input dispatch only; native/model/selector requirements remain separate; RLDec paused.')
        if lang=='python':row['limits'].append('SQLAlchemy 2.0.52 recorded-version static declaration rules; canonical source column order, not verified runtime ordering; native 19 UNKNOWN candidates remain unchanged')
        write(work/'Inputs'/row['status_path'],row);rows.append(row)
        print('READY '+lang+'/'+method,flush=True)
    write(work/'REPAIR_SELECTION.json',{'format':'PETCLINIC_C0_THREE_RECORD_REPAIR_SELECTION_V1','targets':rows,'ready':len(rows),'prepared_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'implementation':impl['identity'],'Parser_reruns':0,'method_executions':0})
    return 0


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--work',type=Path,required=True)
    for name in ('input-root', 'worker-root', 'cohort-root', 'reader-python'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args(argv)
    return run(args.work, args.input_root.resolve(strict=True), args.worker_root.resolve(strict=True),
               args.cohort_root.resolve(strict=True), args.reader_python.resolve(strict=True))
