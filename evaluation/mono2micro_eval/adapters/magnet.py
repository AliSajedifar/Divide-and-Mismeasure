from collections import Counter, defaultdict
from ..contracts import Candidate, require, digest, InputError, fields, artifact_role
from ..artifacts import csv_rows, strict_json, artifact_ref

def read(run, store):
    a = run["artifacts"]; raw = store.read(artifact_role(a, 'axis')); axis, _ = strict_json(raw)
    require(isinstance(axis, list) and all(isinstance(x, dict) and isinstance(x.get('canonical_id'), str) for x in axis) and len({x["canonical_id"] for x in axis}) == len(axis), "INVALID_MAGNET_AXIS")
    rb = store.json(artifact_role(a, 'readback')); fields(rb, {'candidates': list}, 'INVALID_MAGNET_READBACK')
    selected = None; result = []
    try: selected = [[cell for cell in row if cell] for row in csv_rows(store.read(a['assignment']))]
    except InputError as exc: run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='NATIVE_SELECTION'))
    native_objectives = []
    if a.get("native_objectives"):
        try:
            obj_rows = csv_rows(store.read(a["native_objectives"]), ";")
            require(bool(obj_rows), 'EMPTY_NATIVE_OBJECTIVES')
            native_objectives = [dict(zip(obj_rows[0], row)) for row in obj_rows[1:]]
            # These native strings are diagnostic only; no Python literal execution is needed.
            for obj in native_objectives: obj.pop("community_dict", None)
        except InputError as exc: run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='NATIVE_OBJECTIVES'))
    for ordinal, item in enumerate(rb["candidates"]):
        try:
            fields(item, {'k': int}, 'INVALID_MAGNET_CANDIDATE_ID'); k = item['k']
            require(type(k) is int and k > 0, 'INVALID_MAGNET_CANDIDATE_ID')
        except InputError as exc:
            run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='CANDIDATE_RECORD', record_ordinal=ordinal)); continue
        candidate = Candidate(f'k-{k}', [], 'EXECUTABLE', False, metadata={'requested_k': k, 'selection_policy': 'RECORDED_NATIVE_SELECTED_K', 'native_objectives': [x for x in native_objectives if x.get('nb_clusters') == str(k)]})
        result.append(candidate)
        try:
            if item.get('artifact') is not None:
                hard_ref = item['artifact']
            else:
                require(run.get('hard_member_pattern') is not None, 'MAGNET_CANDIDATE_ARTIFACT_NOT_AVAILABLE', str(k), 'UNAVAILABLE')
                require(isinstance(run['hard_member_pattern'], str), 'INVALID_MAGNET_MEMBER_PATTERN')
                try: member = run['hard_member_pattern'].format(k=k)
                except (KeyError, ValueError, IndexError) as exc: raise InputError('INVALID_MAGNET_MEMBER_PATTERN') from exc
                hard_ref = {'path': artifact_ref(a['assignment'])['path'], 'member': member}
            candidate.metadata['native_artifact'] = hard_ref
            hard = store.json(hard_ref); fields(hard, {'k': int, 'node_axis_sha256': str, 'labels': list}, 'INVALID_MAGNET_HARD_CANDIDATE')
            require(type(hard['k']) is int and hard['k'] > 0 and hard['k'] == k, 'MAGNET_K_IDENTITY_MISMATCH')
            require(hard['node_axis_sha256'] == digest(raw) and len(hard['labels']) == len(axis), 'MAGNET_AXIS_BINDING_MISMATCH')
            require(all(type(x) is int for x in hard['labels']), 'INVALID_SERVICE_LABEL')
            require(all(0 <= x < k for x in hard['labels']), 'MAGNET_LABEL_OUT_OF_RANGE', f'Expected 0 <= label < {k}')
            groups = defaultdict(list)
            for node, label in zip(axis, hard['labels']): groups[str(label)].append(node['canonical_id'])
            candidate.memberships = [(node['canonical_id'], str(label), i) for i, (node, label) in enumerate(zip(axis, hard['labels']))]
            if k == rb.get('selected_k') and selected is not None:
                try:
                    require(Counter(tuple(sorted(g)) for g in groups.values()) == Counter(tuple(sorted(g)) for g in selected), 'NATIVE_SELECTION_MISMATCH')
                    candidate.representative = True
                except InputError as exc: run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='NATIVE_SELECTION', candidate_id=candidate.candidate_id))
        except InputError as exc: candidate.issues.append(exc.record())
    return result
