"""Two explicit supplementary cover-size views over preserved native outputs."""
from collections import Counter, defaultdict
from pathlib import Path
from . import adapters, mapping
from .artifacts import Artifacts
from .contracts import InputError, PreflightError, require, outcome, stable, digest, unique_index
from .engine import read_request, implementation_identity
from .reporting import write_json

PROFILE = 'mono2micro_supplementary_cover_size_v1'
NATIVE_ID = 'NED_native_cover_membership_5_20_v1'
OWNER_ID = 'NED_owner_type_cover_membership_5_20_v1'
OWNER_POLICY = 'all_included_assigned_executables_owner_union_v1'


def cover_ned(pairs):
    """Count distinct entity/service pairs, with None as the established abstention."""
    groups = defaultdict(set)
    seen = set()
    duplicates = 0
    for entity, service in pairs:
        if service is None:
            continue
        require(isinstance(entity, str) and isinstance(service, str), 'INVALID_COVER_MEMBERSHIP')
        if (entity, service) in seen: duplicates += 1
        seen.add((entity, service)); groups[service].add(entity)
    sizes = {s:len(es) for s,es in sorted(groups.items()) if es}
    unique = {e for es in groups.values() for e in es}
    mass = sum(sizes.values()); outside = sum(n for n in sizes.values() if n < 5 or n > 20)
    memberships_per_entity = Counter(e for e,_ in seen)
    support = {'sizes': sizes, 'active_services': list(sizes), 'nonempty_cover_K':len(sizes),
               'distinct_assigned_entities': len(unique), 'membership_mass':mass,
               'out_of_band_membership_mass':outside, 'duplicated_membership_mass':mass-len(unique),
               'overlapping_entity_count':sum(n > 1 for n in memberships_per_entity.values()),
               'exact_duplicate_pairs_removed': duplicates, 'band_inclusive':[5,20]}
    return outcome('VALUE' if mass else 'UNDEFINED', None if mass else 'EMPTY_MEMBERSHIP_MASS',
                   outside/mass if mass else None, support)


def owner_cover_ned(pairs, owners, eligible_types, named_operations=()):
    """Missing/contradictory required links block this view, never a partial union."""
    pairs = list(pairs); named_operations=set(named_operations)
    native_services={s for _,s in pairs if s is not None}
    projected=[]; named_services=set(); implicit_presence=set()
    try:
        for executable, service in pairs:
            if service is None: continue
            require(executable in owners, 'OWNER_LINK_NOT_AVAILABLE', executable, 'UNAVAILABLE')
            owner=owners[executable]
            require(isinstance(owner,str), 'CONTRADICTORY_OWNER_LINK',executable)
            require(owner in eligible_types, 'OWNER_TYPE_NOT_ELIGIBLE',executable)
            projected.append((owner,service))
            if executable in named_operations: named_services.add(service)
            else: implicit_presence.add(service)
        result=cover_ned(projected)
        result['support'].update(split_TYPE_count=result['support']['overlapping_entity_count'],
            unique_TYPE_count=result['support']['distinct_assigned_entities'], eligible_TYPE_count=len(eligible_types),
            native_executable_K=len(native_services), services_with_named_operations=sorted(named_services),
            services_without_named_operations=sorted(native_services-named_services),
            services_with_non_operation_executables=sorted(implicit_presence),
            owner_deduplications_within_services=result['support']['exact_duplicate_pairs_removed'])
        return result
    except InputError as exc:
        return outcome(exc.status,exc.reason,support={'detail':exc.detail,'native_executable_K':len(native_services)})


def source_axis(project, store):
    """Read only existing identity/owner/operation eligibility; do not execute a parser."""
    data, observation = store.json(project['evidence'],with_observation=True)
    require(project['evidence_format']=='java-canonical-2.1', 'OWNER_SOURCE_FORMAT_NOT_SUPPORTED', status='UNAVAILABLE')
    require(data['analysis']['schema_version']=='2.1' and len(data['repository_snapshots'])==1
            and data['repository_snapshots'][0]['id']==project['source_snapshot_id'], 'SOURCE_SNAPSHOT_MISMATCH')
    if project.get('completion'):
        completion=store.json(project['completion'])
        require(completion['canonicalSha256']==observation['observed_sha256'] and completion['outcome']=='SUCCESS', 'SOURCE_COMPLETION_MISMATCH')
    else:
        require(project.get('inventory_complete') is True, 'COMPLETION_EVIDENCE_NOT_AVAILABLE',status='UNAVAILABLE')
    registry=unique_index(data['entities'],'id')
    executable_records=data['executables']
    grouped=defaultdict(list)
    for x in executable_records: grouped[x['entity_id']].append(x)
    types={k for k,v in registry.items() if v['kind']=='TYPE' and v['inclusion_state']=='INCLUDED'}
    executable_ids={k for k,v in registry.items() if v['kind']=='EXECUTABLE' and v['inclusion_state']=='INCLUDED'}
    owners={}; operations=set(); owner_rows=[]
    for eid in sorted(executable_ids):
        choices=grouped[eid]
        owner_values={x.get('owner_type_id') for x in choices}
        owner=next(iter(owner_values)) if len(choices)==1 and len(owner_values)==1 else None
        if registry[eid].get('owner_id') != owner: owner=None
        if choices: owners[eid]=owner
        op=choices[0] if len(choices)==1 else {}
        named=(op.get('executable_kind') in ('METHOD','CONSTRUCTOR') and op.get('implicit') is False and op.get('origin')=='HANDWRITTEN')
        if named: operations.add(eid)
        owner_rows.append({'executable_id':eid,'owner_type_id':owner,'named_operation':named,
                           'implicit':op.get('implicit'),'origin':op.get('origin'),'executable_kind':op.get('executable_kind')})
    axis={'schema_version':'mono2micro_owner_axis_slice_v1','source_snapshot_id':project['source_snapshot_id'],
          'source':observation, 'eligible_TYPE_ids':sorted(types), 'executables':owner_rows,
          'selection':'entities.inclusion_state == INCLUDED; executables.owner_type_id; named operations are HANDWRITTEN, nonimplicit METHOD/CONSTRUCTOR'}
    return axis, {'units':{'TYPE':types,'EXECUTABLE':executable_ids}}, owners, operations, data


