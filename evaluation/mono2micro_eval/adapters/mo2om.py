from ..contracts import Candidate, require, InputError, fields, artifact_role

def read(run, store):
    a = run["artifacts"]; data = store.json(a["assignment"]); axis_data = store.json(artifact_role(a, 'axis'))
    fields(data, {'microservices': list}, 'INVALID_MO2OM_FORMAT')
    require(isinstance(axis_data, dict), 'INVALID_MO2OM_AXIS'); axis = list(axis_data)
    rows = data["microservices"]; require(len(rows) == len(axis), "NATIVE_AXIS_LENGTH_MISMATCH")
    members = []; issues = []; unsupported = []; observations = []
    for i, (key, labels) in enumerate(zip(axis, rows)):
        if not isinstance(labels, list) or not labels or not all(type(x) is int for x in labels) or (labels != [-1] and any(x < 0 for x in labels)):
            issues.append(InputError('UNSUPPORTED_MO2OM_MEMBERSHIP_ROW', str(i)).record()); unsupported.append({'ordinal': i, 'native_key': key, 'labels': labels}); continue
        if labels == [-1]: members.append((key, None, i))
        else:
            if len(set(labels)) != len(labels): observations.append({'reason_code': 'REPEATED_NATIVE_MEMBERSHIP_LABEL', 'ordinal': i, 'native_key': key, 'labels': labels})
            members.extend((key, str(x), i) for x in labels)
    return [Candidate("native", members, issues=issues, metadata={"allows_overlap": True, 'serialized_native_axis_count':len(axis), 'unsupported_native_rows': unsupported, 'native_grammar_observations': observations})]
