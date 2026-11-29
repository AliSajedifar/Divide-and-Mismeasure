"""Additive native-cover dispatch within the saved-output evaluator."""
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
import math,time,json
from . import __version__,adapters,evidence,mapping
from .contracts import require,stable,digest,InputError,PreflightError
from .engine import prepare_evaluation,implementation_identity
from .reporting import write_json
from .cover_data import load_business_reference,apply_identity_overlay,build_cover_views
from .metrics.cover import structural_cover,cohesion_cover,type_cover_size,reference_cover,operation_cache,nonvalue,cover_groups
from .metrics.size import justified

PROFILE='mono2micro_native_cover_v1'


def load_cover_source(project,store):
    ev=evidence.load(project,store,retain_source=True)
    raw=ev.get('_source_bundle')
    if raw is not None:
        registry={r['id']:r for r in raw['entities']};owners={}
        for item in raw['executables']:
            eid=item['entity_id']
            if eid not in ev['units']['EXECUTABLE']:continue
            require(eid not in owners,'DUPLICATE_EXECUTABLE_OWNER',eid)
            require(registry[eid].get('owner_id')==item['owner_type_id'],'CONTRADICTORY_OWNER_LINK',eid)
            owners[eid]=item['owner_type_id']
        ev['executable_owners']=owners
    else:
        # A partial supplied axis is not completed by inference. Its failure is
        # local to owner-dependent projections, not direct operation evidence.
        raw_normalized=store.json(project['evidence']);owners=raw_normalized.get('executable_owners',{})
        ev['executable_owners']=owners if isinstance(owners,dict) else {}
        try:
            require(isinstance(owners,dict),'INVALID_EXECUTABLE_OWNER_MAP')
            for eid,owner in owners.items():
                require(isinstance(eid,str) and isinstance(owner,str),'INVALID_EXECUTABLE_OWNER_MAP')
                require(eid in ev['units'].get('EXECUTABLE',set()) and owner in ev['units'].get('TYPE',set()),'OWNER_AXIS_ID_OUTSIDE_POPULATION',eid)
                if eid in ev['operations']:
                    require(ev['operations'][eid].get('owner_id')==owner,'CONTRADICTORY_OWNER_LINK',eid)
        except InputError as exc:ev['owner_issue']=exc.record()
    ops=set(ev['operations']);all_edges=ev['graphs'].get('EXECUTABLE')
    ev['operation_graph']=None if all_edges is None else [(u,v,n) for u,v,n in all_edges if u in ops and v in ops]
    ev['operation_graph_scope']={'eligible_operation_count':len(ops),
        'source_EXECUTABLE_pair_count':len(all_edges) if all_edges is not None else None,
        'excluded_nonoperation_pair_count':sum(u not in ops or v not in ops for u,v,n in all_edges) if all_edges is not None else None,
        'excluded_nonoperation_callsite_mass':sum(n for u,v,n in all_edges if u not in ops or v not in ops) if all_edges is not None else None,
        'excluded_nonoperation_log1p_weight':math.fsum(math.log1p(n) for u,v,n in all_edges if u not in ops or v not in ops) if all_edges is not None else None}
    ev['cover_operation_cache']=operation_cache(ev['operations']);ev['cover_service_cache']={}
    return ev


