"""The named dual-view campaign reuses profile 1.3 kernels and readers."""
from collections import Counter
from importlib.resources import files
import json

from .contracts import IDS, InputError, outcome, require, stable, digest
from .dual_views import POLICY, NED_R_ID, relative_ned, harden_mo2om, projected_source, typed_scope
from . import views
from .metrics.structural import structural
from .metrics.cohesion import cohesion
from .metrics.size import ned

SOURCE_METRICS = ['SM','ICP','IFN','NED-R','CHD','CHM']


def registration(policy=POLICY):
    raw = files('mono2micro_eval').joinpath('profiles/'+policy+'.json').read_bytes()
    return dict(json.loads(raw), sha256=digest(raw))


def initialize(packet, request, store):
    packet.update(study_policy=registration(request.get('study_policy_id',POLICY)), metric_request=SOURCE_METRICS,
        reference_request={'requested':False, 'reason':'CAMPAIGN_REFERENCE_PANEL_DISABLED'},
        native_candidate_catalog=request.get('native_candidate_catalog', []),
        slot_ledger=store.json(request['slot_ledger']) if request.get('slot_ledger') else [],
        campaign_id=request.get('campaign_id'), native_overlap={}, projections={}, typed_scopes={},
        derivation_request=request.get('derivation_manifest'), source_panel_metrics=SOURCE_METRICS,
        operation_panel_metrics=['SM_method','ICP_method'], optional_SLOC={'requested':False,'reason':'NO_VALIDATED_DISJOINT_SLOC_COUNTS'})
    if request.get('study_policy_id')=='mono2micro_dual_view_relative_size_v2':
        packet['operation_panel_metrics'] += ['IFN_method','NED-R_method','CHD_method','CHM_method_full']
        packet['cover_metrics']=['CHD_cover','CHM_cover_full','CHM_cover_fixed_typed','NED-R_cover']
        packet['overlap_structural_policy_requests']=[dict(slot_id=r['slot_id'],run_id=r['run_id'],family=f,status='POLICY_REQUIRED') for r in request['runs'] if r['method_id']=='mo2om' for f in ('SM','ICP','IFN')]


def prepare_project(project, ev, packet):
    scope = typed_scope(ev)
    packet['typed_scopes'][project['subject_id']] = scope
    ev['_typed'] = scope
    # Java retains the actual fine-grained call-site target evidence. No source
    # edges are expanded into operation pairs. Normalized routes supply OPERATION.
    if 'EXECUTABLE' in ev['graphs']:
        ev['graphs']['OPERATION'] = [(a,b,n) for a,b,n in ev['graphs']['EXECUTABLE'] if a in ev['operations'] and b in ev['operations']]
        ev['count_modes']['OPERATION'] = ev['count_modes']['EXECUTABLE']
    elif ev.get('graph_issues', {}).get('EXECUTABLE'):
        ev['graph_issues']['OPERATION'] = ev['graph_issues']['EXECUTABLE']
    ev['fingerprints']['graphs']['OPERATION'] = stable({'pairs':ev['graphs'].get('OPERATION'),
        'mode':ev['count_modes'].get('OPERATION'), 'issue':ev['graph_issues'].get('OPERATION')})
    ev['summary']['operation_graph'] = dict(available='OPERATION' in ev['graphs'],
        pairs=len(ev['graphs'].get('OPERATION', [])), count_mode=ev['count_modes'].get('OPERATION'),
        evidence_fingerprint=ev['fingerprints']['graphs']['OPERATION'])


