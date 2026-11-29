"""Exact and preserved bindings; historical membership invariance is explicit."""
from collections import Counter, defaultdict
from .contracts import require, InputError, digest, fields, stable
from .artifacts import artifact_ref

def binding_rows(run, store):
    binding = run.get("binding", {"kind": "direct_ids"})
    kind = binding["kind"]
    if kind == "direct_ids": return None, set()
    if kind == "preserved-axis-v1":
        require(binding.get('artifact') is not None, 'BINDING_ARTIFACT_NOT_AVAILABLE', status='UNAVAILABLE')
        data = store.json(binding["artifact"])
        fields(data, {'source_snapshot_id': str, 'rows': list}, 'INVALID_BINDING_DATA')
        require(data.get("schema_version") == "mono2micro_native_axis_v1", "UNSUPPORTED_BINDING_SCHEMA")
        require(data["source_snapshot_id"] == run["source_snapshot_id"], "BINDING_SNAPSHOT_MISMATCH")
        for r in data['rows']:
            fields(r, {'native_key': str, 'ordinal': int, 'canonical_id': str}, 'INVALID_AXIS_ROW')
            require(type(r['ordinal']) is int and r['ordinal'] >= 0, 'INVALID_AXIS_ORDINAL')
        require(len({r['canonical_id'] for r in data['rows']}) == len(data['rows']), 'DUPLICATE_CANONICAL_AXIS_ID')
        rows = [{"native_key": r["native_key"], "native_ordinal": r["ordinal"], "canonical_entity_id": r["canonical_id"], "mapping_status": "EXACT"} for r in data["rows"]]
        omitted = data.get('known_omitted_ids', [])
        require(isinstance(omitted, list) and all(isinstance(x, str) for x in omitted), 'INVALID_OMITTED_IDENTITIES')
        return rows, set(omitted)
    require(kind == "r10-ledger", "UNSUPPORTED_BINDING_ROUTE", kind)
    records = binding["records"]
    omitted = {r["canonical_entity_id"] for r in records if r["mapping_status"] == "OMITTED_BY_METHOD"}
    rows = [r for r in records if r["record_role"] == "NATIVE" and r["mapping_status"] != "OMITTED_BY_METHOD" and (run["method_id"] != "data-centric" or r["native_axis_kind"] == "SOURCE_NATIVE_ROW")]
    rows.sort(key=lambda x: x["native_ordinal"])
    return rows, omitted

def read_collision_proof(receipt, store):
    require(receipt is not None, 'COLLISION_MEMBERSHIP_PROOF_MISSING', status='UNAVAILABLE')
    proof, observed = store.json(receipt, with_observation=True)
    fields(proof, {'policy_id': str, 'premises': list, 'producer_property': str, 'graph': (str, dict), 'closure_decisions': (str, dict)}, 'INVALID_COLLISION_PROOF')
    for premise in proof['premises']:
        fields(artifact_ref(premise), {'sha256': str}, 'INVALID_COLLISION_PREMISE')
    return proof, observed

