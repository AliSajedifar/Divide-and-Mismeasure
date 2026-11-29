"""Explicit, evaluation-only derivatives; native candidates remain immutable."""
from collections import Counter, defaultdict
from copy import deepcopy
import io
import math
import json

from .contracts import Candidate, InputError, require, stable, outcome, digest
from . import mapping, views
from .artifacts import artifact_ref

POLICY = 'mono2micro_dual_view_relative_size_v1'
NED_R_ID = 'NED_relative_entity_mass_eps0p5_v1'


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


def mo2om_conditions(matrix, threshold, columns, native_rows):
    """Reproduce the frozen numeric mutation on a copy, then first argmax."""
    import numpy as np
    a = np.asarray(matrix)
    require(a.ndim == 2 and a.shape[1] > 0 and a.dtype.kind == 'f', 'INVALID_SOFT_MATRIX')
    require(np.isfinite(a).all() and (a >= 0).all() and (a <= 1).all(), 'INVALID_SOFT_SCORES')
    require(type(threshold) in (int, float) and math.isfinite(threshold) and 0 <= threshold <= 1,
            'INVALID_NUMERIC_THRESHOLD')
    require(columns == list(range(a.shape[1])), 'UNSUPPORTED_NATIVE_COLUMN_ORDER')
    require(len(native_rows) == len(a), 'NATIVE_AXIS_LENGTH_MISMATCH')
    copy = a.copy()
    for col in columns:
        copy[:, col][copy[:, col] < threshold] = -1
        copy[:, col][copy[:, col] >= threshold] = col
    overlap = []
    for row in copy.astype(int):
        labels = set(int(x) for x in row)
        if len(labels) > 1: labels.discard(-1)
        overlap.append(sorted(labels))
    require(all(isinstance(r, list) and r and all(type(x) is int for x in r) and
                (r == [-1] or (min(r) >= 0 and len(set(r)) == len(r))) for r in native_rows),
            'INVALID_NATIVE_MEMBERSHIPS')
    mismatches = [i for i, (x, y) in enumerate(zip(overlap, native_rows)) if x != sorted(y)]
    require(not mismatches, 'THRESHOLD_PARITY_FAILED', str(mismatches[:10]))
    hard = a.argmax(axis=1).tolist()
    maxima = a.max(axis=1) if len(a) else np.array([])
    margins = maxima - np.partition(a, -2, axis=1)[:, -2] if a.shape[1] > 1 else maxima
    def quantiles(x):
        return dict(zip(('min','q25','median','q75','max'), np.quantile(x, [0,.25,.5,.75,1]).tolist())) if len(x) else {}
    return hard, dict(threshold=threshold, column_order=columns,
        threshold_parity_rows=len(a), threshold_mismatches=0, native_axis_size=len(a),
        max_score_quantiles=quantiles(maxima), top_two_margin_quantiles=quantiles(margins),
        exact_max_ties=int(((a == maxima[:, None]).sum(axis=1) > 1).sum()),
        all_zero_rows=int((a == 0).all(axis=1).sum()), no_positive_discrimination_rows=int((a.max(axis=1) == a.min(axis=1)).sum()) if len(a) else 0,
        native_assigned=sum(r != [-1] for r in overlap), native_unassigned=overlap.count([-1]),
        native_overlapping=sum(len(r) > 1 for r in overlap),
        native_membership_multiplicity=sum(len(r) for r in overlap if r != [-1]),
        native_per_service_sizes=dict(Counter(str(s) for r in overlap for s in r if s != -1)),
        hard_assigned=len(hard), hard_unassigned=0, hard_overlapping=0,
        hard_occupied_K=len(set(hard)), hard_per_service_sizes=dict(Counter(map(str, hard))),
        hard_versus_native_changed_rows=sum(r != [h] for r, h in zip(overlap, hard)),
        native_metrics={}, native_metric_note='No stored native scalar metric receipt supplied; common hard scores are separate.')


