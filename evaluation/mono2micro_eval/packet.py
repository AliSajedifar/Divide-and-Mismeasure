"""Read the two canonical packet files and check their internal relationships."""
from collections import Counter, defaultdict
from pathlib import Path

from .artifacts import strict_json
from .contracts import METHODS, PROFILE, InputError, PreflightError, digest, fields, require, unique_index


def check_count(record, field, observed, reason, identity):
    if field in record:
        declared = record[field]
        require(type(declared) is int and declared == observed, reason,
                f"{identity}: {field} declares {declared}, observed {observed}")


def identity_set(values, reason, identity):
    require(isinstance(values, list) and all(isinstance(value, str) for value in values), reason, identity)
    ids = set(values)
    require(len(ids) == len(values), reason, f'{identity}: duplicate identity')
    return ids


def resolved_memberships(entry, owner):
    descriptors = entry.get('native_descriptors')
    if not isinstance(descriptors, dict) or 'canonical_membership_pairs' not in descriptors:
        return None
    pairs = descriptors['canonical_membership_pairs']
    require(isinstance(pairs, list), 'INVALID_RESOLVED_MEMBERSHIP', owner)
    services = defaultdict(set)
    sizes = Counter()
    for pair in pairs:
        require(isinstance(pair, (list, tuple)) and len(pair) == 2 and
                all(isinstance(value, str) for value in pair), 'INVALID_RESOLVED_MEMBERSHIP', owner)
        entity, service = pair
        require(service not in services[entity], 'INVALID_RESOLVED_MEMBERSHIP', f'{owner}: duplicate {pair}')
        services[entity].add(service)
        sizes[service] += 1
    reason = 'RESOLVED_MEMBERSHIP_COUNT_MISMATCH'
    check_count(descriptors, 'resolved_unique_assigned_count', len(services), reason, owner)
    check_count(descriptors, 'resolved_distinct_membership_count', len(pairs), reason, owner)
    if 'resolved_membership_sizes' in descriptors:
        check_sizes(descriptors['resolved_membership_sizes'], sizes, reason, owner)
    return services


def check_sizes(declared, observed, reason, identity):
    require(isinstance(declared, dict) and declared.keys() == observed.keys(), reason,
            f'{identity}: service identities differ from occupied services')
    for service, count in observed.items():
        check_count(declared, service, count, reason, identity)


def run_evidence(manifest, field, run_id):
    records = manifest.get(field, {})
    require(isinstance(records, dict), 'INVALID_VIEW_EVIDENCE', field)
    record = records.get(run_id, {})
    require(isinstance(record, dict), 'INVALID_VIEW_EVIDENCE', f'{field}: {run_id}')
    return record


