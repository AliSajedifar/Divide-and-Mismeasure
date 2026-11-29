"""Score-independent callable plurality projection of a fixed native parent."""
from collections import Counter, defaultdict

from .contracts import require, stable
from .fractional_overlap import validate_graph
from .publication_metrics import publication_structural, chm_e
from .metrics.cohesion import cohesion
from .dual_views import relative_ned

PROFILE='mono2micro_magnet_source_projection_v1'
CONDITION='magnet_source_plurality_projection'


def project(owners,native_membership,full_source_population,canonical_service_order):
    """Population is established solely by owners, before any metric is read."""
    population=set(owners.values());full=set(full_source_population)
    require(population<=full,'SOURCE_OWNER_OUTSIDE_INVENTORY')
    require(set(owners)<=set(native_membership),'UNASSIGNED_NATIVE_CALLABLE')
    require(len(canonical_service_order)==len(set(canonical_service_order)),'DUPLICATE_SERVICE_ORDER')
    rank={s:i for i,s in enumerate(canonical_service_order)}
    require(set(native_membership.values())<=set(rank),'SERVICE_NOT_IN_PARENT_ORDER')
    votes=defaultdict(Counter)
    for oid,owner in sorted(owners.items()):votes[owner][native_membership[oid]]+=1
    assigned={};records=[];moved=0
    for owner,v in sorted(votes.items()):
        top=max(v.values());ties=sorted([s for s,n in v.items() if n==top],key=rank.__getitem__)
        label=ties[0];assigned[owner]=label;delta=sum(v.values())-top;moved+=delta
        records.append(dict(source_id=owner,votes=dict(sorted(v.items(),key=lambda x:rank[x[0]])),
            tied_services=ties if len(ties)>1 else [],selected_service=label,callable_count=sum(v.values()),moved_callable_count=delta))
    require(len(assigned)==len(population),'INCOMPLETE_SOURCE_PROJECTION')
    support=dict(full_source_count=len(full),projected_source_count=len(population),source_coverage=len(population)/len(full),
        native_K=len(set(native_membership.values())),admitted_callable_native_K=len({native_membership[o] for o in owners}),
        projected_K=len(set(assigned.values())),split_source_count=sum(len(v)>1 for v in votes.values()),
        plurality_tie_count=sum(bool(r['tied_services']) for r in records),total_callables=len(owners),
        moved_callable_count=moved,moved_callable_fraction=moved/len(owners),source_votes=records,
        excluded_no_callable_source_ids=sorted(full-population),canonical_service_order=canonical_service_order,
        service_order_policy='RECORDED_NATIVE_INTEGER_SERVICE_INDICES_ASCENDING',
        projection_population_fingerprint=stable(sorted(population)),projected_membership_fingerprint=stable(assigned),
        native_callable_membership_fingerprint=stable({o:native_membership[o] for o in sorted(owners)}),
        moved_count_is_plurality_minimum=True)
    return assigned,support


def aggregate_source_graph(graph,owners):
    validate_graph(graph,set(owners));counts=Counter();internal_pairs=0;internal_count=0
    for a,b,n in sorted(graph['positive_pairs']):
        x,y=owners[a],owners[b]
        if x==y:internal_pairs+=1;internal_count+=n
        else:counts[x,y]+=n
    result=dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',
        positive_pairs=[[a,b,n] for (a,b),n in sorted(counts.items())])
    support=dict(positive_source_pairs=len(counts),same_source_operation_pairs_excluded=internal_pairs,
        same_source_call_count_excluded=internal_count,cross_source_call_count=sum(counts.values()),
        aggregation='Sum operation-pair counts by ordered exact owner pair before 1+ln(c)',graph_fingerprint=stable(result))
    return result,support


def measure(operations,source_membership,source_graph):
    active=set(source_membership.values())
    named={o:source_membership[f['owner_id']] for o,f in sorted(operations.items())}
    base=publication_structural(source_membership,source_graph,set(source_membership))
    results={'SM':base['SM'],'Static_ICP':base['ICP'],'IFN':base['IFN'],
        'NED_R':relative_ned(list(Counter(source_membership.values()).values())),
        'CHD':cohesion(operations,named,sorted(active)), 'CHM_E':chm_e(operations,named,active)}
    for r in results.values():r['support'].update(structural_K=len(active),lexical_macro_K=len(active),
        named_operation_bearing_K=len(set(named.values())),active_service_policy='FULL_PROJECTED_SOURCE_PARTITION_INCLUDING_KNOWN_ZERO_NAMED_OPERATION_SERVICES')
    return results,named
