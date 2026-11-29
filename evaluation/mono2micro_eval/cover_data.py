"""Exact native-cover bindings and reproduction of the adopted AI reference projection."""
import copy
import csv
import io
from collections import Counter,defaultdict
from .contracts import require,stable,digest,InputError


def load_business_reference(config,store):
    raw=store.read(config['csv']);rows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    definitions=list(csv.DictReader(io.StringIO(store.read(config['definitions']).decode('utf-8-sig'))))
    supplied=store.json(config['projection'])
    require(supplied['policy_id']=='ai_single_responsibility_business_v1' and digest(raw)==supplied['source_csv_sha256'],'REFERENCE_SOURCE_IDENTITY_MISMATCH')
    boundaries={(r['subject'],r['version'],r['label_id']) for r in definitions if r['vocabulary_kind']=='BOUNDARY' and r['label_id'] not in ('TECHNICAL','PRESENTATION','MIXED','UNRESOLVED','NOT_APPLICABLE')}
    selected=[];exclusions=[];all_ids=defaultdict(set)
    for ordinal,row in enumerate(rows,2):
        subject=row['subject'];eid=row['canonical_entity_id'];require(eid not in all_ids[subject],'DUPLICATE_REFERENCE_ID');all_ids[subject].add(eid)
        label=[subject,row['definitions_version'],row['primary_boundary']];reasons=[]
        if row['labeling_eligible']!='true':reasons.append('NOT_LABELING_ELIGIBLE')
        if row['reference_status']!='MODEL_ADJUDICATED_REFERENCE_CANDIDATE':reasons.append('NOT_MODEL_REFERENCE_CANDIDATE')
        if tuple(label) not in boundaries:reasons.append('NO_DEFINED_BUSINESS_PRIMARY')
        if row['secondary_boundaries']!='NONE':reasons.append('SECONDARY_BOUNDARY_PRESENT')
        if row['sharing_status']!='SINGLE_RESPONSIBILITY':reasons.append('NOT_SINGLE_RESPONSIBILITY')
        if reasons:exclusions.append({'subject':subject,'canonical_entity_id':eid,'source_csv_record':ordinal,'reasons':reasons})
        else:selected.append({'subject':subject,'canonical_entity_id':eid,'source_csv_record':ordinal,'source_path':row['source_path'],
                'source_sha256':row['source_sha256'],'reference_label':label,'protocol_version':row['protocol_version'],
                'reference_status':row['reference_status'],'confidence':row['confidence'],'ambiguity':row['ambiguity']})
    require(selected==supplied['records'],'REFERENCE_PROJECTION_MISMATCH')
    # All excluded identities and each predicate outcome must be reproduced, including anonymous records.
    require(exclusions==supplied['exclusions'],'REFERENCE_EXCLUSION_MISMATCH')
    counts=dict(Counter(r['subject'] for r in selected))
    require(counts==supplied['selection_counts'] and len(rows)==supplied['original_records'] and len(selected)==supplied['selected_records'] and len(exclusions)==supplied['excluded_records'],'REFERENCE_COUNTS_MISMATCH')
    return {'policy_id':supplied['policy_id'],'records':selected,'exclusions':exclusions,'all_ids':all_ids,'source_rows':rows,
            'source_csv_sha256':digest(raw),'projection_sha256':digest(store.read(config['projection'])),'definitions_sha256':digest(store.read(config['definitions'])),
            'selection_counts':counts,'interpretation':supplied['interpretation']}


def apply_identity_overlay(run,project,overlay_ref,store):
    if not overlay_ref:return run,[]
    overlay=store.json(overlay_ref)
    require(overlay['schema_version']=='mono2micro_exact_identity_overlay_v1' and overlay['policy_id']=='pinned_javaparser_render_and_range_v1','UNSUPPORTED_IDENTITY_OVERLAY')
    records=[r for r in overlay['records'] if r['run_id']==run['run_id']]
    if not records:return run,[]
    proof=store.json(overlay['proof']);proofs={r['proof_record_id']:r for r in proof['records']}
    require(run['method_id']=='mo2om' and run['binding']['kind']=='r10-ledger','OVERLAY_BINDING_ROUTE_MISMATCH')
    changed=copy.deepcopy(run);index={r['mapping_record_id']:r for r in changed['binding']['records']};touched=set()
    assignment_digest=digest(store.read(run['artifacts']['assignment']));axis_digest=digest(store.read(run['artifacts']['axis']))
    for item in records:
        key=item['mapping_record_id'];require(key in index and key not in touched,'INVALID_OVERLAY_RECORD');touched.add(key)
        current=index[key];require(stable(current)==item['before_record_sha256'] and current['mapping_status']=='UNRESOLVED','IDENTITY_OVERLAY_PREIMAGE_MISMATCH')
        require(item['source_snapshot_id']==project['source_snapshot_id'] and item['assignment_sha256']==assignment_digest and item['axis_sha256']==axis_digest,'IDENTITY_OVERLAY_SOURCE_MISMATCH')
        require(item['native_key']==current['native_key'] and item['native_ordinal']==current['native_ordinal'] and item['canonical_id'] in current['candidate_canonical_ids'],'IDENTITY_OVERLAY_AXIS_MISMATCH')
        decisive=proofs[item['proof_record_id']]
        require(decisive['canonical_id']==item['canonical_id'] and item['stored_source_sha256']==item['reproduced_source_sha256']==decisive['render_sha256'],'IDENTITY_OVERLAY_RENDER_MISMATCH')
        require(proof['subjects'][run['subject_id']]['input']['sha256']==item['combined_input_sha256'],'IDENTITY_OVERLAY_INPUT_MISMATCH')
        current.update(canonical_entity_id=item['canonical_id'],mapping_status='EXACT_TRANSFORMED_ID')
    newly_omitted=overlay.get('newly_proven_omissions',{}).get(run['run_id'],[])
    for omission in newly_omitted:
        decisive=proofs[omission['proof_record_id']]
        require(omission['canonical_id'] in {d['canonical_id'] for d in decisive['duplicate_name_declarations']} and omission['canonical_id']!=decisive['canonical_id'],'INVALID_OVERWRITE_OMISSION_PROOF')
    changed['known_omitted_ids']=sorted(set(run.get('known_omitted_ids',[]))|{x['canonical_id'] for x in newly_omitted})
    changed['_identity_overlay_digest']=digest(store.read(overlay_ref))
    return changed,records