def score_candidate(types,operations,coverage,ev,labels):
    graph_issue=ev.get('graph_issues',{}).get('EXECUTABLE')
    count_mode=ev.get('count_modes',{}).get('EXECUTABLE')
    if graph_issue:results={f:nonvalue(graph_issue['reason_code'],graph_issue['status']) for f in ('SM','ICP','IFN')}
    elif count_mode!='CALLSITE_TARGET_ENTITY':results={f:nonvalue('OPERATION_COUNT_MODE_NOT_SUPPORTED') for f in ('SM','ICP','IFN')}
    else:results=structural_cover(operations,ev['operation_graph'] or [],ev['operation_graph'] is not None)
    for f in ('SM','ICP','IFN'):results[f]['support']['source_graph_scope']=ev['operation_graph_scope']
    if ev.get('operation_issue'):
        issue=ev['operation_issue'];results.update({f:nonvalue(issue['reason_code'],issue['status']) for f in ('CHD','CHM')})
    else:
        results['CHD']=cohesion_cover(operations,ev['cover_operation_cache'],False,ev['cover_service_cache'])
        results['CHM']=cohesion_cover(operations,ev['cover_operation_cache'],True,ev['cover_service_cache'])
    for f in ('CHD','CHM'):results[f]['support']['native_groups_outside_operation_panel']=coverage['native_groups_outside_operation_panel']
    results['NED']=type_cover_size(types);results.update(reference_cover(types,labels))
    if ev.get('unit_policy_issues',{}).get('TYPE'):
        results['NED']=nonvalue('INVALID_UNIT_POLICY','INVALID')
    elif not justified(ev.get('unit_policies',{}).get('TYPE')):
        results['NED']=nonvalue('UNJUSTIFIED_SIZE_BAND_UNIT','NATIVE_ONLY')
    for panel,issue in coverage.get('panel_issues',{}).items():
        families=('SM','ICP','IFN','CHD','CHM') if panel=='operation' else ('NED','Omega','precision','recall','f1')
        results.update({f:nonvalue(issue['reason_code'],issue['status'],{'detail':issue.get('detail','')}) for f in families})
    return results


def cover_comparability(profile_sha256,snapshot,family,view,ev,labels,reference):
    """Identify a measurement task using only its required evidence family."""
    panel=view['panel']
    if panel=='reference':
        dependency={'labels':sorted(labels.items()),'policy':reference['policy_id'],
                    'provenance':{k:reference[k] for k in ('source_csv_sha256','projection_sha256','definitions_sha256')},
                    'representation':'TYPE_presence; fixed_pairs; known_empty_no_positive_pairs'}
    elif family in ('SM','ICP','IFN'):
        dependency={'operation_pairs':ev['operation_graph'],'count_mode':ev['count_modes'].get('EXECUTABLE'),
                    'issue':ev.get('graph_issues',{}).get('EXECUTABLE')}
    elif family in ('CHD','CHM'):dependency=ev['fingerprints'][family]
    else:dependency={'TYPE_policy':ev.get('unit_policies',{}).get('TYPE'),'issue':ev.get('unit_policy_issues',{}).get('TYPE')}
    return stable({'profile':profile_sha256,'snapshot':snapshot,'panel':panel,'family':family,
                   'base':view['base_population'],'scored':view['base_population'] if panel=='reference' else view['scored_population'],
                   'evidence':dependency})