def harden_mo2om(run, candidate, ev, store):
    refs = run.get('dual_view', {})
    require(refs.get('capture') is not None, 'PRE_THRESHOLD_CAPTURE_NOT_AVAILABLE', status='UNAVAILABLE')
    capture = store.json(refs['capture'])
    settings = store.json(refs['settings'])
    axis = list(store.json(run['artifacts']['axis']))
    require(capture.get('schema') == 'soft-memberships-v1' and capture.get('class_order') == axis,
            'SOFT_AXIS_MISMATCH')
    axis_hash = digest((json.dumps(axis,ensure_ascii=True,separators=(',',':'))+'\n').encode())
    require(capture.get('class_order_sha256') == axis_hash, 'SOFT_AXIS_DIGEST_MISMATCH')
    require(len(capture['records']) == 1, 'AMBIGUOUS_SELECTED_SOFT_MATRIX')
    rec = capture['records'][0]; meta = rec['arrays']['combined']
    require(type(rec.get('k')) is int and rec['k']>0 and type(rec.get('alpha')) in (int,float) and
            math.isfinite(rec['alpha']) and 0<=rec['alpha']<=1, 'INVALID_SOFT_SETTINGS')
    require(rec['alpha'] == settings['alpha'] == capture['requested_alpha'] and
            rec['threshold'] == settings['tau'] == capture['requested_threshold'] and
            rec['k'] == settings['K'] == capture['requested_k'], 'SOFT_SETTINGS_MISMATCH')
    # The inspected capture source calls array.copy before the numeric mutation.
    for ref in refs.get('producer_sources', []): store.read(ref)
    require(refs.get('capture_stage') == 'COMBINED_PRE_THRESHOLD_COPY' and refs.get('producer_sources'),
            'PRE_THRESHOLD_STAGE_NOT_ESTABLISHED', status='UNAVAILABLE')
    raw = store.read(dict(artifact_ref(refs['matrix']), sha256=meta['sha256'], bytes=meta['bytes']))
    import numpy as np
    try: matrix = np.load(io.BytesIO(raw), allow_pickle=False)
    except (ValueError, TypeError, OSError) as exc: raise InputError('INVALID_SAFE_NUMERIC_ARRAY', str(exc)) from exc
    require(isinstance(matrix, np.ndarray) and list(matrix.shape) == meta['shape'] and matrix.dtype.str == meta['dtype'],
            'SOFT_ARRAY_METADATA_MISMATCH')
    require(matrix.shape == (len(axis), rec['k']), 'SOFT_ARRAY_AXIS_MISMATCH')
    native = store.json(run['artifacts']['assignment'])['microservices']
    if refs.get('native_classes'):
        class_raw = store.read(refs['native_classes'])
        require(digest(class_raw)==capture['classes_json']['sha256'], 'CAPTURE_SOURCE_AXIS_MISMATCH')
        require(list(store.json(refs['native_classes']))==axis, 'CAPTURE_SOURCE_AXIS_MISMATCH')
    require([sorted(r) for r in native] == [sorted(r) for r in rec['thresholded_memberships']], 'CAPTURE_OUTPUT_MISMATCH')
    require(digest(store.read(run['artifacts']['assignment'])) == rec['primary_result']['sha256'], 'CAPTURE_PARENT_MISMATCH')
    hard, diagnostics = mo2om_conditions(matrix, rec['threshold'], list(range(rec['k'])), native)
    child = Candidate(candidate.candidate_id, [(key, str(label), i) for i, (key, label) in enumerate(zip(axis, hard))], candidate.unit)
    bound = mapping.bind(child, run, ev, store)
    diagnostics.update(alpha=rec['alpha'], requested_K=rec['k'],
        native_occupied_K=len(diagnostics['native_per_service_sizes']), input_matrix_sha256=digest(raw),
        input_matrix=refs['matrix'], capture=refs['capture'], shape=list(matrix.shape), dtype=matrix.dtype.str,
        capture_stage=refs['capture_stage'], parent_run_id=run['run_id'], parent_candidate_id=candidate.candidate_id,
        canonical_population=len(bound['base']), resolved_population=len(bound['assigned']),
        absent_native_ids=sorted(bound['base']-bound['assigned']),
        mapping_status='FULL' if set(bound['membership']) == bound['base'] and not bound['issues'] else 'PARTIAL_OR_BLOCKED',
        native_binding=run['binding'], derivation_policy='FIRST_ARGMAX_IN_RECORDED_COLUMN_ORDER')
    diagnostics['matrix_witness_rows'] = [dict(ordinal=i,native_key=axis[i],scores=matrix[i].tolist(),
        native_memberships=native[i],hard_label=hard[i]) for i in range(min(2,len(axis)))]
    bound['input_fingerprint'] = stable({'bound': bound['input_fingerprint'], 'matrix': digest(raw), 'policy': POLICY, 'condition':'hard_argmax'})
    return bound, diagnostics