def check_view_counts(view, vid, entry, memberships, scopes, manifest):
    base, scored = scopes.get('base'), scopes.get('scored')
    panel, policy = view['panel'], view['policy']
    count = view.get('assigned_count')
    unknown_cover = policy == 'native_cover_v1' and view.get('assignment_scope_status') == 'UNKNOWN'
    if 'assigned_count' in view:
        valid = count is None if unknown_cover else type(count) is int and count >= 0
        require(valid, 'VIEW_ASSIGNED_COUNT_MISMATCH', f'{vid}: assigned_count declares {count}')

    active = None
    if view.get('active_services') is not None:
        active = identity_set(view['active_services'], 'INVALID_ACTIVE_SERVICES', vid)
        check_count(view, 'K_active', len(active), 'VIEW_ACTIVE_COUNT_MISMATCH', vid)
    elif 'active_services' in view:
        require(view.get('K_active') is None, 'VIEW_ACTIVE_COUNT_MISMATCH',
                f"{vid}: K_active declares {view.get('K_active')} with unknown active services")
    elif view.get('K_active') is not None:
        require(type(view['K_active']) is int and view['K_active'] >= 0, 'VIEW_ACTIVE_COUNT_MISMATCH', vid)
    if view.get('hard_established') is False:
        require(active is None and view.get('K_active') is None, 'VIEW_ACTIVE_SERVICES_MISMATCH',
                f'{vid}: active hard services declared without a hard assignment')

    sizes = view.get('sizes')
    if active is not None and sizes is not None:
        require(isinstance(sizes, dict) and sizes.keys() == active and
                all(type(n) is int and n > 0 for n in sizes.values()), 'VIEW_SERVICE_SIZES_MISMATCH', vid)

    assigned = scopes.get('assigned')
    if base is not None and assigned is not None:
        require(assigned <= base, 'INVALID_VIEW_POPULATION', f'{vid}: assigned identities outside base')
    source_panel = panel in ('entity', 'source_entity', 'java_classic_size')
    native_panel = panel in ('entity', 'reference', 'native_cover') or (source_panel and '/native_hard/' in policy)
    if policy == 'native_cover_v1':
        native_panel = panel in ('type', 'reference') and not unknown_cover
    if base is None:
        return
    if native_panel and memberships is not None and entry.get('unit') == view.get('unit'):
        # Fixed-reference views can include only part of a candidate's assignment.
        resolved = base.intersection(memberships)
        if assigned is not None:
            require(assigned == resolved, 'VIEW_ASSIGNED_POPULATION_MISMATCH', vid)
        assigned = resolved
        if view.get('hard_established') is not False:
            occupied = Counter(service for entity in assigned for service in memberships[entity])
            if active is not None:
                require(active == occupied.keys(), 'VIEW_ACTIVE_SERVICES_MISMATCH', vid)
            check_count(view, 'K_active', len(occupied), 'VIEW_ACTIVE_COUNT_MISMATCH', vid)
            if sizes is not None:
                check_sizes(sizes, occupied, 'VIEW_SERVICE_SIZES_MISMATCH', vid)
    elif source_panel and '/source_plurality_projection/' in policy:
        # The dual projection ledger is per run. Only use this candidate's ledger.
        ledger = run_evidence(manifest, 'projections', entry['run_id'])
        if ledger.get('parent_candidate_id') == entry['candidate_id'] and 'owners' in ledger:
            owners = unique_index(ledger['owners'], 'owner_id')
            assigned = {owner for owner in base if owner in owners and owners[owner].get('selected_service') is not None}
    elif source_panel and '/hard_argmax/' in policy:
        capture = run_evidence(manifest, 'native_overlap', entry['run_id'])
        if capture.get('parent_candidate_id') == entry['candidate_id'] and 'absent_native_ids' in capture:
            assigned = base - identity_set(capture['absent_native_ids'], 'INVALID_VIEW_POPULATION', vid)

    # Hard, unblocked source and named-operation panels score exactly the
    # assigned identities. Fixed-typed panels retain separate parent coverage.
    if (scored is not None and view.get('hard_established') is True and not view.get('blocked')
            and (source_panel or panel in ('operation', 'source_entity_cohesion', 'common_operation'))):
        require(assigned is None or assigned == scored, 'VIEW_ASSIGNED_POPULATION_MISMATCH', vid)
        assigned = scored
    if assigned is None and count is not None and (source_panel or panel == 'reference'):
        # Older blocked owner lifts may retain a split example and the base,
        # but no complete set of assigned owners. Check the evidence that exists.
        witnessed = set(scored or ())
        admission = view.get('class_admission', {})
        require(isinstance(admission, dict), 'INVALID_VIEW_COVERAGE', vid)
        example = admission.get('split_class_example')
        if isinstance(example, dict) and isinstance(example.get('class_id'), str) and example['class_id'] in base:
            witnessed.add(example['class_id'])
        require(len(witnessed) <= count <= len(base), 'VIEW_ASSIGNED_COUNT_MISMATCH',
                f'{vid}: assigned_count declares {count}, {len(witnessed)} witnessed in a base of {len(base)}')
        if source_panel:
            check_count(admission, 'class_presence_count', count, 'VIEW_PARENT_COUNT_MISMATCH', vid)
    if assigned is not None:
        check_count(view, 'assigned_count', len(assigned), 'VIEW_ASSIGNED_COUNT_MISMATCH', vid)
        if source_panel or panel == 'native_cover':
            parent = view.get('parent_coverage', {})
            require(isinstance(parent, dict), 'INVALID_VIEW_COVERAGE', vid)
            check_count(parent, 'base_count', len(base), 'VIEW_PARENT_COUNT_MISMATCH', vid)
            check_count(parent, 'assigned_count', len(assigned), 'VIEW_PARENT_COUNT_MISMATCH', vid)
            if 'class_admission' in view:
                require(isinstance(view['class_admission'], dict), 'INVALID_VIEW_COVERAGE', vid)
                check_count(view['class_admission'], 'class_presence_count', len(assigned),
                            'VIEW_PARENT_COUNT_MISMATCH', vid)