def collision_memberships(occurrences, rows, receipt, store, loaded=None):
    proof, observed = loaded or read_collision_proof(receipt, store)
    require(proof["policy_id"] == "same_service_collision_v1", "UNSUPPORTED_COLLISION_POLICY")
    for ref in proof["premises"]: store.read(ref)
    require(proof["producer_property"] == "COMPLETE_AT_MOST_ONCE_ROW_EMISSION", "COLLISION_PRODUCER_PROPERTY_MISSING")
    groups = defaultdict(list)
    for i, (key, service, _) in enumerate(occurrences): groups[key].append((i, service))
    by_key = defaultdict(list)
    for row in rows: by_key[row["native_key"]].append(row)
    require(Counter(k for k, _, _ in occurrences) == Counter(r["native_key"] for r in rows), "COLLISION_OUTPUT_MULTISET_MISMATCH")
    require(len({r["canonical_entity_id"] for r in rows}) == len(rows) and all(r["canonical_entity_id"] for r in rows), "COLLISION_ROW_IDENTITIES_NOT_UNIQUE")
    graph = store.json(proof["graph"])
    fields(graph, {'nodes': list}, 'INVALID_COLLISION_GRAPH')
    require(graph["nodes"] == list(range(len(rows))), "COLLISION_GRAPH_DOMAIN_MISMATCH")
    decision_data = store.json(proof['closure_decisions'])
    fields(decision_data, {'records': list}, 'INVALID_COLLISION_DECISIONS')
    decisions = decision_data['records']
    decision_groups = defaultdict(list)
    for rec in decisions:
        fields(rec, {'native_key': str, 'candidate_native_rows': list, 'assignment_ordinal': int, 'candidate_identities': list, 'native_cluster': (str, int)}, 'INVALID_COLLISION_DECISION')
        require(type(rec['assignment_ordinal']) is int and all(type(x) is int for x in rec['candidate_native_rows']), 'INVALID_COLLISION_DECISION')
        for identity in rec['candidate_identities']: fields(identity, {'canonical_entity_id': str}, 'INVALID_COLLISION_DECISION')
        decision_groups[rec['native_key']].append(rec)
    result = {}; derived = []; proof_groups = []
    for key, source_rows in by_key.items():
        services = {s for _, s in groups[key]}
        require(len(services) == 1, "COLLISION_DIFFERENT_SERVICES", key)
        if len(source_rows) > 1:
            expected_rows = sorted(r["native_ordinal"] for r in source_rows)
            require(key in decision_groups and all(sorted(d["candidate_native_rows"]) == expected_rows for d in decision_groups[key]), "COLLISION_DECISION_ROW_MISMATCH", key)
            require(sorted(d["assignment_ordinal"] for d in decision_groups[key]) == [i for i, _ in groups[key]], "COLLISION_OCCURRENCE_MISMATCH", key)
            expected_ids = {r["canonical_entity_id"] for r in source_rows}
            require(all({x["canonical_entity_id"] for x in d["candidate_identities"]} == expected_ids and str(d["native_cluster"]) in services for d in decision_groups[key]), "COLLISION_DECISION_IDENTITY_MISMATCH", key)
            proof_groups.append({'native_key': key, 'candidate_source_ordinals': expected_rows, 'candidate_canonical_ids': sorted(expected_ids), 'output_occurrence_ordinals': [i for i, _ in groups[key]], 'common_service': next(iter(services))})
        for row in source_rows:
            result[row["canonical_entity_id"]] = next(iter(services))
            if len(source_rows) > 1: derived.append(row["canonical_entity_id"])
    return result, {"policy_id": proof["policy_id"], "derived_entity_ids": sorted(derived), 'receipt_artifact': observed, 'collision_groups': proof_groups, "membership_status": "PROVEN_BY_BINDING_INVARIANCE", "occurrence_to_row_assignment": None, "historical_ambiguity_preserved": True, "upstream_collision_effects_preserved": True}

