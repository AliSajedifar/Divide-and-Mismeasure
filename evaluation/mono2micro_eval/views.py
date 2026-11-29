"""Metric-family populations are established before completeness gates."""
from collections import Counter, defaultdict
from .contracts import stable, PROFILE

def class_bound(bound, evidence):
    """Admit a lossless owner lift only with complete native executable evidence.

    Owner presences are descriptors, never an exclusive assignment for a split
    class. No service is selected and no native membership is moved here.
    """
    if bound['unit'] == 'TYPE': return bound
    if bound['unit'] != 'EXECUTABLE' or 'TYPE' not in evidence['units']: return bound
    base = evidence['units']['TYPE']
    owners = {} if evidence.get('owner_issue') else evidence.get('executable_owners', {})
    exids = evidence['units'].get('EXECUTABLE', set())
    by_owner = defaultdict(list); presences = defaultdict(set)
    for eid, owner in owners.items(): by_owner[owner].append(eid)
    for eid, service in bound.get('native_descriptors', {}).get('canonical_membership_pairs', []):
        if eid in owners: presences[owners[eid]].add(service)
    split = sorted(t for t, ss in presences.items() if len(ss) > 1)
    incomplete = sorted(t for t in base if not by_owner[t] or any(e not in bound['membership'] for e in by_owner[t]))
    example = None
    if split:
        t = split[0]
        example = {'class_id': t, 'executable_memberships': [[e, bound['membership'].get(e)] for e in sorted(by_owner[t])]}
    support = {'policy_id': 'lossless_complete_executable_owner_lift_v1',
               'split_class_count': len(split), 'split_class_example': example,
               'classes_without_complete_assignment_evidence': len(incomplete),
               'class_presence_count': len(presences), 'native_unit': bound['unit']}
    issue = issue_for(bound['issues']) or evidence.get('owner_issue')
    if not issue and (set(owners) != exids or not evidence['inventory_complete']):
        issue = {'status': 'UNAVAILABLE', 'reason_code': 'COMPLETE_EXECUTABLE_OWNER_EVIDENCE_NOT_AVAILABLE'}
    if not issue and (split or incomplete):
        issue = {'status': 'NATIVE_ONLY', 'reason_code': 'NO_COMPATIBLE_HARD_CLASS_VIEW',
                 'detail': 'Split classes or classes without complete native assignment evidence require an existing admissible class assignment.'}
    hard = issue is None
    membership = {t: next(iter(ss)) for t, ss in presences.items()} if hard else {}
    return dict(bound, unit='TYPE', base=base, membership=membership,
                assigned=set(presences), hard_established=hard,
                known_omitted=set(), unassigned=set(), unaccounted=set(),
                issues=[issue] if issue else [], class_admission=support,
                input_fingerprint=stable({'native': bound['input_fingerprint'], 'owners': sorted(owners.items()), 'admission': support}))

def issue_for(issues):
    for status in ("INVALID", "UNAVAILABLE", "NATIVE_ONLY"):
        found = next((x for x in issues if x["status"] == status), None)
        if found: return found
    return None