def metric_rows(run, project, candidate, ev, bound, packet, store, diagnostics=True):
    from .engine import record_view
    from .completed_metrics import FORMULAS, POLICY_V2, cached_cohesion, operation_extension, cover_extension
    POLICY=packet['study_policy']['policy_id']
    v2=POLICY==POLICY_V2
    condition = 'native_hard'; source = bound; operation_bound = bound
    derivation = {'parent_run_id':run['run_id'], 'parent_candidate_id':candidate.candidate_id}
    if run['method_id'] == 'mo2om':
        condition = 'hard_argmax'
        try:
            source, desc = harden_mo2om(run, candidate, ev, store)
            operation_bound = source
            packet['native_overlap'][run['run_id']] = desc
            derivation.update(input_matrix_sha256=desc['input_matrix_sha256'], rule=desc['derivation_policy'])
        except InputError as exc:
            source = dict(bound, membership={}, assigned=set(), hard_established=False, issues=[exc.record()])
            operation_bound = source
            packet['native_overlap'][run['run_id']] = dict(derivation, issue=exc.record(), native_descriptors=bound.get('native_descriptors'))
            packet['findings'].append(dict(exc.record(),run_id=run['run_id'],condition=condition))
    elif run['method_id'] == 'magnet':
        condition = 'source_plurality_projection'
        unit = project.get('source_unit') or next(u for u in ('TYPE','FILE','MODULE','PHYSICAL_SOURCE') if u in ev['units'])
        try: source, desc = projected_source(bound, ev, unit)
        except InputError as exc:
            source = dict(bound, unit=unit, base=ev['units'][unit], membership={}, assigned=set(), hard_established=False, issues=[exc.record()])
            desc = {'issue':exc.record()}
        desc.update(derivation, requested_K=candidate.metadata.get('requested_k'))
        packet['projections'][run['run_id']] = desc
        derivation['rule'] = 'magnet_source_plurality_v1'
    produced = []
    def emit(view, family, result, panel, output_condition=condition):
        view = dict(view, panel=panel+('_cohesion' if view['unit']=='OPERATION' and panel=='source_entity' else ''),
                    policy=POLICY+'/'+output_condition+'/'+view['policy'])
        vid = record_view(packet, run, candidate, view)
        kernel_family = {'SM_method':'SM','ICP_method':'ICP','CHM_fixed_typed':'CHM','NED-classic':'NED',
            'IFN_method':'IFN','NED-R_method':'NED','CHD_method':'CHD','CHM_method_full':'CHM','CHM_method_fixed_typed':'CHM',
            'CHD_cover':'CHD','CHM_cover_full':'CHM','CHM_cover_fixed_typed':'CHM','NED-R_cover':'NED'}.get(family,family)
        metric_id = FORMULAS[family] if family in FORMULAS else (NED_R_ID if family=='NED-R' else IDS[kernel_family])
        scope = 'explicit_fixed_typed_v1' if 'fixed_typed' in family else view['policy'].rsplit('/',1)[-1]
        comparison = stable({'base':views.comparability(project,ev,view,kernel_family), 'policy':packet['study_policy']['sha256'],
                             'panel':panel, 'metric_id':metric_id, 'scope':scope})
        fp = stable({'comparison':comparison,'condition':output_condition, 'parent':derivation,
            'source_membership':source['input_fingerprint'], 'view_membership':sorted(view['membership'].items()),
            'implementation':packet['implementation']['source_fingerprint'], 'cover':view.get('cover_fingerprint')})
        eligible = result['status']=='VALUE' and view['scope_status']=='FULL' and candidate.representative
        exclusions = [] if eligible else ['NOT_COMPARABLE_FULL_REPRESENTATIVE_VALUE']
        if kernel_family in ('CHD','CHM') and not result['support'].get('operation_pair_count',0): exclusions.append('NO_COMPARABLE_OPERATION_PAIRS')
        if kernel_family=='CHD' and result['support'].get('operation_pair_count',0) and not result['support'].get('lexical_pair_count_with_nonempty_union',0): exclusions.append('NO_LEXICAL_EVIDENCE')
        produced.append(dict(result, result_id=f'{vid}/{family}', view_id=vid, run_id=run['run_id'],
            method_id=run['method_id'],subject_id=run['subject_id'], source_snapshot_id=run['source_snapshot_id'],
            candidate_id=candidate.candidate_id, parent_candidate_id=candidate.candidate_id, parent_run_id=run['run_id'],
            condition=output_condition, native_condition=run.get('condition'), panel=panel, family=family,
            metric_id=metric_id, profile_id=packet['profile_id'], study_policy_id=POLICY, policy_sha256=packet['study_policy']['sha256'],
            scope_status=view['scope_status'], scope_policy=scope, count_mode=ev['count_modes'].get(view['unit']) if kernel_family in ('SM','ICP','IFN') else None,
            input_fingerprint=fp, comparability_key=comparison, derivation=derivation,
            main_table_eligible=eligible, summary_eligible=not exclusions, summary_exclusion_reasons=exclusions,
            evidence_flags=result.get('evidence_flags',[])))
        produced[-1].update(language=project.get('language'),entity_unit=view['unit'],selected_attempt_id=run.get('selected_attempt_id',run.get('input_run_id')),
            selector_condition=run.get('selector_condition'),derivation_policy=derivation.get('rule','NATIVE_SAVED_MEMBERSHIP'),
            operation_scope='source_named_declared_v1',evidence_fingerprint=stable(ev['fingerprints']),formula_id=metric_id,
            base_profile_id=packet['profile_id'],scope=scope,reason=result.get('reason_code'),
            primary_vs_alternative_vs_diagnostic='diagnostic' if scope=='assigned_only_v1' else run.get('primary_vs_alternative_vs_diagnostic','primary'),comparison_group=comparison)
    def blocked(view, graph=False):
        issues = [view.get('blocked')]
        if graph:
            issues.append(ev['graph_issues'].get(view['unit']))
            if view['unit'] not in ev['graphs']: issues.append(dict(status='UNAVAILABLE',reason_code='OPERATION_CALL_EVIDENCE_NOT_AVAILABLE' if view['unit']=='OPERATION' else 'CALL_GRAPH_NOT_AVAILABLE'))
        selected = views.issue_for([x for x in issues if x])
        return outcome(selected['status'], selected['reason_code']) if selected else None
    source_views = views.build(source, ev, diagnostics)
    if source.get('hard_established') and source['membership'] and set(source['membership']) != source['base']:
        operation_full = next(v for v in source_views if v['panel']=='operation' and v['policy']=='full')
        if not operation_full['blocked']:
            operation_full.update(scope_status='PARTIAL', scored=set(),
                blocked={'status':'UNAVAILABLE','reason_code':'INCOMPLETE_SOURCE_PARTITION'})
            if diagnostics:
                source_views.append(dict(operation_full,policy='assigned_only_v1',blocked=None,
                    scored=set(operation_full['membership'])))
    for view in source_views:
        if view['panel']=='entity':
            error = blocked(view, True)
            graph = None if error else structural(view['membership'], [(a,b,n) for a,b,n in ev['graphs'][view['unit']] if a in view['scored'] and b in view['scored']], ev['count_modes'][view['unit']])
            for f in ('SM','ICP','IFN'): emit(view,f,error or graph[f],'source_entity')
            emit(view,'NED-R',blocked(view) or relative_ned(list(view['sizes'].values()) if view['sizes'] is not None else []),'source_entity')
            if project.get('language')=='java' or view['unit']=='TYPE':
                emit(view,'NED-classic',blocked(view) or ned(view['membership'],view['unit'],ev['unit_policies'].get(view['unit'])),'java_classic_size')
        else:
            for f in ('CHD','CHM'):
                emit(view,f,blocked(view) or cached_cohesion(ev,view['membership'],view['active'],f=='CHM'),'source_entity')
    # Fixed-typed scope is built once per project, before candidate memberships.
    typed = ev['_typed']; ids = set(typed['included_ids'])
    full_op = next(v for v in source_views if v['panel']=='operation' and v['policy']=='full')
    member = {o:s for o,s in full_op['membership'].items() if o in ids}
    typed_view = dict(full_op, policy='explicit_fixed_typed_v1', base=ids, membership=member,
        scored=set(member), scope_status='FULL' if set(member)==ids and source.get('hard_established') and ev['inventory_complete'] else 'PARTIAL',
        typed_count=len(ids), named_count=len(ev['operations']), relation_to_named=typed['relation_to_named'])
    error = full_op.get('blocked')
    # Only coverage may be relaxed to the explicitly declared fixed typed scope;
    # contradictory evidence and incomplete parent source assignments stay blocked.
    if error and error['reason_code']=='INCOMPLETE_HARD_ASSIGNMENT' and set(member)==ids and set(source['membership'])==source['base']: error=None
    if typed['invalid_operation_ids']: result=outcome('INVALID','CONTRADICTORY_TYPED_SCOPE_FACTS')
    elif error: result=outcome(error['status'],error['reason_code'])
    elif not ids: result=outcome('UNAVAILABLE','NO_ELIGIBLE_TYPED_OPERATIONS')
    elif set(member)!=ids: result=outcome('UNAVAILABLE','INCOMPLETE_FIXED_TYPED_ASSIGNMENT')
    else: result=cached_cohesion(ev,member,full_op['active'],True)
    result['support'].update(typed_count=len(ids),named_count=len(ev['operations']),typed_scope_ref=run['subject_id'])
    emit(typed_view,'CHM_fixed_typed',result,'fixed_typed_cohesion')
    # The operation graph has only operation-bearing services. Source cohesion
    # above deliberately retains all source-active services, including zero-op.
    op_view = next(v for v in views.build(operation_bound,ev,False) if v['panel']=='operation')
    parent_active = op_view['active']; active = set(op_view['membership'].values())
    op_view = dict(op_view, active=active, policy='source_named_declared_v1', sizes=dict(Counter(op_view['membership'].values())),
                  K_parent=len(parent_active), zero_operation_parent_services=sorted(parent_active-active))
    error = blocked(op_view,True)
    graph = None if error else structural(op_view['membership'],[(a,b,n) for a,b,n in ev['graphs']['OPERATION'] if a in op_view['scored'] and b in op_view['scored']],ev['count_modes']['OPERATION'])
    op_condition = 'native_direct_operations' if run['method_id']=='magnet' else condition
    for f in ('SM','ICP'): emit(op_view,f+'_method',error or graph[f],'common_operation',op_condition)
    if v2:
        for view,family,result,panel in operation_extension(ev,op_view,blocked,graph):emit(view,family,result,panel,op_condition)
        if run['method_id']=='mo2om':
            for view,family,result,panel in cover_extension(ev,bound):emit(view,family,result,panel,'native_overlap')
    return produced
