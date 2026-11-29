"""Bounded run-1 transport bridge; existing Java lexical/call/signature policy."""
import hashlib
import io
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
import ijson
import yaml
from adapter.stream import HashReader, value
from adapter.java import read as java_input
from .readers import java_operations
from .readers.support import source_bytes, slice_name
from common.contracts import validate_input
from common.io import ROOT, digest, new_directory
from .final5_inputs import put, bound_read
from .final_io import Bindings, read
from .final_vendor.contracts import require, stable

STATIC='org.mono2micro.java.staticsemantics'
ANNOTATION='org.mono2micro.java.annotationoccurrences'
FAMILIES={'source_files','entities','java_types','executables','invocation_sites','relations',
          'repository_snapshots','source_roots','build_units','diagnostics'}

class NativeStore:
    def __init__(self, data):self.data=data
    def rows(self, family):return iter(self.data[family])
    def index(self, family, key='id', unwrap=False):
        rows=self.data[family];out={r[key]:r for r in rows}
        require(len(out)==len(rows),'DUPLICATE_NATIVE_ID',family)
        return out

def member(native, ref):
    raw=native.read(ref['path'])
    require(hashlib.sha256(raw).hexdigest()==ref['sha256'] and len(raw)==ref['bytes'],
            'NATIVE_MEMBER_BINDING',ref['path'])
    return raw

def project(native, selected, authority, output):
    dest=Path(output)/'intake'/selected['subject_id']/'projection.json'
    if dest.exists():
        receipt=read(dest.with_name('projection.complete.json'))
        require(receipt['canonical']==selected['primary_run']['canonical'],'WRONG_PROJECTION_PARENT')
        return bound_read(Bindings(),receipt['projection']),receipt
    ref=selected['primary_run']['canonical'];data={f:[] for f in FAMILIES}
    data.update(analysis=[],static=[],annotation_headers=[])
    ordinal=-1
    with native.open(ref['path']) as f:
        reader=HashReader(f);events=iter(ijson.parse(reader,use_float=True))
        for prefix,event,item in events:
            if prefix=='analysis' and event=='start_map':data['analysis'].append(value(events,event,item))
            elif prefix.count('.')==1 and prefix.endswith('.item') and prefix.split('.')[0] in FAMILIES and event=='start_map':
                data[prefix.split('.')[0]].append(value(events,event,item))
            elif prefix=='extensions.item' and event=='start_map':
                ordinal+=1;ext=value(events,event,item);payload=ext['payload'];ns=ext['namespace']
                header={k:payload[k] for k in ['schema_version','base_analysis_id','source_file_id']}
                header.update(ordinal=ordinal,namespace=ns,version=ext['version'],id=ext['id'])
                if ns==STATIC:
                    require(ext['version']=='1.0.0' and payload['schema_version']=='java-static-semantics-extension-v1','STATIC_WRAPPER')
                    data['static'].append(dict(header=header,declarations=[d for d in payload['declarations']
                        if d['kind'] in ('EXECUTABLE_DETAIL','PARAMETER','TYPE_PARAMETER')],
                        coverage=payload.get('coverage_families',[])))
                elif ns==ANNOTATION:
                    header['representation_contract']=payload.get('representation_contract')
                    data['annotation_headers'].append(header)
        require(reader.sha.hexdigest()==ref['sha256'] and reader.bytes==ref['bytes'],'CANONICAL_TRANSPORT_BINDING')
    analysis=data['analysis'][0]
    require(analysis['analysis_id']==authority['analysis_id'] and analysis['schema_version']=='2.1'
            and analysis['achieved_mode']==selected['native_mode'],'CANONICAL_AUTHORITY')
    require(len(data['source_files'])==selected['source_file_count'],'SOURCE_FILE_CENSUS')
    files={f['id'] for f in data['source_files']}
    for ext in data['static']:
        require(ext['header']['base_analysis_id']==analysis['analysis_id'] and ext['header']['source_file_id'] in files,
                'EMBEDDED_EXTENSION_BASE_JOIN')
    # Preserve both carrier spellings; reconcile to the existing reader's site_id.
    aliases=[]
    for row in data['relations']:
        if row['kind']!='INVOKES_DECLARED':continue
        vals={row[k] for k in ('site_id','invocation_site_id') if row.get(k)}
        require(len(vals)==1,'CALL_CARRIER_ALIAS_CONFLICT',row['id'])
        if 'site_id' not in row:
            row['site_id']=next(iter(vals));aliases.append(dict(relation_id=row['id'],from_field='invocation_site_id',site_id=row['site_id']))
    data['carrier_aliases']=aliases
    put(dest,data)
    receipt=dict(canonical=ref,projection=Bindings().ref(dest),canonical_passes=1,parser_executions=0,
                 selected_record_counts={k:len(v) for k,v in data.items()},reader=Bindings().ref(Path(__file__)),
                 nonconsumed='Annotations, fields, generic/structural relations, lexical_facts, derived projections and run-2 remain native provenance; not call or CHD channels.')
    put(dest.with_name('projection.complete.json'),receipt)
    return data,receipt