def replay_source(project,run,candidate,ev,bound,types,operations,labels,reference_records,production_rows,store):
    raw=ev['_source_bundle'];registry={r['id']:r for r in raw['entities']};executables={r['entity_id']:r for r in raw['executables']}
    relevant_declarations=[]
    for i,ext in enumerate(raw.get('extensions',[])):
        if ext.get('namespace')!='org.mono2micro.java.staticsemantics':continue
        for j,d in enumerate(ext.get('payload',{}).get('declarations',[])):
            if d.get('kind') in ('EXECUTABLE_DETAIL','PARAMETER') and (d.get('base_entity_id') in operations or d.get('owner_id') in operations):
                relevant_declarations.append({'pointer':f'/extensions/{i}/payload/declarations/{j}','record':d})
    observations=[];sites={x['id']:(i,x) for i,x in enumerate(raw['invocation_sites'])};seen=set()
    for i,r in enumerate(raw['relations']):
        target=r.get('target_reference',{}).get('stable_id');source=r.get('source_id');site=r.get('site_id')
        if r.get('kind')!='INVOKES_DECLARED' or source not in operations or target not in operations:continue
        if (site,target) in seen:continue
        seen.add((site,target));site_index,site_record=sites[site]
        observations.append({'relation_pointer':f'/relations/{i}','site_pointer':f'/invocation_sites/{site_index}',
            'site_id':site,'source_id':source,'target_id':target,'evidence_channel':r['evidence_channel'],'declared_target':r['declared_target'],
            'target_reference':r['target_reference'],'site_caller_id':site_record['caller_id'],'site_declared_target':site_record['declared_target'],
            'site_kind':site_record['kind'],'site_span':site_record.get('span'),'site_exact_source_slice':site_record.get('exact_source_slice')})
    return {'schema_version':'mono2micro_native_cover_source_replay_v1','profile_id':PROFILE,
        'run_id':run['run_id'],'candidate_id':candidate.candidate_id,'source_snapshot_id':project['source_snapshot_id'],
        'original_bundle':project['evidence'],'original_bundle_sha256':digest(store.read(project['evidence'])),
        'slice_digest_note':'SHA-256 of this replay file is recorded externally; it is distinct from the original bundle digest.',
        'assignment_artifact':run['artifacts']['assignment'],'assignment_sha256':digest(store.read(run['artifacts']['assignment'])),
        'assignment_original_text':store.read(run['artifacts']['assignment']).decode('utf-8-sig'),
        'source_files':[{'pointer':f'/source_files/{i}',**{k:x[k] for k in ('id','path','original_hash')},'canonical_utf8_sha256':digest(x['canonical_utf8_text'].encode())} for i,x in enumerate(raw['source_files'])],
        'native_memberships':candidate.memberships,'native_bindings':bound['binding_pairs'],
        'base_TYPE_ids':sorted(types),'TYPE_memberships':{e:sorted(ss) for e,ss in types.items()},
        'operation_memberships':{e:sorted(ss) for e,ss in operations.items()},
        'operations':[dict(ev['operations'][oid],tokens=sorted(ev['cover_operation_cache'][oid].get('tokens',()))) for oid in sorted(operations)],
        'operation_source_records':[{'entity_pointer':'/entities/'+str(next(i for i,r in enumerate(raw['entities']) if r['id']==oid)),
            'registry_name':registry[oid]['name'],'registry_owner_id':registry[oid]['owner_id'],
            'executable_pointer':'/executables/'+str(next(i for i,r in enumerate(raw['executables']) if r['entity_id']==oid)),
            'executable':executables[oid]} for oid in sorted(operations)],
        'signature_and_name_declarations':relevant_declarations,'call_observations':observations,
        'operation_positive_pairs':ev['operation_graph'],'graph_scope':ev['operation_graph_scope'],
        'reference_policy':'ai_single_responsibility_business_v1','reference_records':reference_records,
        'production_results':production_rows}