def build(bound, evidence, diagnostics=True):
    memberships = bound["membership"]; active = set(memberships.values())
    issue = issue_for(bound["issues"])
    resolved_assigned = bound.get('assigned', set(memberships))
    hard = bound.get('hard_established', True)
    parent = {"base_count": len(bound["base"]), "assigned_count": len(resolved_assigned), "omitted_count": len(bound["known_omitted"]), "unassigned_count": len(bound["unassigned"]), "unaccounted_count": len(bound["unaccounted"])}
    ops = evidence["operations"]
    op_memberships = {}
    for oid, op in ops.items():
        key = oid if bound["unit"] == "EXECUTABLE" else op.get("owner_id")
        if key in memberships: op_memberships[oid] = memberships[key]
    definitions = []
    for panel, unit, base, assigned in (("entity", bound["unit"], bound["base"], memberships), ("operation", "OPERATION", set(ops), op_memberships)):
        partial = set(assigned) != base
        blocked = issue
        if blocked and blocked['reason_code'] == 'OVERLAPPING_MEMBERSHIP':
            blocked = dict(blocked, reason_code='NO_COMPATIBLE_HARD_VIEW')
        if not blocked and panel == 'operation': blocked = evidence.get('owner_issue') if bound['unit'] != 'EXECUTABLE' else None
        if not blocked and panel == 'operation': blocked = evidence.get('operation_issue')
        if not blocked and panel == "operation" and not evidence["inventory_complete"]:
            blocked = {"status": "UNAVAILABLE", "reason_code": "OPERATION_INVENTORY_NOT_AVAILABLE"}
        if not blocked and partial and assigned:
            blocked = {"status": "UNAVAILABLE", "reason_code": "INCOMPLETE_HARD_ASSIGNMENT"}
        # A real all-unassigned candidate remains an undefined outcome after gates.
        entry = {"panel": panel, "policy": "full", "unit": unit, "base": base, "scored": set() if blocked else set(assigned), "membership": assigned,
                 "active": active, "scope_status": "PARTIAL" if partial and hard else ('FULL' if evidence['inventory_complete'] and hard else 'UNKNOWN'), "blocked": blocked, "parent_coverage": parent,
                 'hard_established': hard, 'entity_size_unit': bound['unit'], 'assigned_count': len(resolved_assigned) if panel == 'entity' else sum((oid if bound['unit'] == 'EXECUTABLE' else op.get('owner_id')) in resolved_assigned for oid, op in ops.items()),
                 "sizes": dict(Counter(memberships.values())) if hard else None, "operation_sizes": {s: sum(v == s for v in op_memberships.values()) for s in active} if hard else None}
        if 'class_admission' in bound: entry['class_admission'] = bound['class_admission']
        if panel == 'operation':
            entry['adaptation'] = 'NATIVE_OPERATION_VIEW' if bound['unit'] == 'EXECUTABLE' else 'ADAPTED_OPERATION_VIEW'
            entry['membership_policy'] = 'DIRECT_EXECUTABLE' if bound['unit'] == 'EXECUTABLE' else 'EXACT_SOURCE_OWNER_SERVICE_LIFT'
        definitions.append(entry)
        # An assigned-only view may relax completeness, never another blocker.
        if partial and assigned and diagnostics and not issue and blocked and blocked['reason_code'] == 'INCOMPLETE_HARD_ASSIGNMENT':
            definitions.append(dict(entry, policy="assigned_only_v1", blocked=None, scored=set(assigned)))
    return definitions

def comparability(project, evidence, view, family):
    # Neither boundary labels, K nor service sizes enter this key.
    relevant = {"snapshot": project["source_snapshot_id"], "unit": view["unit"], "base": stable(sorted(view["base"])),
                "scored": stable(sorted(view["scored"])), "scope": view["scope_status"], "family": family, "profile": PROFILE}
    if view['policy'] == 'full' and view['scope_status'] == 'FULL': relevant.pop('scored')
    if family in ("SM", "ICP", "IFN"):
        relevant.update(count_mode=evidence.get('count_modes', {}).get(view['unit']), graph_policy="DECLARED_STATIC_CALLS", evidence=evidence.get('fingerprints', {}).get('graphs', {}).get(view['unit']))
    if family in ("CHD", "CHM"):
        relevant.update(operation_scope="source_named_declared_v1", active_service_policy="INCLUDED_ENTITY_SUPPORTED", evidence=evidence.get('fingerprints', {}).get(family))
        if family == "CHD": relevant["tokenizer"] = "monoembed_simple_name_case_preserving_v1"
    if family in ('ARI', 'PairPRF'):
        relevant.update(reference_policy=view.get('reference_policy'),reference_digest=view.get('reference_digest'))
    if family == 'NED': relevant['unit_policy'] = evidence.get('unit_policies', {}).get(view['unit'])
    return stable(relevant)