def operation_facts(rows, inventories, store, declarations):
    ops={};details={d['base_entity_id']:d for d in declarations if d['kind']=='EXECUTABLE_DETAIL'}
    parameters=defaultdict(list)
    for d in declarations:
        if d['kind']=='PARAMETER':parameters[d['owner_id']].append(d)
    exes=store.index('executables','entity_id');files=store.index('source_files')
    for r in rows:
        oid=r['operation_id'];owner=r['owner_entity_id'];sig=r['signature']
        fact=dict(id=oid,owner_id=owner,name=r['simple_name'],inventory_known=inventories[owner]['state']=='complete')
        if sig is not None:
            fact.update(signature_known=True,input_atoms=sig['inputs'],output_atoms=sig['outputs'])
        else:
            e=exes[oid];d=details.get(oid);params=java_operations.explicit_parameters(parameters[oid],e)
            # Known components remain explicit; absent structure stays None.
            ps=None
            if isinstance(e.get('source_parameter_types'),list) and len(params)==len(e['source_parameter_types']):
                ps=[dict(name=slice_name(files[r['file_id']],p.get('name_span'),'java'),type=p.get('declared_type_syntax')) for p in params]
                if e.get('varargs') is True and ps:
                    fixed=java_operations.parameter_types(params,e,files[r['file_id']])
                    if fixed is not None:
                        for p,t in zip(ps,fixed):p['type']=t
                    else:ps[-1]['type']=None
            returns=[] if e['executable_kind']=='CONSTRUCTOR' or d and d.get('return_type_syntax')=='void' else (
                    [d['return_type_syntax']] if d and d.get('return_type_syntax') else None)
            fact.update(signature_known=False,signature_evidence=dict(parameters=ps,returns=returns))
        ops[oid]=fact
    for u in inventories:inventories[u]['eligible_operation_count']=sum(o['owner_id']==u for o in ops.values())
    return ops

def prepare(archive, selection_file, config_file, output):
    """Prepare a fresh, independently selected native archive and its bound subjects."""
    work = new_directory(output)
    b = Bindings()
    selection = read(selection_file)
    archive_ref = b.ref(archive)
    require(archive_ref['sha256'] == selection['native_input_zip_sha256'], 'NATIVE_ARCHIVE_PIN')
    with zipfile.ZipFile(archive) as native:
        authority = json.loads(native.read('HANDOFF_INDEX.json'))
        refs = dict(archive=archive_ref, selection=b.ref(selection_file),
                    index_sha256=hashlib.sha256(native.read('HANDOFF_INDEX.json')).hexdigest(),
                    relocation_sha256=hashlib.sha256(native.read('PATH_RELOCATION_MAP.json')).hexdigest())
        return prepare_subjects(native, selection, authority, refs, read_config(config_file), work)


def read_config(path):
    return yaml.safe_load(Path(path).read_text(encoding='utf-8'))


