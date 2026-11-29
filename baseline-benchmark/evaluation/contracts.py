"""Dependency-local validation of saved identities and prepared evidence."""
from collections import Counter, defaultdict
from common.io import digest


class InvalidEvidence(ValueError):
    pass


class MissingEvidence(Exception):
    pass


def require(ok, message):
    if not ok:
        raise InvalidEvidence(message)


def identity(record, key):
    require(record.get(key) == digest({k:v for k,v in record.items() if k != key}),
            key + '_MISMATCH')


def memberships(rows, universe, *, complete=False):
    """Count exact repeats before constructing a hard map; zero is a real label."""
    seen, groups = set(), defaultdict(set)
    duplicates = 0
    for row in rows:
        u, s = row['entity_id'], row['cluster_id']
        require(u in universe, 'UNKNOWN_MEMBER_ID')
        require(type(s) in (str, int) and s != '', 'INVALID_SERVICE_LABEL')
        # Preserve int/string distinctions in general adapters.
        label = str(s) if type(s) is int else 'str:' + s
        pair = u, label
        duplicates += pair in seen
        seen.add(pair)
        groups[u].add(label)
    overlap = sum(len(v)>1 for v in groups.values())
    support = dict(raw_membership_count=len(rows), duplicate_membership_count=duplicates,
                   distinct_membership_count=len(seen), unique_assigned_entities=len(groups),
                   overlap_entity_count=overlap, unassigned_entity_count=len(universe)-len(groups),
                   unknown_entity_count=0, assignment_coverage=len(groups)/len(universe) if universe else None)
    if complete:
        require(not duplicates and not overlap and set(groups)==set(universe),
                'MALFORMED_COMPLETE_BASELINE_PARTITION')
    if overlap:
        return None, support, 'NATIVE_ONLY', 'NO_COMPATIBLE_HARD_VIEW'
    if not groups:
        return {}, support, 'UNDEFINED', 'NO_ASSIGNED_ENTITIES'
    require(complete or set(groups)==set(universe), 'PARTIAL_HARD_VIEW_NOT_REQUESTED')
    return {u:next(iter(v)) for u,v in groups.items()}, support, None, None


def saved_input(data, subject, manifest):
    require(data.get('schema_version')=='mono2micro-baseline-input-v1', 'INPUT_SCHEMA')
    identity(data, 'input_id')
    ids = [r['id'] for r in data['entities']]
    require(len(set(ids))==len(ids) and ids==sorted(ids), 'INPUT_ENTITY_IDENTITIES')
    require(data['population_id']==digest(dict(policy=data['population_policy'],
                    entity_unit=data['entity_unit'], entity_ids=ids)), 'POPULATION_ID_MISMATCH')
    for k in ('input_id','population_id','artifact_set_id'):
        require(subject[k]==manifest[k]==data[k], k+'_BINDING')
    require(subject['entity_unit']==data['entity_unit'], 'ENTITY_UNIT_BINDING')
    return set(ids)


def graph(data):
    calls=data['calls']; ids={e['id'] for e in data['entities']}; seen=set(); edges=[]
    require(calls.get('policy')=='local-declared-call-physical-site-union-v1', 'UNKNOWN_COUNT_POLICY')
    require(calls.get('state') in ('available','partial','unavailable','invalid'), 'CALL_STATE')
    for e in calls['edges']:
        pair=e['source_id'],e['target_id']; c=e['site_count']
        require(all(u in ids for u in pair), 'UNKNOWN_GRAPH_ENDPOINT')
        require(type(c) is int and c>0, 'INVALID_SITE_COUNT')
        require(pair not in seen, 'DUPLICATE_AGGREGATED_PAIR')
        seen.add(pair); edges.append((*pair,c))
    require(calls['state'] not in ('unavailable','invalid') or not edges, 'UNUSABLE_GRAPH_WITH_EDGES')
    return edges


