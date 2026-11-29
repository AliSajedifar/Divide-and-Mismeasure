"""New explicit canonical conditions; historical inputs and readers stay intact.

No learned affinity is an evaluation graph. New Go/Python inputs consume saved
native records. Java/JS reuse authenticated native cohorts and exact owner rows.
"""
import copy
import importlib
from collections import Counter
from pathlib import Path
from common.io import ROOT, digest, read_json, write_json
from common.contracts import validate_input
from adapter.stream import Store, ingest
from adapter.reduce import Calls, entity, file_index
from evaluation import contracts as c
from evaluation.prepare import prepare_subject
from evaluation.readers.support import sha256, source_bytes
from evaluation.reporting import read_jsonl, write_jsonl

def verified(path, binding):
    path=Path(path)
    c.require(path.stat().st_size==binding.get('bytes',binding.get('byte_length')), 'MEMBER_BYTES:'+str(path))
    c.require(sha256(path)==binding['sha256'], 'MEMBER_HASH:'+str(path))
    return path


def member(slot, name, input_root):
    entry=next(x for x in slot['package_members'] if x['name']==name)
    return verified(input_root/entry['path'],entry)


def axis(slot, input_root):
    """Explicit aliases only; never assume row order is canonical identity."""
    lang=slot['language']
    if lang=='java':
        p=member(slot,'entity-order-manifest.json',input_root);rows=read_json(p)['entries']
        mapping={r['native_alias']:r['canonical_id'] for r in rows}
    elif lang=='go':
        p=member(slot,'entity-order-manifest.json',input_root);d=read_json(p)['data']
        ids=d['emitted_unit_ids'];mapping={u:u for u in ids}
        rows=[r for r in read_json(member(slot,'units.json',input_root))['data']['records'] if r['emitted']]
        c.require({r['unit_id'] for r in rows}==set(ids),'GO_EMITTED_AXIS')
    else:
        p=member(slot,'unit-map.jsonl',input_root);rows=read_jsonl(p)
        mapping={r['alias']:r['id' if lang=='python' else 'file_id'] for r in rows}
    c.require(len(mapping)==len(rows)==len(set(mapping.values())), 'NON_BIJECTIVE_NATIVE_AXIS')
    return mapping,rows,dict(path=str(p),sha256=sha256(p),count=len(rows),mapping_sha256=digest(mapping))


def graph_key(data):
    return digest(dict(policy=data['calls']['policy'], state=data['calls']['state'],
                       edges=sorted((r['source_id'],r['target_id'],r['site_count']) for r in data['calls']['edges'])))


def project_calls(calls, ids):
    result=copy.deepcopy(calls)
    result['edges']=[e for e in calls['edges'] if e['source_id'] in ids and e['target_id'] in ids]
    result['counts']={'accepted_directed_pairs':len(result['edges']),
                      'accepted_distinct_pair_sites':sum(e['site_count'] for e in result['edges'])}
    result['projection_provenance']={'parent_channel_sha256':digest(calls),
        'parent_counts':calls['counts'],'parent_exclusions':calls['exclusions'],
        'rule':'retain exact directed keyed counts with both endpoints in fixed canonical U; isolates retained'}
    result['exclusions']={'parent_pairs_outside_canonical_U':len(calls['edges'])-len(result['edges'])}
    result.pop('mapping_diagnostics',None)
    return result


def project_operations(old_record, data, target):
    old=read_json(old_record['view_path']);c.identity(old,'view_id')
    op_path=Path(old_record['view_path']).with_name('operations.jsonl')
    c.require(sha256(op_path)==old['operations_sha256'],'PARENT_OPERATION_HASH')
    ids={e['id'] for e in data['entities']}
    operations=[r for r in read_jsonl(op_path) if r['owner_entity_id'] in ids]
    v=copy.deepcopy(old);v.pop('view_id')
    v.update({k:data[k] for k in ('input_id','population_id','artifact_set_id','entity_unit')})
    v['inventories']={u:copy.deepcopy(old['inventories'].get(u,dict(state='unknown',eligible_operation_count=0,
        reason_codes=['NO_NATIVE_PROGRAM_OR_REGION_INVENTORY'],basis='New canonical physical source has no retained operation inventory'))) for u in sorted(ids)}
    counts=Counter(r['owner_entity_id'] for r in operations)
    for u,r in v['inventories'].items():r['eligible_operation_count']=counts[u]
    v.update(eligible_operation_count=len(operations),missing_inventory_entity_count=sum(r['state']!='complete' for r in v['inventories'].values()),
        missing_name_count=sum(r['simple_name'] is None for r in operations),missing_signature_count=sum(r['signature'] is None for r in operations))
    v['chd_state']='unavailable' if v['missing_inventory_entity_count'] or v['missing_name_count'] else 'available'
    v['chm_state']='unavailable' if v['missing_inventory_entity_count'] or v['missing_signature_count'] else 'available'
    v['scope_status']='FULL' if v['chd_state']=='available' else 'UNKNOWN'
    v['metadata']={'ned':dict(applicable=False,reason='UNJUSTIFIED_SIZE_BAND_UNIT',basis='Canonical FILE population'),
        'projection':dict(parent_view_id=old['view_id'],parent_metadata=old['metadata'],removed_operations=old['eligible_operation_count']-len(operations),
        qualification='Parent anonymous/scope exclusion totals describe parent population; no invented canonical totals')}
    v['provenance']={'projection_recipe':'exact_owner_subset_with_unknown_added_inventory_v1','parent_view_path':old_record['view_path'],
        'parent_view_sha256':sha256(old_record['view_path']),'parent_operations_sha256':sha256(op_path),
        'operation_content_sha256':digest(operations)}
    write_jsonl(target/'operations.jsonl',operations);v['operations_sha256']=sha256(target/'operations.jsonl');v['view_id']=digest(v)
    c.operation_view(v,operations,data);write_json(target/'view.json',v)
    return dict(status='prepared',view_path=str((target/'view.json').resolve()),view_id=v['view_id'],
                producing_provenance='C01 exact-owner projection; added unparsed physical files remain unknown')


