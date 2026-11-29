"""Additive v2 operation and assigned-cover metrics; unchanged base kernels."""
from collections import Counter
from copy import deepcopy
from .contracts import outcome, stable
from .dual_views import relative_ned
from .metrics.cohesion import cohesion
from . import views

POLICY_V2 = 'mono2micro_dual_view_relative_size_v2'
FORMULAS = {
    'IFN_method':'IFN_operation_provider_v1',
    'NED-R_method':'NED_relative_operation_mass_eps0p5_v1',
    'CHD_method':'CHD_operation_partition_macro_v1',
    'CHM_method_full':'CHM_operation_partition_macro_v1',
    'CHM_method_fixed_typed':'CHM_operation_partition_fixed_typed_v1',
    'CHD_cover':'CHD_cover_service_macro_v1',
    'CHM_cover_full':'CHM_cover_service_macro_v1',
    'CHM_cover_fixed_typed':'CHM_cover_fixed_typed_macro_v1',
    'NED-R_cover':'NED_relative_membership_mass_eps0p5_v1',
}

def cached_cohesion(ev, membership, active, signature=False):
    key=(signature,stable(sorted(membership.items())),tuple(sorted(active)))
    cache=ev.setdefault('_cohesion_cache',{})
    if key not in cache: cache[key]=cohesion(ev['operations'],membership,active,signature)
    return deepcopy(cache[key])

def operation_extension(ev, view, blocked, graph):
    graph_error=blocked(view,True);error=blocked(view)
    yield view,'IFN_method',graph_error or graph['IFN'],'common_operation'
    size=error or relative_ned(list(view['sizes'].values()))
    size['support'].update(unique_assigned_count=len(view['membership']),mass_scope='NAMED_OPERATIONS')
    yield view,'NED-R_method',size,'common_operation'
    yield view,'CHD_method',error or cached_cohesion(ev,view['membership'],view['active']),'common_operation'
    yield view,'CHM_method_full',error or cached_cohesion(ev,view['membership'],view['active'],True),'common_operation'
    ids=set(ev['_typed']['included_ids']);member={o:s for o,s in view['membership'].items() if o in ids}
    tv=dict(view,policy='explicit_fixed_typed_v1',base=ids,membership=member,scored=set(member),
        typed_count=len(ids),named_count=len(ev['operations']))
    if ev['_typed']['invalid_operation_ids']: result=outcome('INVALID','CONTRADICTORY_TYPED_SCOPE_FACTS')
    elif error:result=error
    elif not ids:result=outcome('UNAVAILABLE','NO_ELIGIBLE_TYPED_OPERATIONS')
    elif set(member)!=ids:result=outcome('UNAVAILABLE','INCOMPLETE_FIXED_TYPED_ASSIGNMENT')
    else: result=cached_cohesion(ev,member,view['active'],True)
    result['support'].update(typed_count=len(ids),named_count=len(ev['operations']),active_group_scope='FULL_NAMED_OPERATION_PARTITION')
    yield tv,'CHM_method_fixed_typed',result,'operation_fixed_typed'

def cover_extension(ev,bound):
    pairs=set(tuple(x) for x in bound.get('native_descriptors',{}).get('canonical_membership_pairs',[]))
    active={s for _,s in pairs};union={e for e,_ in pairs};sizes=dict(Counter(s for _,s in pairs))
    issue=views.issue_for([x for x in bound['issues'] if x['reason_code']!='OVERLAPPING_MEMBERSHIP'])
    error=outcome(issue['status'],issue['reason_code']) if issue else None
    base=bound['base'];typed=set(ev['_typed']['included_ids']);source_services={}
    for e,s in pairs:source_services.setdefault(e,set()).add(s)
    opmap={};facts={};typedmap={}
    for oid,op in ev['operations'].items():
        for s in source_services.get(op['owner_id'],set()):
            key=(oid,s);facts[key]=op;opmap[key]=s
            if oid in typed:typedmap[key]=s
    view=dict(panel='cover',policy='assigned_cover_v1',unit=bound['unit'],base=base,scored=union,membership={},
        active=active,scope_status='ASSIGNED_COVER',sizes=sizes,hard_established=True,assigned_count=len(union),
        parent_coverage=dict(base_count=len(base),assigned_count=len(union),unassigned_count=len(bound['unassigned']),
            omitted_count=len(bound['known_omitted']),unaccounted_count=len(bound['unaccounted'])),
        membership_mass=len(pairs),cover_fingerprint=stable(sorted(pairs)),project_assignment_complete=union==base)
    support=dict(project_base_count=len(base),unique_assigned_count=len(union),membership_mass=len(pairs),
        assigned_named_operations=len({o for o,s in opmap}),operation_membership_mass=len(opmap),
        project_named_count=len(ev['operations']),project_typed_count=len(typed),
        assigned_typed_count=len({o for o,s in typedmap}),scope='ASSIGNED_NATIVE_COVER',sizes=sizes)
    size=error or relative_ned(list(sizes.values()));size['support'].update(support)
    yield view,'NED-R_cover',size,'native_cover'
    op_issue=ev.get('owner_issue') or ev.get('operation_issue')
    if not ev['inventory_complete']:op_issue=op_issue or dict(status='UNAVAILABLE',reason_code='OPERATION_INVENTORY_NOT_AVAILABLE')
    cohesion_error=error or (outcome(op_issue['status'],op_issue['reason_code']) if op_issue else None)
    for family,signature,member in [('CHD_cover',False,opmap),('CHM_cover_full',True,opmap),('CHM_cover_fixed_typed',True,typedmap)]:
        if cohesion_error: result=deepcopy(cohesion_error)
        elif family=='CHM_cover_fixed_typed' and ev['_typed']['invalid_operation_ids']:result=outcome('INVALID','CONTRADICTORY_TYPED_SCOPE_FACTS')
        elif family=='CHM_cover_fixed_typed' and not typed:result=outcome('UNAVAILABLE','NO_ELIGIBLE_TYPED_OPERATIONS')
        else:result=cohesion(facts,member,active,signature)
        result['support'].update(support)
        yield view,family,result,'native_cover'