def bind(candidate, run, evidence, store):
    base = evidence["units"].get(candidate.unit)
    require(base is not None, "ENTITY_UNIT_NOT_AVAILABLE", candidate.unit, "UNAVAILABLE")
    rows, omitted = binding_rows(run, store)
    omitted |= set(run.get("known_omitted_ids", []))
    require(omitted <= base, "OMITTED_ID_OUTSIDE_BASE")
    by_key = defaultdict(list); by_ordinal = {}
    for row in rows or []:
        require(row["native_ordinal"] not in by_ordinal, "DUPLICATE_AXIS_ORDINAL")
        by_ordinal[row["native_ordinal"]] = row; by_key[row["native_key"]].append(row)
    metadata = {}; issues = list(candidate.issues); unassigned = set(); memberships = {}; pairs = []; duplicate_count = 0
    member_sets = defaultdict(set); unresolved = []
    has_collision = any(len(x) > 1 for x in by_key.values())
    if has_collision and run["method_id"] == "data-centric" and all(ordinal is None for _, _, ordinal in candidate.memberships):
        loaded = read_collision_proof(run.get('collision_receipt'), store)
        proof, _ = loaded
        for role in ('assignment', 'axis'):
            require(run['artifacts'].get(role) is not None, 'COLLISION_PREMISE_NOT_AVAILABLE', role, 'UNAVAILABLE')
            current = artifact_ref(run['artifacts'][role])
            matches = [artifact_ref(p) for p in proof['premises'] if store.path(artifact_ref(p)['path']) == store.path(current['path']) and artifact_ref(p).get('member') == current.get('member')]
            require(len(matches) == 1 and digest(store.read(current)) == matches[0]['sha256'], 'COLLISION_RUN_BINDING_MISMATCH', role)
        fields(run['binding'].get('provenance'), {'closure': str}, 'INVALID_COLLISION_BINDING_PROVENANCE')
        require(store.path(run['binding']['provenance']['closure']) == store.path(artifact_ref(proof['closure_decisions'])['path']), 'COLLISION_CLOSURE_BINDING_MISMATCH')
        memberships, metadata = collision_memberships(candidate.memberships, rows, run.get('collision_receipt'), store, loaded)
        require(set(memberships) <= base, 'BOUND_ID_OUTSIDE_BASE')
        for eid, service in memberships.items(): member_sets[eid].add(service)
    else:
        for key, service, ordinal in candidate.memberships:
            require(isinstance(key, str) and (service is None or isinstance(service, str)), 'INVALID_NATIVE_MEMBERSHIP')
            if ordinal is not None and (type(ordinal) is not int or ordinal < 0):
                issues.append(InputError('INVALID_NATIVE_ORDINAL', str(ordinal)).record()); unresolved.append((key, service, ordinal)); continue
            if rows is None: eid = key; status = "EXACT"
            else:
                if ordinal is not None and ordinal not in by_ordinal:
                    issues.append(InputError('NATIVE_ORDINAL_NOT_FOUND', str(ordinal)).record()); unresolved.append((key, service, ordinal)); continue
                matches = [by_ordinal[ordinal]] if ordinal is not None else by_key.get(key, [])
                if len(matches) != 1:
                    issues.append(InputError("NATIVE_ID_BINDING_NOT_UNIQUE", str(key)).record()); unresolved.append((key, service, ordinal)); continue
                row = matches[0]
                if row["native_key"] != key:
                    issues.append(InputError("NATIVE_AXIS_ALIGNMENT_MISMATCH", str(key)).record()); unresolved.append((key, service, ordinal)); continue
                eid, status = row["canonical_entity_id"], row["mapping_status"]
            if status not in ("EXACT", "EXACT_TRANSFORMED_ID") or eid not in base:
                issues.append(InputError("UNRESOLVED_NATIVE_ID", str(key)).record()); unresolved.append((key, service, ordinal)); continue
            pairs.append({"native_key": key, "native_ordinal": ordinal, "canonical_id": eid,
                          "binding_native_ordinal": row["native_ordinal"] if rows is not None else None,
                          "mapping_record_id": row.get("mapping_record_id") if rows is not None else None})
            if service is None:
                unassigned.add(eid); continue
            if service in member_sets[eid]: duplicate_count += 1
            member_sets[eid].add(service)
    overlaps = sorted(e for e, services in member_sets.items() if len(services) > 1)
    for eid in overlaps:
        issues.append(InputError('OVERLAPPING_MEMBERSHIP' if candidate.metadata.get('allows_overlap') else 'CONFLICTING_HARD_MEMBERSHIP', eid, 'NATIVE_ONLY' if candidate.metadata.get('allows_overlap') else 'INVALID').record())
    assigned = set(member_sets)
    require(not (assigned & unassigned), "ASSIGNED_AND_UNASSIGNED_ID")
    require(not (assigned & omitted), "ASSIGNED_AND_OMITTED_ID")
    hard = not overlaps and not candidate.metadata.get('hard_view_unavailable')
    memberships = {e: next(iter(s)) for e, s in member_sets.items()} if hard else {}
    missing = base - assigned
    unaccounted = missing - omitted - unassigned
    if unaccounted: issues.append(InputError("UNACCOUNTED_CANONICAL_IDS", str(len(unaccounted))).record())
    # Findings count distinct input facts, not repeated memberships of one row.
    issues=list({(x['status'],x['reason_code'],x.get('detail','')):x for x in issues}.values())
    canonical_pairs = sorted((e, s) for e, services in member_sets.items() for s in services)
    native_pairs = set((k, o, s) for k, s, o in candidate.memberships if s is not None)
    # Proven colliding source rows are distinct occurrences, not serialization duplicates.
    native_sizes = Counter(s for _, s, _ in candidate.memberships if s is not None) if metadata.get('policy_id') == 'same_service_collision_v1' else Counter(s for _, _, s in native_pairs)
    descriptors = {'entity_size_unit': candidate.unit, 'native_services': sorted(native_sizes), 'native_membership_sizes': dict(sorted(native_sizes.items())), 'native_membership_count_basis': 'PROVEN_DISTINCT_ROW_OCCURRENCES' if metadata.get('policy_id') == 'same_service_collision_v1' else 'DISTINCT_NATIVE_ID_SERVICE_PAIRS', 'resolved_membership_sizes': dict(sorted(Counter(s for _, s in canonical_pairs).items())), 'resolved_unique_assigned_count': len(assigned), 'resolved_distinct_membership_count': len(canonical_pairs), 'resolved_count_basis': 'LOWER_BOUND' if unresolved else 'EXACT', 'overlap_ids': overlaps, 'hard_view_established': hard, 'canonical_membership_pairs': canonical_pairs, 'unresolved_native_rows': unresolved}
    fingerprint = stable({'pairs': canonical_pairs, 'unassigned': sorted(unassigned), 'omitted': sorted(omitted), 'bindings': sorted(pairs, key=stable), 'derivation': {k: v for k, v in metadata.items() if k not in ('receipt_artifact', 'collision_groups')}, 'unresolved': unresolved})
    return {"membership": memberships, 'assigned': assigned, 'hard_established': hard, 'native_descriptors': descriptors, 'input_fingerprint': fingerprint, "base": base, "unit": candidate.unit, "known_omitted": omitted, "unassigned": unassigned,
            "unaccounted": unaccounted, "issues": issues, "binding_pairs": pairs, "duplicate_memberships": duplicate_count, "derivation": metadata}