def prepare_subjects(native, selection, authority, refs, config, work):
    b = Bindings()
    contexts=[];records=[]
    subjects = selection['subjects']
    names = [s['subject_id'] for s in subjects]
    require(len(names) == len(set(names)), 'DUPLICATE_NATIVE_SUBJECT')
    require(all(isinstance(name, str) and name not in ('', '.', '..') and Path(name).name == name
                and ':' not in name and '/' not in name and '\\' not in name for name in names), 'INVALID_NATIVE_SUBJECT')
    for selected in subjects:
        project_id=selected['subject_id'];qid='JavaAdditional5_SourceNative/java/'+project_id
        auth=next(a for a in authority['subjects'] if a['subject_id']==project_id)
        for key in ['subject_commit','producer_commit','native_mode','transport_native_root']:
            require(selected[key]==auth[key],'OWNER_SELECTION_MISMATCH',key)
        primary=next(r for r in auth['runs'] if r['role']=='PRIMARY_DATASET')
        require(selected['primary_run']==primary,'PRIMARY_RUN_SELECTION_MISMATCH')
        contract=next(e for e in selected['extensions'] if e['namespace']==STATIC)
        schema_ref=contract['schema_contract'];schema=json.loads(member(native,schema_ref))
        require(schema['$id'].endswith('schema-'+contract['schema_revision']),'STATIC_RESOURCE_ID')
        for ref in [auth['base_schema'],primary['execution_manifest']]:member(native,ref)
        data0,projection_receipt=project(native,selected,auth,work);store=NativeStore(data0)
        dest=work/'inputs/JavaAdditional5_SourceNative/java'/project_id
        complete=dest/'context.complete.json'
        entities,calls,traces,details=java_input(store,config,selected)
        entities.sort(key=lambda e:e['id']);ids=[e['id'] for e in entities]
        require(len(ids)==selected['candidate_type_count_from_current_reader_predicate'],'TYPE_CENSUS_DIFFERENCE',project_id)
        artifact=dict(cohort='JavaAdditional5_SourceNative',subject=project_id,revision=selected['subject_commit'],
                      producer=selected['producer_commit'],canonical=primary['canonical'],schema=schema_ref)
        policy='native-selected-population-v1'
        data=dict(schema_version='mono2micro-baseline-input-v1',project=project_id,language='java',
            repository=selected['repository_key'],revision=selected['subject_commit'],artifact_set_id=digest(artifact),
            population_policy=policy,entity_unit='TYPE',population_id=digest(dict(policy=policy,entity_unit='TYPE',entity_ids=ids)),
            token_policy='identifier-occurrences-v1',producer=dict(revision=selected['producer_commit'],runtime_set_sha256=selected['runtime_set_sha256']),
            native_analysis=data0['analysis'][0],entities=entities,calls=calls,native_binding=artifact)
        data['input_id']=digest(data);validate_input(data)
        declarations=[d for ext in data0['static'] for d in ext['declarations']]
        op_ext=dict(source_path=primary['canonical']['path']+'#extensions[namespace='+STATIC+']',
            source_sha256=primary['canonical']['sha256'],source_bytes=primary['canonical']['bytes'],
            declarations=[dict(data=d) for d in declarations if d['kind'] in ('EXECUTABLE_DETAIL','PARAMETER')])
        rows,inventories,op_details,op_traces=java_operations.read(store,{e['id']:e for e in entities},dest,extension_data=op_ext)
        ops=operation_facts(rows,inventories,store,declarations)
        graph=dict(available=calls['state']=='available',complete=calls['scan_complete'],valid=calls['state']!='invalid',
            positive_pairs=[[e['source_id'],e['target_id'],e['site_count']] for e in calls['edges']],count_mode='CALLSITE_TARGET_ENTITY')
        source_identity=dict(repository=selected['repository_key'],revision=selected['subject_commit'],tree=selected['subject_tree'],producer=selected['producer_commit'])
        limitations=auth['limitations']
        ev=dict(schema='baseline-final-evidence-v1',subject='java/'+project_id,language='java',project=project_id,
            input_id=data['input_id'],population_id=data['population_id'],artifact_set_id=data['artifact_set_id'],
            source_identity=source_identity,source_snapshot_id=stable(source_identity),population_ids=ids,unit='TYPE',
            inventories=inventories,operations=ops,graph=graph,operation_fingerprint=stable(ops),graph_fingerprint=stable(graph),
            selection=dict(artifact,primary_role='PRIMARY_DATASET',native_mode=selected['native_mode']),bindings=refs,limitations=limitations)
        ev['evidence_id']=stable(ev)
        axis=[dict(id=e['id'],path=e['path'],file_id=e['file_id']) for e in entities]
        put(dest/'input.json',data);put(dest/'evidence.json',ev);put(dest/'axis.json',axis)
        put(dest/'source_binding.json',dict(selected_row=dict(source_identity=source_identity),native_selection=selected,archive=refs))
        put(dest/'operation_rows.json',rows)
        put(dest/'trace.json',dict(lexical_and_calls=traces,operations=op_traces,operation_details=op_details,
                                 carrier_aliases=data0['carrier_aliases'],lexical_details=details))
        tparams=[d for d in declarations if d['kind']=='TYPE_PARAMETER']
        unresolved=[s for s in data0['invocation_sites'] if s.get('declared_target',{}).get('status')=='UNRESOLVED']
        if tparams:
            d=tparams[0];files=store.index('source_files');owners=store.index('entities')
            witness=dict(type_parameter=d,owner=owners.get(d['owner_id']),unresolved_call=unresolved[0] if unresolved else None,
                source_file=files[d['source_file_id']] if 'source_file_id' in d else None)
            # Small exact source snippets and source hash, never the entire payload.
            fid=(d.get('declaration_span') or d.get('name_span') or {}).get('file_id')
            if fid:
                f=files[fid];witness['source_file']=dict(id=fid,path=f['path'],original_hash=f['original_hash'])
                witness['source_slice']=slice_name(f,d.get('declaration_span') or d.get('name_span'),'java')
            put(dest/'R3_WITNESS.json',witness)
        q=dict(context_id=qid,cohort='JavaAdditional5_SourceNative',language='java',project=project_id,
            display_name=selected['display_name'],N=len(ids),operations=len(ops),input=b.ref(dest/'input.json'),
            evidence=b.ref(dest/'evidence.json'),axis=b.ref(dest/'axis.json'),final_binding=b.ref(dest/'source_binding.json'),
            vocabulary=len({t for e in entities for t in (e['lexical']['tokens'] or {})}),
            lexical_states=dict(Counter(e['lexical']['state'] for e in entities)),native_mode=selected['native_mode'],
            native_limitations=limitations,source_snapshot_id=ev['source_snapshot_id'],source_revision=selected['subject_commit'],
            producer_commit=selected['producer_commit'],static_schema=contract['schema_revision'])
        record=dict(context_id=qid,selection=selected,archive=refs,projection=projection_receipt,source_files=len(data0['source_files']),
            types=len(ids),type_kinds=dict(Counter(t['declaration_kind'] for t in data0['java_types'] if t['entity_id'] in ids)),
            operations=len(ops),operation_details=op_details,lexical_states=q['lexical_states'],lexical_details=details,
            calls={k:v for k,v in calls.items() if k!='edges'},static_schema_binding=schema_ref,type_parameters=tparams,
            annotation=dict(wrappers=sorted({a['version'] for a in data0['annotation_headers']}),
                contracts=sorted({a['representation_contract'] for a in data0['annotation_headers']}),
                status='RETAINED_PROVENANCE_NOT_CONSUMED_OR_COMPLETELY_SCHEMA_VALIDATED'),
            quality=auth['quality'],limitations=limitations,invocation_statuses=dict(Counter(s['declared_target']['status'] for s in data0['invocation_sites'])),
            channel_scope='Complete scan of declared observed native calls; unresolved/external sites excluded. Not whole-program/runtime completeness.',
            reader_code=b.ref(Path(__file__)),operation_reader=b.ref(ROOT/'evaluation/readers/java_operations.py'))
        files=[b.ref(p) for p in dest.iterdir() if p.is_file()]
        put(complete,dict(context=q,intake=record,files=files,reader_sha256=b.ref(Path(__file__))['sha256']))
        contexts.append(q);records.append(record)
        print('PREPARED',project_id,q['N'],len(ops),q['lexical_states'],calls['state'],flush=True)
    put(work/'INPUT_INDEX.json',contexts);put(work/'MAIN_PARENT_INDEX.json',[])
    put(work/'NATIVE_INTAKE.json', dict(contexts=records))
    return contexts


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=prepare.__doc__)
    for name in ('archive', 'selection', 'config', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    prepare(args.archive, args.selection, args.config, args.output)