def evaluate_cover(manifest_path,out,candidate_scope=None,run_filter=None,replay=None):
    started=time.perf_counter()
    request,store,runs,projects,out=prepare_evaluation(Path(manifest_path),out,candidate_scope,run_filter,replay)
    require(request['profile_id']==PROFILE,'COVER_PROFILE_REQUIRED')
    config=json.loads((Path(__file__).parent/'profiles'/f'{PROFILE}.json').read_bytes())
    try:reference=load_business_reference(request['cover_reference'],store)
    except KeyError as exc:raise PreflightError('COVER_REFERENCE_NOT_CONFIGURED',str(exc)) from exc
    except InputError as exc:raise PreflightError(exc.reason,exc.detail,exc.status) from exc
    out.mkdir(parents=True)
    packet={'schema_version':'mono2micro_eval_packet_v2','profile_id':PROFILE,'profile_version':config['profile_version'],
        'profile_contract':config,'profile_sha256':digest((Path(__file__).parent/'profiles'/f'{PROFILE}.json').read_bytes()),
        'evaluator_version':__version__,'implementation':implementation_identity(PROFILE),'processing_state':'IN_PROGRESS',
        'invocation_id':datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'),'request_artifact':request['_request_artifact'],
        'request_manifest':str(manifest_path),'candidate_scope':request.get('candidate_scope','representative'),
        'requested_run_ids':[r['run_id'] for r in runs],'runs':[],'catalog':[],'projects':[],'views':{},'populations':{},'findings':[],
        'reference':{k:v for k,v in reference.items() if k not in ('all_ids','source_rows')},
        'identity_overlay':request.get('identity_overlay'),'chd_name_policy':'java_constructor_executable_detail_source_name_v1'}
    write_json(out/'manifest.json',packet);rows=[];replay_record=None
    def emit(run,candidate,values,types,operations,coverage,labels,bound,ev):
        produced=[]
        for family,value in values.items():
            panel='operation' if family in ('SM','ICP','IFN','CHD','CHM') else ('type' if family=='NED' else 'reference')
            memberships=operations if panel=='operation' else types
            base=set(operations if panel=='operation' else (labels if panel=='reference' else types))
            assignment_known=not coverage.get('binding_issue') and not coverage.get('panel_issues',{}).get('operation' if panel=='operation' else 'type')
            assigned={e for e in base if memberships[e]} if assignment_known else set()
            scored=(base if panel=='reference' else assigned) if assignment_known else set()
            vid=f"{run['run_id']}/{candidate.candidate_id}/{panel}/native_cover_v1"
            for population in (base,scored,assigned):packet['populations'].setdefault(stable(sorted(population)),sorted(population))
            groups=cover_groups({e:memberships[e] for e in base})
            assignment_scope=('FULL' if len(assigned)==len(base) else 'INCOMPLETE') if assignment_known else 'UNKNOWN'
            scope=('FULL' if panel=='reference' or len(scored)==len(base) else 'ASSIGNED_COVER') if assignment_known else 'UNKNOWN'
            view={'panel':panel,'policy':'native_cover_v1','unit':'OPERATION' if panel=='operation' else 'TYPE',
                'base_count':len(base),'scored_count':len(scored),'base_population':stable(sorted(base)),'scored_population':stable(sorted(scored)),
                'assigned_count':len(assigned) if assignment_known else None,'assigned_population':stable(sorted(assigned)) if assignment_known else None,
                'assignment_scope_status':assignment_scope,'scoring_population_policy':'FIXED_REFERENCE_POPULATION' if panel=='reference' else 'ASSIGNED_COVER',
                'scope_status':scope,'K_active':len(groups),'active_services':list(groups),'sizes':{s:len(es) for s,es in groups.items()},
                'coverage':coverage,'reference_pair_universe_count':len(base)*(len(base)-1)//2 if panel=='reference' else None}
            packet['views'][vid]=view
            if value['value'] is not None:
                require(math.isfinite(value['value']),'NONFINITE_COVER_VALUE');low=-1 if family in ('SM','Omega') else 0;high=float('inf') if family=='IFN' else 1
                require(low-1e-12<=value['value']<=high+1e-12,'COVER_VALUE_OUTSIDE_RANGE',family)
            comparison=cover_comparability(packet['profile_sha256'],run['source_snapshot_id'],family,view,ev,labels,reference)
            row=dict(value,result_id=vid+'/'+family,run_id=run['run_id'],subject_id=run['subject_id'],method_id=run['method_id'],
                source_snapshot_id=run['source_snapshot_id'],candidate_id=candidate.candidate_id,representative=candidate.representative,
                family=family,component=None,metric_id=config['metrics'][family],profile_id=PROFILE,profile_version=config['profile_version'],
                view_id=vid,unit=view['unit'],scope_status=scope,main_table_eligible=candidate.representative and scope=='FULL' and value['value'] is not None,
                assignment_scope_status=assignment_scope,scoring_population_policy=view['scoring_population_policy'],
                display_eligible=value['value'] is not None,comparability_key=comparison,
                input_fingerprint=stable({'comparison':comparison,'binding':bound['input_fingerprint'],'memberships':{e:sorted(memberships[e]) for e in sorted(base)},'projection_issue':coverage.get('panel_issues',{}),'overlay':run.get('_identity_overlay_digest'),'implementation':packet['implementation']['source_fingerprint']}))
            produced.append(row)
        return produced
    try:
        for subject,project in projects.items():
            subject_runs=[r for r in runs if r['subject_id']==subject]
            if not subject_runs:continue
            print('Loading shared native-cover evidence: '+subject,flush=True)
            try:
                ev=load_cover_source(project,store)
                require(reference['all_ids'][subject]==ev['units']['TYPE'],'REFERENCE_SNAPSHOT_ID_SET_MISMATCH',subject)
                if ev.get('_source_bundle'):
                    raw=ev['_source_bundle'];entities={x['id']:x for x in raw['entities']};files={x['id']:x for x in raw['source_files']}
                    for ref in reference['source_rows']:
                        if ref['subject']!=subject:continue
                        src=files[entities[ref['canonical_entity_id']]['file_id']]
                        require(src['original_hash']==ref['source_sha256'] and src['path']==ref['source_path'],'REFERENCE_SOURCE_FILE_MISMATCH',ref['canonical_entity_id'])
            except InputError as exc:
                packet['projects'].append({'subject_id':subject,'source_snapshot_id':project['source_snapshot_id'],'summary':{'issue':exc.record()}})
                for failed_run in subject_runs:
                    packet['findings'].append(dict(exc.record(),run_id=failed_run['run_id'],scope='PROJECT_EVIDENCE'))
                    packet['runs'].append(dict(run_id=failed_run['run_id'],method_id=failed_run['method_id'],subject_id=subject,source_snapshot_id=project['source_snapshot_id'],processing_state='COMPLETED_WITH_INPUT_FINDING',candidate_count=None,result_count=0,issue=exc.record()))
                continue
            ref_records=[r for r in reference['records'] if r['subject']==subject];labels={r['canonical_entity_id']:tuple(r['reference_label']) for r in ref_records}
            packet['projects'].append(dict(subject_id=subject,source_snapshot_id=project['source_snapshot_id'],evidence=project['evidence'],summary=ev['summary'],operation_graph_scope=ev['operation_graph_scope']))
            for original_run in subject_runs:
                run=original_run
                summary={k:run.get(k) for k in ('run_id','method_id','subject_id','source_snapshot_id')}
                try:
                    run,overlay_records=apply_identity_overlay(original_run,project,request.get('identity_overlay'),store)
                    require(run.get('source_snapshot_id',project['source_snapshot_id'])==project['source_snapshot_id'],'RUN_SOURCE_SNAPSHOT_MISMATCH')
                    run['source_snapshot_id']=project['source_snapshot_id'];print('Evaluating native cover: '+run['run_id'],flush=True)
                    candidates=adapters.read(run,store);require(all(isinstance(c.candidate_id,str) and c.candidate_id for c in candidates) and len({c.candidate_id for c in candidates})==len(candidates),'DUPLICATE_OR_INVALID_CANDIDATE_ID')
                    summary={k:run.get(k) for k in ('run_id','method_id','subject_id','source_snapshot_id','runtime','condition','native_execution_identity','method_implementation','input_run_id','artifacts')}
                    summary.update(candidate_count=len(candidates),representative_ids=[c.candidate_id for c in candidates if c.representative],processing_state='COMPLETED',identity_overlay_records=overlay_records)
                    if run.get('_native_auxiliary'):summary['native_auxiliary']=run['_native_auxiliary']
                    if run.get('_auxiliary_findings'):
                        summary['auxiliary_findings']=run['_auxiliary_findings']
                        packet['findings'].extend(dict(x,run_id=run['run_id']) for x in run['_auxiliary_findings'])
                    if not candidates:raise InputError('NO_NATIVE_CANDIDATES',status='UNAVAILABLE')
                    if not summary['representative_ids']:
                        issue=InputError('TERMINAL_REPRESENTATIVE_NOT_ESTABLISHED',status='UNAVAILABLE').record()
                        summary['representative_issue']=issue['reason_code'];packet['findings'].append(dict(issue,run_id=run['run_id'],scope='NATIVE_SELECTION'))
                    for candidate in candidates:
                        requested=request.get('candidate_scope','representative')=='all-exported' or candidate.representative
                        cat={'run_id':run['run_id'],'candidate_id':candidate.candidate_id,'unit':candidate.unit,'role':candidate.role,'representative':candidate.representative,'metadata':candidate.metadata,
                            'scheduling_state':'REQUESTED' if requested else 'NOT_REQUESTED','native_membership_fingerprint':stable(candidate.memberships),
                            'native_membership_records':len(candidate.memberships),'native_active_services':sorted({s for _,s,_ in candidate.memberships if s is not None}),
                            'native_unassigned_records':sum(s is None for _,s,_ in candidate.memberships)}
                        packet['catalog'].append(cat)
                        if not requested:continue
                        try:
                            bound=mapping.bind(candidate,run,ev,store);types,operations,coverage=build_cover_views(candidate,bound,ev)
                            coverage.update(reference_n=len(labels),assigned_reference_entities=None if coverage.get('panel_issues',{}).get('type') else sum(bool(types[e]) for e in labels))
                            for panel,issue in coverage.get('panel_issues',{}).items():
                                packet['findings'].append(dict(issue,run_id=run['run_id'],candidate_id=candidate.candidate_id,scope=panel))
                            values=score_candidate(types,operations,coverage,ev,labels)
                            cat.update(coverage=coverage,native_descriptors=bound['native_descriptors'],known_omitted_ids=sorted(bound['known_omitted']),known_unassigned_ids=sorted(bound['unassigned']),
                                derivation=bound['derivation'],historical_hard_incompatibilities=[i for i in bound['issues'] if i['reason_code']=='OVERLAPPING_MEMBERSHIP'],binding_and_membership_fingerprint=bound['input_fingerprint'])
                            produced=emit(run,candidate,values,types,operations,coverage,labels,bound,ev)
                            if replay and run['run_id']==request.get('replay_run_id') and candidate.representative:
                                replay_record=replay_source(project,run,candidate,ev,bound,types,operations,labels,ref_records,produced,store)
                        except InputError as exc:
                            packet['findings'].append(dict(exc.record(),run_id=run['run_id'],candidate_id=candidate.candidate_id));cat['issue']=exc.record()
                            # Unknown identity remains a nonvalue on every dependent measurement.
                            types={e:set() for e in ev['units']['TYPE']};operations={e:set() for e in ev['operations']}
                            produced=emit(run,candidate,{f:nonvalue(exc.reason,exc.status,{'detail':exc.detail}) for f in config['metrics']},types,operations,{'binding_issue':exc.record()},labels,{'input_fingerprint':stable(exc.record())},ev)
                            for r in produced:r['scope_status']='UNKNOWN';packet['views'][r['view_id']]['scope_status']='UNKNOWN'
                        rows.extend(produced);cat.update(scheduling_state='COMPLETED',result_count=len(produced))
                except InputError as exc:
                    packet['findings'].append(dict(exc.record(),run_id=run['run_id'],scope='RUN_INPUT'))
                    summary.update(processing_state='COMPLETED_WITH_INPUT_FINDING',issue=exc.record())
                if any(f.get('run_id')==run['run_id'] for f in packet['findings']):
                    summary['processing_state']='COMPLETED_WITH_INPUT_FINDING'
                summary['result_count']=sum(r['run_id']==run['run_id'] for r in rows);packet['runs'].append(summary)
            del ev
        packet.update(processing_state='COMPLETED',result_count=len(rows),catalog_candidate_count=len(packet['catalog']),
            status_counts=dict(Counter(r['status'] for r in rows)),duration_seconds=time.perf_counter()-started,artifacts=list(store.observed.values()))
        if not rows and not packet['findings']:
            packet['findings'].append(InputError('NO_REQUESTED_RESULTS',status='UNAVAILABLE').record())
        packet['finding_counts']=dict(Counter(f['status'] for f in packet['findings']))
        packet['completion_status']='COMPLETED_WITH_FINDINGS' if packet['findings'] or any(r['value'] is None for r in rows) else 'COMPLETED_WITH_VALUES'
        packet['exit_code']=0 if rows and not packet['findings'] and all(r['value'] is not None for r in rows) else 3
        packet['report_generation_implementation']=implementation_identity(PROFILE)
        from .cover_reporting import write_cover_packet
        write_cover_packet(out,packet,rows)
        if replay_record:
            replay_path=Path(replay);replay_path.parent.mkdir(parents=True,exist_ok=True);write_json(replay_path,replay_record)
        print(f"Completed native-cover readback: {len(packet['runs'])} runs, {len(packet['catalog'])} candidates, {len(rows)} rows; {packet['status_counts']}",flush=True)
        return packet['exit_code']
    except BaseException as exc:
        packet.pop('exit_code', None)
        packet.update(processing_state='INTERRUPTED',failure_type=type(exc).__name__,failure_detail=str(exc),artifacts=list(store.observed.values()))
        write_json(out/'manifest.json',packet);raise