def build_cover_views(candidate,bound,ev):
    require(not bound['native_descriptors'].get('unresolved_native_rows'),'UNRESOLVED_NATIVE_ID',status='UNAVAILABLE')
    fatal=[i for i in bound['issues'] if i['reason_code'] not in ('OVERLAPPING_MEMBERSHIP','UNACCOUNTED_CANONICAL_IDS')]
    if fatal:
        issue=fatal[0];require(False,issue['reason_code'],issue.get('detail',''),issue['status'])
    require(not bound['unaccounted'],'UNACCOUNTED_CANONICAL_IDS',str(len(bound['unaccounted'])),'UNAVAILABLE')
    source=defaultdict(set)
    for entity,service in bound['native_descriptors']['canonical_membership_pairs']:source[entity].add(service)
    types={eid:set() for eid in ev['units']['TYPE']};operations={oid:set() for oid in ev['operations']}
    panel_issues={}
    if candidate.unit=='TYPE':
        for eid,services in source.items():types[eid].update(services)
        try:
            if ev.get('owner_issue'):
                issue=ev['owner_issue'];raise InputError(issue['reason_code'],issue.get('detail',''),issue['status'])
            for oid,op in ev['operations'].items():
                require(op.get('owner_id') in types,'INVALID_OPERATION_OWNER',oid)
                operations[oid].update(types[op['owner_id']])
        except InputError as exc:
            panel_issues['operation']=exc.record();operations={oid:set() for oid in operations}
    else:
        require(candidate.unit=='EXECUTABLE','COVER_UNIT_NOT_SUPPORTED',candidate.unit,'UNAVAILABLE')
        owners=ev.get('executable_owners',{})
        for eid,services in source.items():
            if eid in operations:operations[eid].update(services)
        try:
            if ev.get('owner_issue'):
                issue=ev['owner_issue'];raise InputError(issue['reason_code'],issue.get('detail',''),issue['status'])
            for eid,services in source.items():
                require(eid in owners,'OWNER_LINK_NOT_AVAILABLE',eid,'UNAVAILABLE')
                owner=owners[eid];require(owner in types,'CONTRADICTORY_OWNER_LINK',eid)
                types[owner].update(services)
        except InputError as exc:
            panel_issues['type']=exc.record();types={eid:set() for eid in types}
    native_services={s for _,s,_ in candidate.memberships if s is not None};op_services={s for ss in operations.values() for s in ss};type_services={s for ss in types.values() for s in ss}
    coverage={'native_unit':candidate.unit,'native_K':len(native_services),'requested_K':candidate.metadata.get('requested_k'),
        'K_op':len(op_services),'TYPE_cover_K':len(type_services),'native_groups_outside_operation_panel':sorted(native_services-op_services),
        'canonical_base_in_native_unit':len(bound['base']),'assigned_native_entities':len(bound['assigned']),
        'serialized_native_axis_count':candidate.metadata.get('serialized_native_axis_count'),
        'base_TYPEs':len(types),'assigned_TYPEs':sum(bool(v) for v in types.values()),'TYPE_membership_mass':sum(map(len,types.values())),
        'split_TYPE_count':sum(len(v)>1 for v in types.values()),'base_operations':len(operations),'assigned_operations':sum(bool(v) for v in operations.values()),
        'operation_membership_mass':sum(map(len,operations.values())),'operation_overlap_count':sum(len(v)>1 for v in operations.values())}
    if panel_issues:
        coverage['panel_issues']=panel_issues
        fields={'type':('TYPE_cover_K','assigned_TYPEs','TYPE_membership_mass','split_TYPE_count'),
                'operation':('K_op','assigned_operations','operation_membership_mass','operation_overlap_count','native_groups_outside_operation_panel')}
        for panel in panel_issues:
            for field in fields[panel]:coverage[field]=None
    return types,operations,coverage
