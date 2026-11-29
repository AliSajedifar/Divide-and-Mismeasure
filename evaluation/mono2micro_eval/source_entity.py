"""Versioned source-entity hard partitions and native co-location covers."""
from collections import Counter, defaultdict
from fractions import Fraction
from math import fsum, log

from .contracts import require, stable, outcome
from .fractional_overlap import validate_graph
from .publication_metrics import publication_structural, chm_e, complete_signature
from .metrics.cohesion import cohesion
from .dual_views import relative_ned

POLICY='mono2micro_source_entity_dual_condition_v1'
COVER='mono2micro_native_source_colocation_cover_v1'
COLS=['SM','Static_ICP','IFN','NED_5_20','NED_R','CHD','CHM_E']
UNITS={'java':'CLASS_TYPE','js':'PHYSICAL_SOURCE','go':'FILE','python':'MODULE'}

def source_view(callable_view,full_sources,language):
    """Choose owners using evidence alone, before any candidate score exists."""
    owners=callable_view['owners'];population=set(owners.values());full=set(full_sources)
    require(population and population<=full,'INVALID_SOURCE_POPULATION')
    require(set(owners)==set(callable_view['population_ids']),'INCOMPLETE_CALLABLE_OWNERS')
    graph=callable_view['graph'];validate_graph(graph,set(owners))
    counts=Counter();excluded=Counter()
    for a,b,n in graph['positive_pairs']:
        u,v=owners[a],owners[b]
        if u==v:excluded['same_owner_pairs']+=1;excluded['same_owner_call_count']+=n
        else:counts[u,v]+=n
    output=dict(available=True,valid=True,complete=True,count_mode=graph['count_mode'],
        positive_pairs=[[a,b,n] for (a,b),n in sorted(counts.items())])
    result=dict(subject_id=callable_view['subject_id'],language=language,unit=UNITS[language],
        view_id='source_entity_full_v1' if population==full else 'source_entity_with_eligible_callable_v1',
        population_ids=sorted(population),complete_source_ids=sorted(full),owners=owners,
        excluded_no_callable_source_ids=sorted(full-population),source_count=len(population),complete_source_count=len(full),
        source_coverage=len(population)/len(full),graph=output,graph_fingerprint=stable(output),
        callable_graph_fingerprint=stable(graph),callable_evidence_view_fingerprint=callable_view['evidence_view_fingerprint'],
        population_selection='Exact source owners of frozen eligible callables; full inventory iff all sources own eligible callables; selected MAGNET vote completeness verified before scoring.',
        operation_scope='source_named_declared_v1',callable_scope=callable_view['scope_id'],
        excluded_graph_counts=dict(excluded),positive_source_pairs=len(counts),source_call_count=sum(counts.values()),
        raw_callable_audit=callable_view['audit'],limitations='Observed static calls only; completeness refers to the declared observed scope, not all runtime behavior.')
    result['view_fingerprint']=stable(result)
    return result

def size_metrics(sizes):
    require(sizes and all(type(n) is int and n>0 for n in sizes),'INVALID_POSITIVE_SERVICE_SIZES')
    total=sum(sizes);outside=sum(n for n in sizes if n<5 or n>20)
    return {'NED_5_20':outcome(value=outside/total,support=dict(sizes=sizes,total_mass=total,
        out_of_band_mass=outside,inclusive_lower=5,inclusive_upper=20)), 'NED_R':relative_ned(sizes)}

def hard_measure(operations,membership,graph,named_membership):
    validate_graph(graph,set(membership));active=sorted(set(membership.values()))
    structural=publication_structural(membership,graph,set(membership))
    providers={s:set() for s in active};blocks=Counter()
    for u,v,n in graph['positive_pairs']:
        if u==v:continue
        a,b=membership[u],membership[v];blocks[a,b]+=1
        if a!=b:providers[b].add(v)
    sizes=Counter(membership.values())
    structural['SM']['support'].update(blocks=[[a,b,n] for (a,b),n in sorted(blocks.items())],service_sizes=dict(sizes))
    structural['IFN']['support'].update(provider_ids={s:sorted(v) for s,v in providers.items()},
        provider_incidence_count=sum(len(v) for v in providers.values()))
    results={'SM':structural['SM'],'Static_ICP':structural['ICP'],'IFN':structural['IFN'],
        **size_metrics([sizes[s] for s in active]),'CHD':cohesion(operations,named_membership,active),
        'CHM_E':chm_e(operations,named_membership,active)}
    for r in results.values():r['support'].update(K=len(active),unit_population_count=len(membership),
        named_operation_bearing_K=len(set(named_membership.values())),active_service_policy='ALL_ACTIVE_DECLARED_UNIT_SERVICES')
    return results

def lift_named(operations,source_membership):
    return {o:source_membership[f['owner_id']] for o,f in sorted(operations.items()) if f['owner_id'] in source_membership}

