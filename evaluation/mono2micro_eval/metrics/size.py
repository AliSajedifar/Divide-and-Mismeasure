from collections import Counter
from ..contracts import outcome

def justified(policy):
    return isinstance(policy, dict) and bool(policy.get('policy_id')) and policy.get('semantics') in ('JAVA_CLASS', 'APPROVED_CLASS_EQUIVALENT')

def ned(membership, unit, unit_policy=None):
    if not justified(unit_policy): return outcome("NATIVE_ONLY", "UNJUSTIFIED_SIZE_BAND_UNIT")
    sizes = Counter(membership.values()); n = sum(sizes.values())
    mass = sum(x for x in sizes.values() if x < 5 or x > 20)
    support = {"entity_count": n, "out_of_band_entity_mass": mass}
    return outcome(value=mass / n, support=support) if n else outcome("UNDEFINED", "NO_ASSIGNED_ENTITIES", support=support)