def validate_packet(manifest, rows):
    fields(manifest, {'profile_id': str, 'views': dict, 'catalog': list, 'projects': list,
                      'runs': list, 'result_count': int, 'status_counts': dict}, 'INVALID_REPORT_PACKET')
    check_count(manifest, 'result_count', len(rows), 'RESULT_COUNT_MISMATCH', 'packet')
    projects = unique_index(manifest['projects'], 'subject_id')
    runs = unique_index(manifest['runs'], 'run_id')
    for run in runs.values():
        fields(run, {'method_id': str, 'subject_id': str}, 'INVALID_REPORT_RUN')
        require(run['method_id'] in METHODS, 'UNSUPPORTED_METHOD', run['method_id'])
        require(run['subject_id'] in projects, 'UNKNOWN_REPORT_PROJECT', run['subject_id'])
    if 'requested_run_ids' in manifest:
        requested = manifest['requested_run_ids']
        require(isinstance(requested, list) and all(isinstance(x, str) for x in requested)
                and len(requested) == len(runs) and set(requested) == runs.keys(), 'RUN_CATALOG_MISMATCH')

    candidates = {}
    owners = {}
    memberships = {}
    candidate_counts = Counter()
    representatives = defaultdict(set)
    for entry in manifest['catalog']:
        fields(entry, {'run_id': str, 'candidate_id': str, 'representative': bool, 'role': str},
               'INVALID_REPORT_CANDIDATE')
        run_id, candidate_id = key = entry['run_id'], entry['candidate_id']
        require(run_id in runs, 'UNKNOWN_REPORT_RUN', run_id)
        require(key not in candidates, 'DUPLICATE_REPORT_CANDIDATE', str(key))
        owner = f'{run_id}/{candidate_id}'
        require(owner not in owners, 'AMBIGUOUS_VIEW_OWNER', owner)
        candidates[key] = entry
        owners[owner] = key
        memberships[key] = resolved_memberships(entry, owner)
        candidate_counts[run_id] += 1
        if entry['representative']:
            representatives[run_id].add(candidate_id)
    check_count(manifest, 'catalog_candidate_count', len(candidates), 'CANDIDATE_COUNT_MISMATCH', 'packet')

    views = manifest['views']
    view_owners = {}
    populations = manifest.get('populations', {})
    require(isinstance(populations, dict), 'INVALID_REPORT_POPULATIONS')
    population_sets = {}
    for vid, view in views.items():
        fields(view, {'policy': str, 'panel': str}, 'INVALID_REPORT_VIEW')
        suffix = f"/{view['panel']}/{view['policy']}"
        owner = vid.removesuffix(suffix)
        require(vid.endswith(suffix) and owner in owners, 'INVALID_VIEW_OWNER', vid)
        run_id, candidate_id = key = view_owners[vid] = owners[owner]
        require(view.get('native_descriptor_ref', owner) == owner and view.get('run_id', run_id) == run_id
                and view.get('candidate_id', candidate_id) == candidate_id, 'INVALID_VIEW_OWNER', vid)
        scopes = {}
        for scope in ('base', 'scored', 'assigned'):
            ref = view.get(scope + '_population')
            if ref is not None:
                require(isinstance(ref, str) and isinstance(populations.get(ref), list),
                        'INVALID_VIEW_POPULATION', vid)
                if ref not in population_sets:
                    population_sets[ref] = identity_set(populations[ref], 'INVALID_VIEW_POPULATION', vid)
                scopes[scope] = population_sets[ref]
                check_count(view, scope + '_count', len(scopes[scope]), 'VIEW_POPULATION_COUNT_MISMATCH', vid)
        check_view_counts(view, vid, candidates[key], memberships[key], scopes, manifest)

    profile = manifest['profile_id']
    historical = profile == 'mono2micro_static_candidate_v1.2'
    require(historical or profile in (PROFILE, 'mono2micro_native_cover_v1'), 'UNSUPPORTED_PROFILE', profile)
    ordinary = profile == PROFILE and not manifest.get('study_policy')
    seen = set()
    per_run, per_candidate, per_view, statuses = Counter(), Counter(), Counter(), Counter()
    for row in rows:
        fields(row, {'view_id': str, 'result_id': str, 'run_id': str, 'candidate_id': str,
                     'family': str, 'status': str, 'scope_status': str, 'support': dict}, 'INVALID_REPORT_ROW')
        rid, vid, run_id = row['result_id'], row['view_id'], row['run_id']
        key = run_id, row['candidate_id']
        require(rid not in seen, 'DUPLICATE_REPORT_RESULT', rid)
        seen.add(rid)
        require(run_id in runs, 'UNKNOWN_REPORT_RUN', run_id)
        require(key in candidates, 'UNKNOWN_REPORT_CANDIDATE', str(key))
        require(vid in views, 'INVALID_REPORT_VIEW', vid)
        require(view_owners[vid] == key, 'RESULT_VIEW_OWNER_MISMATCH', rid)
        run = runs[run_id]
        for field in ('subject_id', 'method_id', 'source_snapshot_id'):
            require(row.get(field) == run.get(field), 'RESULT_RUN_IDENTITY_MISMATCH',
                    f"{rid}: {field} row {row.get(field)!r}, run {run.get(field)!r}")
        if not historical or 'profile_id' in row:
            require(row.get('profile_id') == profile, 'RESULT_PROFILE_MISMATCH', rid)
        if 'representative' in row:
            require(row['representative'] is candidates[key]['representative'], 'RESULT_CANDIDATE_MISMATCH', rid)
        if manifest.get('study_policy'):
            require((row.get('parent_run_id'), row.get('parent_candidate_id')) == key,
                    'RESULT_PARENT_MISMATCH', rid)
            fields(row, {'condition': str, 'panel': str, 'scope_policy': str, 'study_policy_id': str},
                   'INVALID_REPORT_ROW')
            view = views[vid]
            policy_and_condition, _, scope = view['policy'].rpartition('/')
            expected_panel = 'source_entity_cohesion' if row['panel'] == 'source_entity' and view.get('unit') == 'OPERATION' else row['panel']
            require(view['panel'] == expected_panel and
                    policy_and_condition == f"{row['study_policy_id']}/{row['condition']}" and
                    row['scope_policy'] == ('explicit_fixed_typed_v1' if 'fixed_typed' in row['family'] else scope),
                    'RESULT_VIEW_IDENTITY_MISMATCH', rid)
        expected = f"{vid}/{row['family']}"
        if ordinary or historical:
            component = row.get('component')
            require(component is None or isinstance(component, str), 'INVALID_REPORT_COMPONENT', rid)
            expected += '/' + (component or 'scalar')
        require(rid == expected, 'RESULT_ID_MISMATCH', rid)
        if ordinary:
            status = row['status']
            require(status in ('VALUE', 'INVALID', 'UNAVAILABLE', 'UNDEFINED', 'NATIVE_ONLY'),
                    'INVALID_ROW_STATUS', rid)
            require('value' in row and 'reason_code' in row, 'MISSING_RESULT_FIELD', rid)
            value, reason = row['value'], row['reason_code']
            consistent = (type(value) in (int, float) and reason is None if status == 'VALUE'
                          else value is None and isinstance(reason, str) and bool(reason))
            require(consistent, 'INCONSISTENT_RESULT_STATE', rid)
        per_run[run_id] += 1
        per_candidate[key] += 1
        per_view[vid] += 1
        statuses[row['status']] += 1

    require(all(type(n) is int for n in manifest['status_counts'].values())
            and dict(statuses) == manifest['status_counts'], 'STATUS_COUNTS_MISMATCH')
    for run_id, run in runs.items():
        if per_run[run_id]:
            subject = run['subject_id']
            snapshot = projects[subject].get('source_snapshot_id')
            require(isinstance(snapshot, str) and run.get('source_snapshot_id') == snapshot,
                    'RUN_PROJECT_SNAPSHOT_MISMATCH',
                    f"{run_id}: project {subject} snapshot {snapshot!r}, run snapshot {run.get('source_snapshot_id')!r}")
        check_count(run, 'result_count', per_run[run_id], 'RUN_RESULT_COUNT_MISMATCH', run_id)
        if run.get('candidate_count', 0) is None:
            require(candidate_counts[run_id] == 0, 'CANDIDATE_COUNT_MISMATCH', run_id)
        else:
            check_count(run, 'candidate_count', candidate_counts[run_id], 'CANDIDATE_COUNT_MISMATCH', run_id)
        if 'representative_ids' in run:
            ids = run['representative_ids']
            require(isinstance(ids, list) and all(isinstance(x, str) for x in ids)
                    and sorted(ids) == sorted(representatives[run_id]), 'REPRESENTATIVE_CATALOG_MISMATCH', run_id)
    for key, entry in candidates.items():
        check_count(entry, 'result_count', per_candidate[key], 'CANDIDATE_RESULT_COUNT_MISMATCH', str(key))
        require(entry.get('scheduling_state') != 'NOT_REQUESTED' or not per_candidate[key],
                'UNREQUESTED_CANDIDATE_RESULTS', str(key))
    for vid, view in views.items():
        check_count(view, 'result_count', per_view[vid], 'VIEW_RESULT_COUNT_MISMATCH', vid)


def load_packet(packet):
    packet = Path(packet)
    try:
        raw_manifest = (packet / 'manifest.json').read_bytes()
        manifest, _ = strict_json(raw_manifest)
        require(isinstance(manifest, dict), 'INVALID_REPORT_PACKET', 'manifest.json must contain an object')
        require(manifest.get('schema_version') == 'mono2micro_eval_packet_v2', 'INVALID_REPORT_PACKET')
        require(manifest.get('processing_state') == 'COMPLETED', 'PACKET_NOT_COMPLETED')
        raw_rows = (packet / 'results.jsonl').read_bytes()
        rows = [strict_json(line)[0] for line in raw_rows.splitlines() if line]
        validate_packet(manifest, rows)
        return manifest, rows, {'manifest.json': digest(raw_manifest), 'results.jsonl': digest(raw_rows)}
    except InputError as exc:
        raise PreflightError(exc.reason, exc.detail, exc.status) from exc
    except OSError as exc:
        raise PreflightError('REPORT_INPUT_NOT_READABLE', str(exc)) from exc