def build(slot, old_subject, old_prepared, config, *, input_root, output_root):
    input_root, output_root = Path(input_root), Path(output_root)
    lang=old_subject['language'];project=old_subject['project']
    mapping,axis_rows,axis_binding=axis(slot, input_root);ids=set(mapping.values())
    source=slot['source_identity'];revision=source.get('revision',source.get('frozen_commit'))
    native=next(r for r in slot['parser_members'] if r['path'].endswith(('canonical-bundle.json','semantic-bundle.json','native.json','semantic/bundle.json')))
    old=read_json(old_subject['input_path']);c.identity(old,'input_id')
    c.require(sha256(old_subject['input_path'])==old_subject['manifest_record']['input_sha256'],'OLD_INPUT_HASH')
    target=output_root/'inputs'/lang/project/'conditions/comparison-v1/canonical'
    target.mkdir(parents=True,exist_ok=True)
    summary=dict(language=lang,project=project,source_slot=slot['slot_id'],source_identity=source,axis_binding=axis_binding,
        native_binding=native,prior_input_id=old['input_id'],prior_N=len(old['entities']),N=len(ids),
        source_mapping='exact native cohort and canonical IDs; no cross-revision mapping',condition='canonical')
    if lang=='java':
        c.require(revision==old['revision'] and native['sha256']==old_subject['intake']['sha256'],'JAVA_SOURCE_BINDING')
        c.require(ids=={e['id'] for e in old['entities']},'JAVA_AXIS_NOT_IDENTICAL')
        data=old;s=old_subject;prepared=old_prepared
        summary['action']='REUSE_EXACT_INPUT_AND_C01_OPERATIONS'
        summary['resolution_summary']={'state':'UNKNOWN_HISTORICAL_COARSE','reason':'No native re-extraction solely for diagnostics'}
    else:
        if lang in ('go','python'):
            scratch=output_root/'native_leaves'/lang/project;receipt_path=scratch/'intake_receipt.json'
            store=Store(scratch)
            if receipt_path.exists():
                receipt=read_json(receipt_path)
                c.require(receipt['sha256']==native['sha256'],'FRESH_SPOOL_BINDING')
            else:
                c.require(not any(scratch.glob('*.jsonl')),'INCOMPLETE_SPOOL_REQUIRES_EXPLICIT_REPAIR')
                receipt=ingest(input_root/native['path'],store,lang)
                c.require(receipt['sha256']==native['sha256'] and receipt['read_bytes']==native['bytes'],'NATIVE_INTAKE_HASH')
                write_json(receipt_path,receipt)
            analysis=next(store.rows('analysis'))
            if lang=='python':c.require(analysis['implementation']=='m2m-python-parser-0.4.8-namespace-receipt' and analysis['contract']=='m2m-common-semantic-1.1','PYTHON_NEW_SCHEMA')
            entities,calls,traces,details=importlib.import_module('adapter.'+lang).read(store,config,old_subject['native_selection'])
            byid={e['id']:e for e in entities};c.require(ids<=set(byid),'CANONICAL_UNITS_NOT_ADMITTED_BY_READER')
            files=file_index(store,'file' if lang=='go' else 'source_files')
            for r in axis_rows:
                fid=r['file_id'];expected=r['source_sha256']
                c.require(files[fid]['path']==r['path'] and files[fid]['sha256']==expected,'AXIS_SOURCE_BYTE_BINDING')
            summary['resolution_summary']=calls['mapping_diagnostics']
            calls=project_calls(calls,ids);entities=[byid[u] for u in sorted(ids)]
            selection=dict(old_subject['native_selection'],native_path=str((input_root/native['path']).resolve()),
                package_root=str((input_root/slot['parser_root']).resolve()),revision=revision,expected_sha256=native['sha256'],expected_bytes=native['bytes'],
                cohort='BL-C02_MAIN_CANONICAL_'+lang,producer=slot['recorded_producer_identity'])
            summary['action']='NEW_NATIVE_COHORT_AND_CANONICAL_INPUT';summary['intake']=receipt
        else:
            c.require(revision==old['revision'] and native['sha256']==old_subject['intake']['sha256'],'JS_SOURCE_COHORT_BINDING')
            store=Store(old_subject['scratch_path']);files=file_index(store)
            old_ids={e['id'] for e in old['entities']};added=ids-old_ids
            added_entities=[r for r in store.rows('entities') if r.get('file_id') in added]
            c.require(not added_entities,'ADDED_JS_ENTITY_GRAPH_REBUILD_REQUIRED')
            byid={e['id']:e for e in old['entities']}
            for r in axis_rows:
                f=files[r['file_id']]
                c.require(f['path']==r['path'] and f['original_hash']==r['original_sha256'],'JS_EXACT_OWNER_BYTE_BINDING')
                if r['file_id'] not in byid:
                    # No parser inventory is not proof of an empty lexical row.
                    byid[r['file_id']]=entity(f,f,'FILE')
            entities=[byid[u] for u in sorted(ids)];calls=project_calls(old['calls'],ids)
            diagnostics=Calls([])
            for site in store.rows('invocation_sites'):
                if site['kind'] not in ('CALL','NEW'):continue
                d=site['declared_target'];t=d.get('target',{}).get('reference_kind')
                diagnostics.observe_native(d.get('status'),t,d.get('candidate_completeness'))
                if d.get('status')!='RESOLVED_LOCAL' or t!='LOCAL' or d.get('_candidate_count',0) or d.get('candidate_completeness')!='COMPLETE':
                    diagnostics.unqualified(d.get('status'),t,d.get('candidate_completeness'),d.get('_candidate_count',0))
            summary.update(action='NEW_EXACT_PHYSICAL_AXIS_WITH_REUSED_SOURCE_ROWS',added_unparsed_physical_files=[files[u]['path'] for u in sorted(added)],
                resolution_summary=diagnostics.finish()['mapping_diagnostics'])
            scratch=Path(old_subject['scratch_path']);selection=old_subject['native_selection'];analysis=old['native_analysis']
        data={k:copy.deepcopy(old[k]) for k in ('schema_version','project','language','repository','token_policy','entity_unit')}
        data.update(revision=revision,producer=selection['producer'],native_analysis=analysis,entities=entities,calls=calls,
            artifact_set_id=digest(dict(native=native['sha256'],source=source)),population_policy='main-declared-canonical-axis-v1',
            comparison_provenance=dict(source_slot=slot['slot_id'],axis_binding=axis_binding,native_sha256=native['sha256']))
        data['population_id']=digest(dict(policy=data['population_policy'],entity_unit=data['entity_unit'],entity_ids=sorted(ids)))
        data['input_id']=digest(data);validate_input(data);write_json(target/'input.json',data)
        manifest=dict(schema_version='baseline-input-manifest-v1',**{k:data[k] for k in ('input_id','population_id','artifact_set_id','revision')},
            cohort='BL-C02_MAIN_CANONICAL',input_sha256=sha256(target/'input.json'),native_sha256=native['sha256'],native_bytes=native['bytes'],native_path=str(input_root/native['path']),selected_binding_verified=True)
        write_json(target/'manifest.json',manifest)
        s=dict(language=lang,project=project,entity_count=len(ids),entity_unit=data['entity_unit'],
            **{k:data[k] for k in ('input_id','population_id','artifact_set_id')},input_path=str(target/'input.json'),manifest_path=str(target/'manifest.json'),
            manifest_record=manifest,scratch_path=str(scratch),native_selection=selection)
        prepared=project_operations(old_prepared,data,target/'operations') if lang=='javascript' else prepare_subject(s,output_root/'operations')
    summary.update(**{k:data[k] for k in ('input_id','population_id','artifact_set_id','entity_unit')},input_path=s['input_path'],
        input_sha256=sha256(s['input_path']),training_ids_sha256=digest(sorted(ids)),scored_ids_sha256=digest(sorted(ids)),
        graph_keyed_sha256=graph_key(data),operation_view_id=prepared['view_id'],
        native_role_counts=dict(Counter(str(e.get('native_role')) for e in data['entities'])),
        native_origin_counts=dict(Counter(str(e.get('native_origin')) for e in data['entities'])),
        lexical_states=dict(Counter(e['lexical']['state'] for e in data['entities'])),
        identity_witness=dict(axis_member=axis_binding,recipe='Full axis checked against native owner IDs/path/source hashes; unchanged Java uses identical authenticated canonical payload',checked_rows=len(ids)))
    write_json(target/'comparison_binding.json',summary)
    return s,prepared,summary
