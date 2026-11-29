from ..contracts import Candidate, require, InputError, fields, artifact_role

def read(run, store):
    a = run["artifacts"]; data = store.json(a["assignment"])
    require(isinstance(data, list), "INVALID_MONOEMBED_CONTAINER")
    if any(key in a for key in ('runtime_rows', 'prepared_rows', 'axis')):
        runtime = store.json(artifact_role(a, 'runtime_rows')); prepared = store.json(artifact_role(a, 'prepared_rows')); axis = store.json(artifact_role(a, 'axis'))
        require(isinstance(runtime, list) and isinstance(prepared, list) and isinstance(axis, list), 'INVALID_MONOEMBED_BINDING')
        for row in runtime + prepared + axis: fields(row, {'native_key': str}, 'INVALID_MONOEMBED_BINDING_ROW')
        require(runtime == prepared, "PREPARATION_RUNTIME_BINDING_MISMATCH")
        names = [x["native_key"] for x in runtime]
        require(names == [x["native_key"] for x in axis], "NATIVE_AXIS_ALIGNMENT_MISMATCH")
    else: names = None
    selection = None; selected_index = 0 if len(data) == 1 else None
    if 'selected_index' in run:
        supplied = run['selected_index']
        if type(supplied) is int and 0 <= supplied < len(data): selected_index = supplied
        else:
            selected_index = None
            run.setdefault('_auxiliary_findings', []).append(dict(InputError('INVALID_MONOEMBED_SELECTION_INDEX').record(), scope='AP_FIT_ENRICHMENT'))
    if a.get('selection'):
        try:
            selection = store.json(a['selection'])
            fields(selection, {'labels': list}, 'INVALID_AP_SELECTION')
            if selected_index is None:
                run.setdefault('_auxiliary_findings', []).append(dict(InputError('AP_SELECTION_IDENTITY_NOT_AVAILABLE', status='UNAVAILABLE').record(), scope='AP_FIT_ENRICHMENT'))
        except InputError as exc:
            selection = None
            run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='AP_FIT_ENRICHMENT'))
    result = []
    for i, obj in enumerate(data):
        candidate = Candidate(f'decomposition-{i}', [], representative=i == selected_index, metadata={'selection_policy': 'SAVED_AP_RESULT'})
        result.append(candidate)
        try:
            fields(obj, {'names': list, 'clusters': list}, 'INVALID_MONOEMBED_RESULT')
            require(all(isinstance(n, str) for n in obj['names']) and len(set(obj['names'])) == len(obj['names']), 'INVALID_MONOEMBED_NAMES')
            require(len(obj['names']) == len(obj['clusters']), 'NATIVE_AXIS_LENGTH_MISMATCH')
            require(names is None or obj['names'] == names, 'NATIVE_AXIS_ALIGNMENT_MISMATCH')
            fit = selection if i == selected_index else None
            require(fit is None or obj['clusters'] == fit['labels'], 'NATIVE_SELECTION_MISMATCH')
            require(all(type(x) is int for x in obj['clusters']), 'INVALID_SERVICE_LABEL')
            candidate.metadata['ap_outcome'] = fit
            candidate.metadata['native_labels'] = obj['clusters']
            if any(x < 0 for x in obj['clusters']) or (fit is not None and fit.get('converged') is False):
                candidate.issues.append(InputError('AP_NEGATIVE_OR_FAILED_FIT', status='NATIVE_ONLY').record())
                candidate.metadata['hard_view_unavailable'] = True
            candidate.memberships = [(n, str(label) if label >= 0 and not candidate.metadata.get('hard_view_unavailable') else None, j) for j, (n, label) in enumerate(zip(obj['names'], obj['clusters']))]
        except InputError as exc: candidate.issues.append(exc.record())
    return result