def saved_partition(p, data, run, catalog):
    require(p.get('schema_version')=='mono2micro-baseline-partition-v1', 'PARTITION_SCHEMA')
    identity(p,'candidate_id')  # Before membership normalization.
    require(run==catalog['run_record'], 'SAVED_RUN_CATALOG_MISMATCH')
    require(run['request_id']==digest(run['identity']), 'REQUEST_ID_MISMATCH')
    request = run['identity']
    params = run['parameters']
    require(request['input_id'] == data['input_id'] and run['seed'] == params['seed']
            and run['k_requested'] == params['K'], 'REQUEST_PARAMETER_BINDING')
    if 'treatment' in request:
        require(request['treatment'] == run['treatment'] and request['parameters'] == params,
                'REQUEST_PARAMETER_BINDING')
    else:
        # The repeated size control records its complete capacities directly in the job spec.
        require(request['family'] == run['treatment'] == 'RAND-SIZE'
                and request['effective_seed'] == params['seed'] and request['K'] == params['K']
                and request['capacities'] == params['capacities'], 'REQUEST_PARAMETER_BINDING')
    for k in ('input_id','population_id','artifact_set_id'):
        require(p[k]==data[k]==run[k], k+'_PARTITION_BINDING')
    for k in ('candidate_id','request_id','treatment'):
        require(p[k]==run[k], k+'_RUN_BINDING')
    require(p['treatment']==catalog['treatment'] and run['status'] in ('success','valid_degenerate'), 'RUN_SELECTION')
    if p.get('partition_type')!='hard':
        return None, {}, 'NATIVE_ONLY', 'NO_COMPATIBLE_HARD_VIEW'
    owner,support,state,reason=memberships(p['assignments'], {e['id'] for e in data['entities']},complete=True)
    sizes=Counter(owner.values())
    require(run['k_actual']==len(sizes) and sorted(run['cluster_sizes'])==sorted(sizes.values()), 'RUN_SIZE_BINDING')
    return owner,support,state,reason


def operation_view(view, operations, data):
    ids={e['id'] for e in data['entities']}
    for k in ('input_id','population_id','artifact_set_id'):
        require(view[k]==data[k], 'OPERATION_'+k+'_BINDING')
    require(set(view['inventories'])==ids, 'OPERATION_INVENTORY_UNIVERSE')
    require(view['operation_scope_id']=='source_named_declared_v1' and view['tokenizer_id']=='monoembed_simple_name_case_preserving_v1', 'OPERATION_POLICY_BINDING')
    entity_files={e['id']:e['file_id'] for e in data['entities']}
    seen=set(); counts=Counter()
    for op in operations:
        require(op['operation_id'] not in seen, 'DUPLICATE_OPERATION_ID')
        seen.add(op['operation_id'])
        require(op['owner_entity_id'] in ids, 'UNKNOWN_OPERATION_OWNER')
        require(op['file_id']==entity_files[op['owner_entity_id']], 'OPERATION_OWNER_FILE')
        counts[op['owner_entity_id']]+=1
        name=op['simple_name']
        require(name is None or isinstance(name,str) and bool(name.strip()), 'BLANK_OPERATION_NAME')
        sig=op['signature']
        if sig is not None:
            require(set(sig)=={'inputs','outputs'} and all(isinstance(v,list) for v in sig.values()), 'SIGNATURE_SHAPE')
            require(all(isinstance(a,str) and a for v in sig.values() for a in v), 'SIGNATURE_ATOM')
    for u,r in view['inventories'].items():
        require(r['state'] in ('complete','unknown','incomplete'), 'INVENTORY_STATE')
        require(r['eligible_operation_count']==counts[u], 'OPERATION_INVENTORY_COUNT')


def reference_shape(ref):
    require(isinstance(ref,dict),'REFERENCE_SHAPE')
    for key in ('population_id','artifact_set_id','entity_unit','reference_id','purpose'):
        require(isinstance(ref.get(key),str) and bool(ref[key]),'REFERENCE_FIELD:'+key)
    require(isinstance(ref.get('provenance'),dict) and bool(ref['provenance']),'REFERENCE_PROVENANCE')
    ids=ref.get('entity_ids')
    require(isinstance(ids,list) and all(isinstance(x,str) and x for x in ids),'REFERENCE_IDS')
    require(len(ids)==len(set(ids)),'REFERENCE_DUPLICATE_ID')
    rows=ref.get('assignments')
    require(isinstance(rows,list),'REFERENCE_ASSIGNMENTS')
    require(all(isinstance(r,dict) and isinstance(r.get('entity_id'),str) and
                type(r.get('cluster_id')) in (str,int) and r['cluster_id']!='' for r in rows),'REFERENCE_ASSIGNMENT_SHAPE')
    memberships(rows,set(ids),complete=True)


def reference_view(ref, data, owner):
    reference_shape(ref)
    for k in ('population_id','artifact_set_id'):
        require(ref.get(k)==data[k], 'REFERENCE_'+k+'_BINDING')
    require(ref.get('entity_unit')==data['entity_unit'], 'REFERENCE_UNIT')
    ids=ref['entity_ids']; require(len(ids)==len(set(ids)) and set(ids)<=set(owner), 'REFERENCE_FIXED_UNIVERSE')
    labels, support, state, reason=memberships(ref['assignments'],set(ids),complete=True)
    require(ref.get('reference_id') and ref.get('provenance') and ref.get('purpose'), 'REFERENCE_PROVENANCE')
    return labels,{u:owner[u] for u in ids}