def compute_sizes(manifest_path, out, candidate_scope=None, observer=None):
    """Ordinary request/adapter route, loading shared source once per project."""
    manifest_path=Path(manifest_path).resolve(); out=Path(out)
    if out.exists(): raise PreflightError('OUTPUT_ALREADY_EXISTS',str(out))
    try:
        request=read_request(manifest_path)
        if candidate_scope: request['candidate_scope']=candidate_scope
        store=Artifacts(manifest_path.parent,request.get('root_mappings'))
        runs=[r for r in request['runs'] if r['method_id'] in ('mo2om','magnet')]
        out.mkdir(parents=True); (out/'inputs').mkdir()
        packet={'schema_version':'mono2micro_supplementary_size_v1','profile_id':PROFILE,
                'implementation':implementation_identity(),'request':request['_request_artifact'],
                'candidate_scope':request.get('candidate_scope','representative'),
                'policies':{NATIVE_ID:'Actual native ordered dictionary axis; distinct entity/service pairs; only standalone [-1] is no membership.',
                            OWNER_ID:OWNER_POLICY+': all saved assigned INCLUDED executables, including verified implicit executables; eligible owner TYPE union within each service; split TYPEs retained across services.'},
                'results':[],'input_slices':{},'inventories':{},'source_issues':[]}
        def save_slice(name, value):
            path=out/'inputs'/name;write_json(path,value)
            record={'path':'inputs/'+name,'sha256':digest(path.read_bytes())}
            packet['input_slices'][name]=record;return record
        for project in request['projects']:
            project_runs=[r for r in runs if r['subject_id']==project['subject_id']]
            if not project_runs: continue
            source_problem=None
            try:
                axis, ev, owners, operations, data=source_axis(project,store)
                axis_ref=save_slice(stable(project['subject_id'])[:12]+'-owner-axis.json',axis)
                if observer: observer(project,data,axis,request,store)
            except InputError as exc:
                source_problem=exc; packet['source_issues'].append(dict(exc.record(),subject_id=project['subject_id']))
                ev=owners=operations=axis_ref=None
            for run in project_runs:
                require(run.get('source_snapshot_id',project['source_snapshot_id'])==project['source_snapshot_id'],'RUN_SOURCE_SNAPSHOT_MISMATCH')
                run['source_snapshot_id']=project['source_snapshot_id']
                candidates=adapters.read(run,store)
                require(len({c.candidate_id for c in candidates})==len(candidates),'DUPLICATE_OR_INVALID_CANDIDATE_ID')
                native_axis=None
                if run['method_id']=='mo2om': native_axis=list(store.json(run['artifacts']['axis']))
                slice_data={'run_id':run['run_id'],'source_snapshot_id':project['source_snapshot_id'],
                            'artifact_refs':run['artifacts'],'candidates':[]}
                if native_axis is not None: slice_data['native_axis']=native_axis
                native_axis_ids=None
                if run['method_id']=='magnet':
                    native_axis_ids=[x['canonical_id'] for x in store.json(run['artifacts']['axis'])]
                    slice_data['canonical_executable_axis']=native_axis_ids
                    slice_data['owner_axis']=axis_ref
                pending=[]
                for candidate in candidates:
                    if request.get('candidate_scope','representative')!='all-exported' and not candidate.representative: continue
                    metric_id=NATIVE_ID if run['method_id']=='mo2om' else OWNER_ID
                    policy='native_axis_cover_v1' if metric_id==NATIVE_ID else OWNER_POLICY
                    row={'run_id':run['run_id'],'method_id':run['method_id'],'subject_id':run['subject_id'],
                         'candidate_id':candidate.candidate_id,'representative':candidate.representative,
                         'source_snapshot_id':project['source_snapshot_id'],'profile_id':PROFILE,
                         'profile_version':'supplementary-cover-size-1','metric_id':metric_id,
                         'view_id':run['run_id']+'/'+candidate.candidate_id+'/'+policy,
                         'unit':'NATIVE_CLASS_DICTIONARY_MEMBERSHIP' if metric_id==NATIVE_ID else 'OWNER_TYPE_COVER_MEMBERSHIP',
                         'scope_status':'NATIVE_AXIS' if metric_id==NATIVE_ID else 'OBSERVED_OWNER_COVER',
                         'main_table_eligible':False,'is_convention':False,'requested_K':candidate.metadata.get('requested_k')}
                    row['result_id']=row['view_id']+'/'+metric_id
                    bound=None
                    if ev is not None:
                        try: bound=mapping.bind(candidate,run,ev,store)
                        except InputError as exc: row['binding_issue']=exc.record()
                    if candidate.issues:
                        issue=candidate.issues[0];result=outcome(issue['status'],issue['reason_code'],support={'issues':candidate.issues})
                    elif metric_id==NATIVE_ID:
                        result=cover_ned((key,service) for key,service,_ in candidate.memberships)
                        labels=[[] for _ in native_axis]
                        for key,service,ordinal in candidate.memberships:
                            require(native_axis[ordinal]==key,'NATIVE_AXIS_ALIGNMENT_MISMATCH')
                            labels[ordinal].append(-1 if service is None else int(service))
                        slice_data['candidates'].append({'candidate_id':candidate.candidate_id,'labels':labels})
                        assigned={key for key,s,_ in candidate.memberships if s is not None}
                        outliers={key for key,s,_ in candidate.memberships if s is None}
                        inventory={'native_axis_size':len(native_axis),'native_outlier_count':len(outliers),
                                   'assigned_native_entities':len(assigned),'true_overlap_entities':result['support']['overlapping_entity_count']}
                        if bound:
                            unresolved={o:(k,s) for k,s,o in bound['native_descriptors']['unresolved_native_rows']}
                            inventory.update(canonical_base_count=len(bound['base']), canonical_omitted_ids=sorted(bound['known_omitted']),
                                resolved_assigned_canonical_ids=sorted(bound['assigned']), resolved_unassigned_canonical_ids=sorted(bound['unassigned']),
                                unresolved_assigned_native_identities=[{'ordinal':o,'native_key':k} for o,(k,s) in sorted(unresolved.items()) if s is not None],
                                unresolved_unassigned_native_identities=[{'ordinal':o,'native_key':k} for o,(k,s) in sorted(unresolved.items()) if s is None],
                                canonical_unaccounted_ids=sorted(bound['unaccounted']), canonical_count_basis=bound['native_descriptors']['resolved_count_basis'])
                        else: inventory['canonical_binding']='UNAVAILABLE'
                        packet['inventories'][run['run_id']]=inventory
                        result['support'].update(native_axis_size=len(native_axis),outlier_count=len(outliers),native_K=result['support']['nonempty_cover_K'],
                                                 canonical_coverage=inventory,
                                                 limitation='Native simple-name dictionary may overwrite or omit source TYPEs; canonical mapping does not harden overlap.')
                    elif source_problem:
                        result=outcome(source_problem.status,source_problem.reason,support={'detail':source_problem.detail})
                    elif bound is None:
                        result=outcome('UNAVAILABLE','CANONICAL_EXECUTABLE_BINDING_NOT_AVAILABLE')
                    elif any(x['reason_code'] not in ('UNACCOUNTED_CANONICAL_IDS',) for x in bound['issues']):
                        issue=next(x for x in bound['issues'] if x['reason_code']!='UNACCOUNTED_CANONICAL_IDS')
                        result=outcome(issue['status'],issue['reason_code'],support={'issues':bound['issues']})
                    else:
                        result=owner_cover_ned(bound['native_descriptors']['canonical_membership_pairs'],owners,ev['units']['TYPE'],operations)
                        slice_data['candidates'].append({'candidate_id':candidate.candidate_id,'requested_k':candidate.metadata.get('requested_k'),
                            'labels':[bound['membership'].get(e) for e in native_axis_ids],
                            'native_artifact':candidate.metadata.get('native_artifact')})
                        result['support'].update(assigned_executable_count=len(bound['assigned']),canonical_executable_base_count=len(bound['base']))
                    row.update(result);pending.append(row)
                source_refs=[]
                for ref in run['artifacts'].values():
                    if isinstance(ref,dict) and 'path' in ref:
                        key=str(store.path(ref['path']))+('!'+ref['member'] if ref.get('member') else '')
                        if key in store.observed: source_refs.append(store.observed[key])
                slice_data['source_observations']=source_refs
                ref=save_slice(stable(run['run_id'])[:12]+'-assignments.json',slice_data)
                for row in pending:
                    row['input_slices']=[ref]+([axis_ref] if row['metric_id']==OWNER_ID and axis_ref else [])
                    row['input_fingerprint']=stable({'slices':row['input_slices'],'metric_id':row['metric_id'],'profile':PROFILE,
                                                     'implementation':packet['implementation']['source_fingerprint']})
                    packet['results'].append(row)
        packet['artifacts']=list(store.observed.values())
        write_json(out/'supplementary_sizes.json',packet)
        return packet
    except InputError as exc:
        raise PreflightError(exc.reason,exc.detail,exc.status) from exc
