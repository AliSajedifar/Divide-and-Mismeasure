"""Exact macro cohesion with multiplicity-preserving evidence grouping."""
from collections import Counter
from math import fsum
import re
from ..contracts import outcome, require

CAMEL = re.compile(r"((?<=[a-z])[A-Z]|(?<!\A)[A-Z](?=[a-z]))")

def tokens(name):
    require(isinstance(name, str) and bool(name.strip()), "UNKNOWN_SIMPLE_NAME")
    return frozenset(CAMEL.sub(r" \1", name).replace("_", " ").split())

def jaccard(a, b):
    union = a | b
    return len(a & b) / len(union) if union else 1.0

def choose(n): return n * (n - 1) // 2

def cohesion(operations, operation_membership, active, signature=False):
    if not active: return outcome("UNDEFINED", "NO_ACTIVE_SERVICES")
    groups = {s: Counter() for s in active}; empty = Counter(); counts = Counter()
    for oid, service in operation_membership.items():
        op = operations[oid]
        if op.get('inventory_error'):
            issue = op['inventory_error']
            return outcome(issue['status'], issue['reason_code'], support={'operation_id': oid})
        if op.get("inventory_known") is not True: return outcome("UNAVAILABLE", "OPERATION_INVENTORY_NOT_AVAILABLE")
        if signature:
            if op.get('signature_error'):
                issue = op['signature_error']
                return outcome(issue['status'], issue['reason_code'], support={'operation_id': oid})
            if op.get("signature_known") is not True: return outcome("UNAVAILABLE", "SIGNATURE_NOT_AVAILABLE", support={"operation_id": oid, "issue": op.get("signature_issue")})
            key = (frozenset(op["input_atoms"]), frozenset(op["output_atoms"]))
        else:
            if op.get('name_error'):
                issue = op['name_error']
                return outcome(issue['status'], issue['reason_code'], support={'operation_id': oid})
            if not isinstance(op.get("name"), str): return outcome("UNAVAILABLE", "SIMPLE_NAME_NOT_AVAILABLE")
            if not op['name'].strip(): return outcome('INVALID', 'BLANK_SOURCE_NAME')
            key = tokens(op["name"])
            if not key: empty[service] += 1
        require(service in groups, "OPERATION_SERVICE_NOT_ACTIVE")
        groups[service][key] += 1; counts[service] += 1
    contributions = {}; pair_count = 0; lexical_pairs = 0
    for service, group in groups.items():
        n = counts[service]; pairs = choose(n); pair_count += pairs
        lexical_pairs += pairs - choose(empty[service])
        if n < 2: contributions[service] = 1.0; continue
        # Each equal-evidence pair has similarity one. Counts retain every operation.
        items = list(group.items())
        def terms():
            for multiplicity in group.values(): yield choose(multiplicity)
            for i, (a, na) in enumerate(items):
                for j in range(i + 1, len(items)):
                    b, nb = items[j]
                    sim = (jaccard(a[0], b[0]) + jaccard(a[1], b[1])) / 2 if signature else jaccard(a, b)
                    yield na * nb * sim
        contributions[service] = fsum(terms()) / pairs
    raw = fsum(contributions.values()) / len(active)
    support = {"operation_count": sum(counts.values()), "operation_pair_count": pair_count,
               "services_with_zero_operations": sum(counts[s] == 0 for s in active), "services_with_one_operation": sum(counts[s] == 1 for s in active), "service_contributions": contributions}
    if not signature: support.update(empty_token_operation_count=sum(empty.values()), lexical_pair_count_with_nonempty_union=lexical_pairs)
    flags = []
    if support['services_with_zero_operations'] or support['services_with_one_operation']:
        flags.append('DEGENERATE_SERVICE_CONTRIBUTIONS')
    if not pair_count: flags.append('NO_COMPARABLE_OPERATION_PAIRS')
    if not signature and pair_count > lexical_pairs: flags.append('EMPTY_LEXICAL_PAIR_CONTRIBUTIONS')
    if not signature and pair_count and not lexical_pairs: flags.append('NO_LEXICAL_EVIDENCE')
    return dict(outcome(value=raw, support=support), evidence_flags=sorted(flags))
