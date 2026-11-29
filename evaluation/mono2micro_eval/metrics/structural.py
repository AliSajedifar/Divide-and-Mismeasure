from collections import Counter, defaultdict
from math import fsum, log
from ..contracts import outcome, require, COUNT_MODES

def structural(membership, edges, count_mode="CALLSITE_TARGET_ENTITY"):
    require(count_mode in COUNT_MODES, "UNSUPPORTED_COUNT_MODE")
    sizes = Counter(membership.values()); k = len(sizes)
    if not membership:
        return {m: outcome("UNDEFINED", "NO_ASSIGNED_ENTITIES", support={'count_mode': count_mode}) for m in ("SM", "ICP", "IFN")}
    blocks = Counter(); providers = defaultdict(set); weights = []; boundary = []
    seen = set()
    for u, v, count in edges:
        require(u in membership and v in membership, "EDGE_OUTSIDE_SCORED_POPULATION")
        require(type(count) is int and count > 0, "INVALID_CALL_COUNT")
        require((u, v) not in seen, "DUPLICATE_AGGREGATE_PAIR"); seen.add((u, v))
        if u == v: continue
        a, b = membership[u], membership[v]; blocks[a, b] += 1
        weight = 1.0 + log(1 if count_mode == "BINARY_ENTITY_PAIR" else count); weights.append(weight)
        if a != b: boundary.append(weight); providers[b].add(v)
    intra = fsum(blocks[i, i] / n ** 2 for i, n in sizes.items()) / k
    inter = fsum(n / (sizes[a] * sizes[b]) for (a, b), n in blocks.items() if a != b) / (k * (k - 1)) if k > 1 else None
    sm = outcome(value=intra-inter, support={"intra_mean": intra, "ordered_inter_mean": inter}) if k > 1 else outcome("UNDEFINED", "SINGLE_SERVICE_BASELINE_UNDEFINED", support={"intra_mean": intra, "ordered_inter_mean": None})
    total = fsum(weights); cross = fsum(boundary)
    support = {"boundary_weight": cross, "total_weight": total, "positive_distinct_pair_count": len(weights), "boundary_pair_count": len(boundary), "count_mode": count_mode}
    icp = outcome(value=cross / total, support=support) if total else outcome("UNDEFINED", "ZERO_INCLUDED_WEIGHT", support=support)
    counts = {i: len(providers[i]) for i in sizes}
    sm['support']['count_mode'] = count_mode
    return {"SM": sm, "ICP": icp, "IFN": outcome(value=sum(counts.values()) / k, support={"provider_counts": counts, "count_mode": count_mode})}