def projected_source(bound, ev, source_unit, explicit=None):
    """Equal named-operation plurality; no invented zero-vote source labels."""
    base = ev['units'][source_unit]; owners = ev.get('executable_owners', {})
    ops = ev['operations']; membership = bound['membership']; votes = defaultdict(Counter)
    missing = defaultdict(list); children = defaultdict(list); assigned = {}; ledger = []
    issue = views.issue_for(bound['issues']) or ev.get('owner_issue') or ev.get('operation_issue')
    if not ev['inventory_complete'] and not issue:
        issue = dict(status='UNAVAILABLE', reason_code='OPERATION_INVENTORY_NOT_AVAILABLE')
    for oid, op in ops.items():
        owner = op.get('owner_id')
        require(owner in base, 'INVALID_OPERATION_OWNER', oid)
        if oid in owners: require(owners[oid] == owner, 'CONTRADICTORY_OWNER_LINK', oid)
        if oid not in membership: missing[owner].append(oid)
        else: votes[owner][membership[oid]] += 1
    for oid, owner in owners.items():
        require(owner in base, 'INVALID_EXECUTABLE_OWNER_MAP', oid)
        if oid in membership: children[owner].append((oid, membership[oid]))
    def order(label):
        try: return (0, int(label))
        except (TypeError, ValueError): return (1, str(label))
    moved = 0; voting = sum(sum(v.values()) for v in votes.values())
    for owner in sorted(base):
        v = votes[owner]; tied = []; resolution = 'NO_ESTABLISHED_SOURCE_OWNER'
        if missing[owner]: resolution = 'MISSING_ELIGIBLE_NATIVE_LABEL'
        elif v:
            tied = sorted([s for s, n in v.items() if n == max(v.values())], key=order)
            assigned[owner] = tied[0]; resolution = 'ELIGIBLE_OPERATION_PLURALITY'
            moved += sum(n for s, n in v.items() if s != tied[0])
        elif explicit and owner in explicit:
            labels = {s for _, s in children[owner]}
            require(not labels or labels == {explicit[owner]}, 'CONTRADICTORY_EXPLICIT_SOURCE_OWNER', owner)
            assigned[owner] = explicit[owner]; resolution = 'EXPLICIT_SAME_CANDIDATE_SOURCE_OWNER'
        elif children[owner] and len({s for _, s in children[owner]}) == 1:
            assigned[owner] = children[owner][0][1]; resolution = 'UNANIMOUS_NONVOTING_CHILD_OWNER'
        ledger.append(dict(owner_id=owner, votes=dict(v), missing_voters=sorted(missing[owner]),
            tie_set=tied if len(tied)>1 else [], selected_service=assigned.get(owner), resolution=resolution,
            nonvoting_child_evidence=children[owner] if not v else []))
    diagnostics = dict(policy_id='magnet_source_plurality_v1', owners=ledger,
        split_owners=sum(len(v)>1 for v in votes.values()), ties=sum(bool(r['tie_set']) for r in ledger),
        zero_vote_cases=dict(Counter(r['resolution'] for r in ledger if not r['votes'])),
        moved_voting_operations=moved, voting_operations=voting, moved_fraction=moved/voting if voting else None,
        missing_voter_ids=sorted(o for ids in missing.values() for o in ids),
        unresolved_owner_ids=sorted(base-set(assigned)), native_occupied_K=len(set(membership.values())),
        projected_occupied_K=len(set(assigned.values())), services_lost=sorted(set(membership.values())-set(assigned.values())))
    result = dict(bound, unit=source_unit, base=base, membership=assigned, assigned=set(assigned),
        known_omitted=base-set(assigned), unassigned=set(), unaccounted=set(), issues=[issue] if issue else [],
        hard_established=issue is None,
        input_fingerprint=stable({'native':bound['input_fingerprint'], 'projection': diagnostics}))
    return result, diagnostics


def typed_scope(ev):
    included = []; excluded = {}; invalid = []
    for oid, op in sorted(ev['operations'].items()):
        if op.get('signature_error') or op.get('inventory_error'):
            invalid.append(oid)
        if op.get('inventory_known') is True and op.get('signature_known') is True and not op.get('signature_error') and not op.get('inventory_error'):
            included.append(oid)
        else: excluded[oid] = op.get('signature_issue') or ('INVALID_SIGNATURE_FACTS' if oid in invalid else 'SIGNATURE_NOT_AVAILABLE')
    return dict(policy_id='explicit_fixed_typed_v1', included_ids=included, excluded_ids=excluded,
                reason_counts=dict(Counter(excluded.values())), typed_count=len(included), total_count=len(ev['operations']),
                relation_to_named='EQUAL' if len(included)==len(ev['operations']) else 'RESTRICTED',
                activated=bool(included), reason=None if included else 'NO_ELIGIBLE_TYPED_OPERATIONS',
                invalid_operation_ids=invalid, evidence_fingerprint=ev['fingerprints']['CHM'])
