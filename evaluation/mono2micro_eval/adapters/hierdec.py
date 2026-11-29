import re
import math
from ..contracts import Candidate, require, InputError, fields
from ..artifacts import csv_rows

def expected_extent(meta, observed_rows):
    """Count the saved single-analysis native loop, never run clustering."""
    hps = meta.get('clustering_hps', {})
    require(isinstance(hps, dict), 'INVALID_HIERDEC_EXTENT_METADATA', 'clustering_hps')
    if hps.get('strategy') != 'alternating_epsilon': return None
    analyses = meta.get('hyperparameters', {})
    require(isinstance(analyses, dict), 'INVALID_HIERDEC_EXTENT_METADATA', 'hyperparameters')
    if len(analyses) != 1: return None
    analysis = next(iter(analyses.values()))
    require(isinstance(analysis, dict), 'INVALID_HIERDEC_EXTENT_METADATA', 'hyperparameters analysis')
    step = hps.get('epsilon_step'); limit = analysis.get('epsilon')
    require(type(step) in (int, float) and type(limit) in (int, float) and math.isfinite(step) and math.isfinite(limit) and step > 0 and limit > 0, 'INVALID_HIERDEC_EPSILON_CONFIG')
    epsilon = 1e-10; count = 1
    # More rows than the observed container already disproves completeness.
    while count <= observed_rows:
        count += 1; epsilon += step
        if epsilon >= limit: return count
    return count

def read(run, store):
    a = run["artifacts"]; rows = [row for row in csv_rows(store.read(a["assignment"])) if row != []]
    require(rows and rows[0] and rows[0][0] == "layer number" and len(set(rows[0][1:])) == len(rows[0])-1, "INVALID_HIERDEC_HEADER")
    axis = rows[0][1:]; meta = {}; receipt = {}; selection_issues = []
    for role in ('metadata', 'completion'):
        try:
            require(a.get(role) is not None, 'HIERDEC_SELECTION_EVIDENCE_MISSING', role, 'UNAVAILABLE')
            value = store.json(a[role]); require(isinstance(value, dict), 'INVALID_HIERDEC_METADATA')
            if role == 'metadata': meta = value
            else: receipt = value
        except InputError as exc: selection_issues.append(dict(exc.record(), scope='TERMINAL_SELECTION'))
    hps = {}
    try:
        require('clustering_hps' in meta, 'HIERDEC_SELECTION_EVIDENCE_MISSING', 'clustering_hps', 'UNAVAILABLE')
        fields(meta, {'clustering_hps': dict}, 'INVALID_HIERDEC_METADATA')
        hps = meta['clustering_hps']
        require('atoms' in hps, 'HIERDEC_SELECTION_EVIDENCE_MISSING', 'atoms', 'UNAVAILABLE')
        fields(hps, {'atoms': list}, 'INVALID_HIERDEC_METADATA')
    except InputError as exc: selection_issues.append(dict(exc.record(), scope='TERMINAL_SELECTION'))
    if isinstance(hps.get('atoms'), list):
        require(hps['atoms'] == axis, 'NATIVE_AXIS_ALIGNMENT_MISMATCH')
    extent = None
    try: extent = expected_extent(meta, len(rows)-1)
    except InputError as exc: selection_issues.append(dict(exc.record(), scope='TERMINAL_SELECTION'))
    complete = not selection_issues and receipt.get('status') == 'COMPLETED' and receipt.get('exit_code') == 0 and extent == len(rows)-1
    if 'subject' in receipt: require(receipt['subject'] == run.get('subject_id'), 'HIERDEC_COMPLETION_SUBJECT_MISMATCH')
    run['_auxiliary_findings'] = selection_issues
    seen = set(); candidates = []; previous = -1; ordered = True
    for row in rows[1:]:
        key = row[0] if row else "missing-layer"
        require(key not in seen, "DUPLICATE_LAYER_ID", key); seen.add(key)
        match = re.fullmatch(r"layer (\d+)", key)
        valid = bool(match) and len(row) == len(axis)+1 and all(re.fullmatch(r"-?\d+", x) and int(x) >= -1 for x in row[1:])
        number = int(match[1]) if match else -1
        ordered &= number == previous+1; previous = number
        issues = [] if valid else [InputError("MALFORMED_HIERARCHY_ROW", key).record()]
        if valid and '-1' in row[1:] and hps.get('include_outliers') is not True:
            issues.append(InputError('HIERDEC_NOISE_SEMANTICS_NOT_ESTABLISHED', status='UNAVAILABLE' if hps.get('include_outliers') is None else 'INVALID').record())
        members = [(name, None if label == "-1" else label, i) for i, (name, label) in enumerate(zip(axis, row[1:]))] if valid else []
        candidates.append(Candidate(key, members, representative=False, role='INITIALIZATION' if number == 0 else 'EXPORTED_LAYER', issues=issues, metadata={'container_complete': complete, 'layer_number': number, 'expected_extent': extent, 'extent_policy': 'saved_single_analysis_alternating_epsilon_v1' if extent else None}))
    if candidates and candidates[0].metadata['layer_number'] == 0:
        complete &= [s for _, s, _ in candidates[0].memberships] == [str(i) for i in range(len(axis))]
    for prior, current in zip(candidates, candidates[1:]):
        groups = {}
        for (_, child, _), (_, parent, _) in zip(prior.memberships, current.memberships):
            if child is not None: groups.setdefault(child, set()).add(parent)
        complete &= all(len(parents) == 1 for parents in groups.values())
    for candidate in candidates: candidate.metadata['container_complete'] = complete and ordered and all(not x.issues for x in candidates)
    if complete and ordered and candidates and all(not x.issues for x in candidates):
        candidates[-1].representative = True
        candidates[-1].metadata["selection_policy"] = "native_terminal_return_v1"
    return candidates
