# Exact function extraction; see SOURCE_PROVENANCE.json.
from .contracts import outcome

def relative_ned(sizes):
    """Entity-mass complement with exact inclusive rational boundaries."""
    if not isinstance(sizes, (list, tuple)) or any(type(n) is not int or n <= 0 for n in sizes):
        return outcome('INVALID', 'INVALID_OCCUPIED_SERVICE_SIZES')
    n, k = sum(sizes), len(sizes)
    inside = sum(x for x in sizes if n <= 2 * k * x <= 3 * n)
    support = dict(N=n, K=k, sizes=list(sizes), epsilon=0.5,
                   in_band_mass=inside, out_of_band_mass=n-inside,
                   lower_bound=[n, 2*k], upper_bound=[3*n, 2*k],
                   largest_service_share=max(sizes)/n if n else None,
                   singleton_entities=sizes.count(1), singleton_services=sizes.count(1))
    flags = []
    if k == 1: flags.append('SINGLE_SERVICE_PARTITION')
    if n and all(x == 1 for x in sizes): flags.append('ALL_SINGLETON_PARTITION')
    return dict(outcome(value=(n-inside)/n, support=support) if n else
                outcome('UNDEFINED', 'NO_ASSIGNED_ENTITIES', support=support), evidence_flags=flags)
