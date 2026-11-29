"""Callable plurality, then score-independent call affinity, then native order."""
from collections import Counter,defaultdict
from math import fsum, log
from .contracts import require,stable
from .fractional_overlap import validate_graph

PROFILE='mono2micro_magnet_source_affinity_projection_v2'

def project(owners,native,graph,population,order,weight_mode='LOGPLUS1_CALLABLE_PAIR',reverse=False):
    require(set(owners)<=set(native),'MISSING_NATIVE_CALLABLE_VOTE')
    require(set(owners.values())==set(population),'FIXED_SOURCE_POPULATION_MISMATCH')
    validate_graph(graph,set(owners))
    require(weight_mode in ('LOGPLUS1_CALLABLE_PAIR','RAW_CALL_COUNT'),'INVALID_AFFINITY_WEIGHT')
    rank={s:i for i,s in enumerate(reversed(order) if reverse else order)}
    require(len(rank)==len(order) and set(native.values())<=set(rank),'INVALID_CANONICAL_SERVICE_ORDER')
    votes=defaultdict(Counter);terms=defaultdict(list)
    for o,owner in sorted(owners.items()):votes[owner][native[o]]+=1
    for a,b,n in sorted(graph['positive_pairs']):
        x,y=owners[a],owners[b]
        if x==y:continue
        w=1+log(n) if weight_mode=='LOGPLUS1_CALLABLE_PAIR' else n
        terms[x,native[b]].append(w);terms[y,native[a]].append(w)
    affinity={key:fsum(values) for key,values in terms.items()}
    result={};records=[];moved=0
    for owner in sorted(population):
        v=votes[owner];require(bool(v),'SOURCE_HAS_NO_NATIVE_VOTE')
        top=max(v.values());ties=sorted([s for s,n in v.items() if n==top],key=rank.__getitem__)
        scores={s:affinity.get((owner,s),0.) for s in ties};best=max(scores.values())
        remaining=sorted([s for s in ties if scores[s]==best],key=rank.__getitem__)
        chosen=remaining[0];result[owner]=chosen;delta=sum(v.values())-top;moved+=delta
        basis='PLURALITY' if len(ties)==1 else ('CALL_AFFINITY' if len(remaining)==1 else 'STABLE_NATIVE_SERVICE_ORDER')
        records.append(dict(source_id=owner,votes=dict(sorted(v.items())),plurality_ties=ties if len(ties)>1 else [],
            affinity=scores,affinity_ties=remaining if len(ties)>1 and len(remaining)>1 else [],selected_service=chosen,
            resolution=basis,callable_count=sum(v.values()),moved_callables=delta))
    support=dict(profile_id=PROFILE,weight_mode=weight_mode,canonical_service_order=list(reversed(order)) if reverse else order,
        split_source_count=sum(len(v)>1 for v in votes.values()),plurality_tie_count=sum(len(r['plurality_ties'])>1 for r in records),
        affinity_resolved_ties=sum(r['resolution']=='CALL_AFFINITY' for r in records),
        stable_order_resolved_ties=sum(r['resolution']=='STABLE_NATIVE_SERVICE_ORDER' for r in records),
        moved_callable_count=moved,total_callables=len(owners),moved_callable_fraction=moved/len(owners),
        native_K=len({native[o] for o in owners}),projected_K=len(set(result.values())),source_votes=records,
        projected_membership_fingerprint=stable(result),moved_count_is_plurality_minimum=True)
    return result,support
