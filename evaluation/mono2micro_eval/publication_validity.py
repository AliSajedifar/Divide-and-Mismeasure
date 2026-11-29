"""Additive publication policy and prespecified saved-evidence sensitivities.

This module does not edit v23 records or modify any arithmetic kernel.
"""
from collections import Counter, defaultdict
from fractions import Fraction
from math import fsum, log

POLICY = 'mono2micro_v23_publication_validity_closure_v1'
COMMON = 'COMMON_HARD_SOURCE_DESCRIPTIVE'
NATIVE = 'NATIVE_METHOD_PANEL'
OVERLAP = 'OVERLAP_ADAPTED_SENSITIVITY'
PROJECTED = 'SOURCE_PROJECTION_ADAPTED_SENSITIVITY'
ROLES = {'MAGNET-Method': NATIVE, 'Mo2oM-Overlap': OVERLAP, 'MAGNET-Source': PROJECTED}
CONVENTIONS = {
    'colocation_v23': 'A,B are caller/callee service sets. Shared: unit mass divided across shared diagonal blocks, all weight local. Disjoint: unit mass divided across A x B, all weight boundary.',
    'caller_replica': 'Each caller replica a carries 1/|A|: diagonal if a in B; otherwise split across B. ICP numerator w*|A-B|/|A|, denominator w.',
    'replication_eval': 'Each shared diagonal receives 1; each a in A-B sends 1/|B| to every b in B. ICP numerator w*|A-B|*|B-A|, denominator w*|A|*|B|. Deterministic expected destination, ordered SM normalization; not a native evaluator rerun.'
}

def cohesion_eligibility(metric, support, comparable=True, unknown_count=0):
    """Profile 1.3 section 8.2 gates, plus the named CHM-E publication role."""
    assert metric in ('CHD', 'CHM_E')
    main = comparable and not (metric == 'CHM_E' and unknown_count)
    reasons = []
    if not comparable:
        reasons.append('SEPARATE_OR_SENSITIVITY_PANEL')
    if metric == 'CHM_E' and unknown_count:
        reasons.append('CONDITIONAL_UNKNOWN_SIGNATURE_EVIDENCE')
    if support['operation_pair_count'] == 0:
        reasons.append('NO_COMPARABLE_OPERATION_PAIRS')
    if metric == 'CHD' and support.get('lexical_pair_count_with_nonempty_union', 0) == 0:
        reasons.append('NO_LEXICAL_EVIDENCE')
    return dict(main_table_eligible=bool(main), summary_eligible=bool(main and not reasons), exclusion_reasons=reasons)

def matched_cover_inputs(hard, cover, graph, operations):
    """Exactly the cover-assigned source IDs and induced evidence, no new labels."""
    ids = {u for u, labels in cover.items() if labels}
    assert ids <= set(hard)
    membership = {u: hard[u] for u in sorted(ids)}
    induced = dict(graph, positive_pairs=[e for e in graph['positive_pairs'] if e[0] in ids and e[1] in ids])
    named = {o: p for o, p in operations.items() if p['owner_id'] in ids}
    assert set(membership) == {u for u, labels in cover.items() if labels}
    return membership, induced, named

def overlap_conventions(cover, graph):
    """Exact rational block accumulation for the three supplied definitions."""
    cover = {u: frozenset(labels) for u, labels in cover.items()}
    sizes = Counter(s for labels in cover.values() for s in labels)
    active = sorted(sizes)
    k = len(active)
    assert k > 1
    results = {}
    for convention in CONVENTIONS:
        blocks = defaultdict(Fraction)
        numerator, denominator = [], []
        for u, v, count in sorted(graph['positive_pairs']):
            if u == v:
                continue
            a, b = cover.get(u, frozenset()), cover.get(v, frozenset())
            if not a or not b:
                continue
            assert count > 0
            w = 1 + log(count)
            common = a & b
            if convention == 'colocation_v23':
                denominator.append(w)
                if common:
                    for s in sorted(common):
                        blocks[s, s] += Fraction(1, len(common))
                else:
                    for s in sorted(a):
                        for t in sorted(b):
                            blocks[s, t] += Fraction(1, len(a) * len(b))
                    numerator.append(w)
            elif convention == 'caller_replica':
                denominator.append(w)
                numerator.append(w * len(a - b) / len(a))
                for s in sorted(a):
                    if s in b:
                        blocks[s, s] += Fraction(1, len(a))
                    else:
                        for t in sorted(b):
                            blocks[s, t] += Fraction(1, len(a) * len(b))
            else:
                for s in sorted(common):
                    blocks[s, s] += 1
                for s in sorted(a - b):
                    for t in sorted(b):
                        blocks[s, t] += Fraction(1, len(b))
                numerator.append(w * len(a - b) * len(b - a))
                denominator.append(w * len(a) * len(b))
        inside = fsum(float(blocks[s, s]) / sizes[s] ** 2 for s in active) / k
        outside = fsum(float(n) / (sizes[s] * sizes[t]) for (s, t), n in sorted(blocks.items()) if s != t) / (k * (k - 1))
        total = fsum(denominator)
        results[convention] = dict(SM=inside - outside, Static_ICP=fsum(numerator) / total if total else 0.)
    return results

def plurality_order(owners, native, order, reverse=False):
    """Affinity-free plurality; recorded service order resolves every vote tie."""
    assert set(owners) <= set(native) and len(order) == len(set(order))
    rank = {s: i for i, s in enumerate(reversed(order) if reverse else order)}
    votes = defaultdict(Counter)
    for o, source in sorted(owners.items()):
        assert native[o] in rank
        votes[source][native[o]] += 1
    membership = {}
    ties = 0
    for source, counts in sorted(votes.items()):
        maximum = max(counts.values())
        candidates = [s for s, count in counts.items() if count == maximum]
        ties += len(candidates) > 1
        membership[source] = min(candidates, key=rank.__getitem__)
    moved = sum(membership[source] != native[o] for o, source in owners.items())
    return membership, dict(split_source_count=sum(len(v) > 1 for v in votes.values()),
        plurality_tie_count=ties, affinity_resolved_ties=0, order_resolved_ties=ties,
        moved_callable_count=moved, total_callables=len(owners), moved_callable_fraction=moved / len(owners),
        projected_K=len(set(membership.values())), policy='plurality_order_last' if reverse else 'plurality_order_first')