def cover_structural(membership,graph,population):
    validate_graph(graph,set(population))
    require(set(membership)==set(population),'COVER_BASE_MISMATCH')
    cover={u:frozenset(v) for u,v in sorted(membership.items())}
    sizes=Counter(s for ss in cover.values() for s in ss);active=sorted(sizes);k=len(active)
    require(k>1,'SINGLE_SERVICE_BASELINE_UNDEFINED')
    blocks=defaultdict(Fraction);providers={s:set() for s in active};weights=[];boundary=[];excluded=Counter();included=0
    for u,v,n in sorted(graph['positive_pairs']):
        if u==v:excluded['self_pairs']+=1;continue
        a,b=cover[u],cover[v]
        if not a or not b:excluded['unassigned_endpoint_pairs']+=1;excluded['unassigned_endpoint_call_count']+=n;continue
        intersection=a&b;included+=1;weight=1+log(n);weights.append(weight)
        if intersection:
            for s in sorted(intersection):blocks[s,s]+=Fraction(1,len(intersection))
        else:
            for s in sorted(a):
                for t in sorted(b):blocks[s,t]+=Fraction(1,len(a)*len(b))
            boundary.append(weight)
            for s in sorted(b):providers[s].add(v)
    require(sum(blocks.values())==included,'COVER_EDGE_MASS_NOT_CONSERVED')
    intra=fsum(float(blocks[s,s])/sizes[s]**2 for s in active)/k
    inter=fsum(float(n)/(sizes[s]*sizes[t]) for (s,t),n in sorted(blocks.items()) if s!=t)/(k*(k-1))
    total=fsum(weights);cross=fsum(boundary)
    shared=dict(count_mode=graph['count_mode'],service_sizes=dict(sizes),K=k,included_pairs=included,
        exclusions=dict(excluded),graph_fingerprint=stable(graph))
    results={'SM':outcome(value=intra-inter,support=dict(shared,intra_mean=intra,ordered_inter_mean=inter,
        blocks=[[s,t,float(n)] for (s,t),n in sorted(blocks.items())],exact_blocks=[[s,t,n.numerator,n.denominator] for (s,t),n in sorted(blocks.items())],
        block_mass=float(sum(blocks.values())),edge_mass_conservation=True)),
        'Static_ICP':outcome(value=cross/total if total else 0.,support=dict(shared,total_weight=total,boundary_weight=cross,boundary_pairs=len(boundary))),
        'IFN':outcome(value=sum(map(len,providers.values()))/k,support=dict(shared,provider_ids={s:sorted(v) for s,v in providers.items()},
        provider_counts={s:len(v) for s,v in providers.items()},provider_incidence_count=sum(map(len,providers.values()))))}
    if not total:results['Static_ICP']['evidence_flags']=['ZERO_OBSERVED_CALL_WEIGHT_CONVENTION']
    return results,cover,sizes

def cover_measure(operations,membership,graph,population):
    results,cover,sizes=cover_structural(membership,graph,population)
    active=sorted(sizes);expanded={};named={};unique={}
    # A replica key only identifies the (operation, service) occurrence. The
    # original operation ID is preserved inside each record for unknown tokens.
    for oid,op in sorted(operations.items()):
        labels=cover.get(op['owner_id'],frozenset())
        if labels:unique[oid]=op
        for s in sorted(labels):
            key=stable([oid,s]);expanded[key]=op;named[key]=s
    results.update(size_metrics([sizes[s] for s in active]))
    results['CHD']=cohesion(expanded,named,active);results['CHM_E']=chm_e(expanded,named,active)
    totals=Counter();unknown=0
    for op in unique.values():
        counts=complete_signature(op)[2];totals.update(counts);unknown+=bool(counts['actual_unknown_operation_count'])
    results['CHM_E']['support'].update(totals)
    results['CHM_E']['support'].update(unknown_operation_count=unknown,signature_coverage_count=len(unique),named_population_count=len(operations))
    for name in ['CHD','CHM_E']:
        results[name]['support'].update(operation_membership_count=len(named),operation_count=len(unique),
            assigned_named_operation_count=len(unique),replicated_operation_policy='ONCE_PER_OPERATION_PER_NATIVE_SERVICE')
    for r in results.values():r['support'].update(K=len(active),unit_population_count=sum(bool(ss) for ss in cover.values()),
        source_membership_mass=sum(sizes.values()),named_operation_bearing_K=len(set(named.values())),active_service_policy='ALL_ACTIVE_SOURCE_COVER_SERVICES')
    support=dict(fixed_base_count=len(population),assigned_unique_count=sum(bool(ss) for ss in cover.values()),
        membership_mass=sum(sizes.values()),shared_source_count=sum(len(ss)>1 for ss in cover.values()),
        unassigned_count=sum(not ss for ss in cover.values()),unassigned_ids=sorted(u for u,ss in cover.items() if not ss),
        coverage=sum(bool(ss) for ss in cover.values())/len(population),service_sizes=dict(sizes),
        membership_fingerprint=stable({u:sorted(v) for u,v in cover.items()}))
    return results,support
