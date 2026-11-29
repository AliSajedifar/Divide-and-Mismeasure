"""Measure an explicitly supplied normalized source, callable or overlap view."""
from collections import Counter

from .contracts import outcome, require
from .metrics.cohesion import cohesion
from .publication_metrics import chm_e, publication_structural
from .source_entity import COLS, cover_measure, hard_measure, lift_named, size_metrics


def measure(evidence, view):
    """Apply the seven configured metrics to the supplied inventory and memberships."""
    e = evidence
    v = view
    membership, cover, method = v['membership'], v['cover'], v['method']
    base=e['callable_ids'] if method else e['source_ids'];base=v.get('fixed_mask',base)
    graph=e['callable_graph'] if method else e['source_graph']
    base_set=set(base)
    if 'fixed_mask' in v:graph={**graph,'positive_pairs':[p for p in graph['positive_pairs'] if p[0] in base_set and p[1] in base_set]}
    assigned={u for u,s in membership.items() if s} if cover else set(membership)
    require(assigned<=set(base),'SCORE_MEMBERSHIP_OUTSIDE_BASE')
    sg={**graph,'positive_pairs':[p for p in graph['positive_pairs'] if p[0] in assigned and p[1] in assigned]}
    ops={u:o for u,o in e['operations'].items() if u in membership} if method else e['operations']
    named={u:membership[u] for u in ops} if method else lift_named(ops,membership) if not cover else None
    active=sorted({s for ss in membership.values() for s in ss}) if cover else sorted(set(membership.values()))
    if not active:measured={m:outcome('UNDEFINED','NO_ASSIGNED_ENTITIES',support=dict(K=0)) for m in COLS}
    elif cover and len(active)>1:measured,_=cover_measure(ops,membership,graph,set(base))
    elif cover:
        hm={u:ss[0] for u,ss in membership.items() if ss};measured=hard_measure(ops,hm,sg,lift_named(ops,hm))
        for r in measured.values():r['support']['cover_K1_reduction']=True
    elif graph.get('available') and graph.get('valid') and graph.get('complete'):
        measured=hard_measure(ops,membership,sg,named)
    else:
        # Dependency-local fallback: use the same maintained size and
        # cohesion kernels when external calls are unavailable.
        structural=publication_structural(membership,sg,set(membership))
        measured=dict(SM=structural['SM'],Static_ICP=structural['ICP'],IFN=structural['IFN'],**size_metrics(list(Counter(membership.values()).values())),CHD=cohesion(ops,named,active),CHM_E=chm_e(ops,named,active))
        for r in measured.values():r.setdefault('support',{}).update(K=len(active))
    return measured
