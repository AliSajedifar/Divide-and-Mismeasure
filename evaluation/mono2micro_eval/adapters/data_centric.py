import json
from collections import Counter
from ..contracts import Candidate, require, digest, InputError, fields, artifact_role
from ..artifacts import text_bytes, artifact_ref

def preserved_digest(value):
    """Existing preservation encoding, distinct from raw artifact bytes."""
    return digest((json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':'))+'\n').encode('utf-8'))

def ordinal_memberships(side, trials, source_bytes, emitted):
    fields(side, {'schema': str, 'rows': list, 'node_axis_sha256': str, 'graph_sha256': str, 'native_row_source': dict}, 'INVALID_SOURCE_SIDECAR')
    fields(trials, {'schema': str, 'axis': list, 'node_axis_sha256': str, 'graph_sha256': str, 'source': dict, 'trials': list}, 'INVALID_TRIAL_SIDECAR')
    fields(side['native_row_source'], {'sha256': str}, 'INVALID_SOURCE_SIDECAR')
    fields(trials['source'], {'sha256': str}, 'INVALID_TRIAL_SIDECAR')
    require('selected_trial_index' in side and 'selected_partition_sha256' in side and 'selected_trial_index' in trials, 'INVALID_SIDECAR_SELECTION')
    for row in side['rows']:
        fields(row, {'node_id': int, 'native_row_ordinal': int, 'display_name': str, 'source_row_text': str, 'source_row_sha256': str, 'source_row_identity': dict}, 'INVALID_SIDECAR_ROW')
        require(type(row['node_id']) is int and row['node_id'] >= 0 and type(row['native_row_ordinal']) is int and 'selected_source_group_id' in row, 'INVALID_SIDECAR_ROW')
        require(row['selected_source_group_id'] is None or (type(row['selected_source_group_id']) is int and row['selected_source_group_id'] >= 0), 'INVALID_SIDECAR_GROUP')
    require(side.get('schema')=='selected-source-assignment-v1' and trials.get('schema')=='louvain-trial-partitions-v1','UNSUPPORTED_SOURCE_SIDECAR')
    axis=[{k:v for k,v in row.items() if k!='selected_source_group_id'} for row in side['rows']]
    require(axis==trials['axis'] and preserved_digest(axis)==side['node_axis_sha256']==trials['node_axis_sha256'],'SIDECAR_AXIS_MISMATCH')
    require(side['graph_sha256']==trials['graph_sha256'],'SIDECAR_GRAPH_IDENTITY_MISMATCH')
    require(digest(source_bytes)==side['native_row_source']['sha256']==trials['source']['sha256'],'SIDECAR_SOURCE_DIGEST_MISMATCH')
    source_lines=text_bytes(source_bytes).splitlines(keepends=True)
    require(len(source_lines)==len(axis) and len({r['node_id'] for r in axis})==len(axis),'SIDECAR_ROW_DOMAIN_MISMATCH')
    selected=side['selected_trial_index'];require(selected==trials['selected_trial_index'],'SIDECAR_SELECTION_MISMATCH')
    partition={}
    if selected is None:require(side['selected_partition_sha256'] is None,'SIDECAR_SELECTION_MISMATCH')
    else:
        require(type(selected) is int and 0<=selected<len(trials['trials']),'SIDECAR_SELECTION_MISMATCH')
        fields(trials['trials'][selected], {'partition': list}, 'INVALID_TRIAL_PARTITION')
        pairs=trials['trials'][selected]['partition']
        require(all(isinstance(p, list) and len(p) == 2 and all(type(v) is int and v >= 0 for v in p) for p in pairs), 'INVALID_TRIAL_PARTITION')
        require(preserved_digest(pairs)==side['selected_partition_sha256'] and len(dict(pairs))==len(pairs),'SIDECAR_PARTITION_MISMATCH')
        partition=dict(pairs)
        require(set(partition)=={r['node_id'] for r in axis},'SIDECAR_PARTITION_DOMAIN_MISMATCH')
    result=[]
    for i,row in enumerate(side['rows']):
        require(row['native_row_ordinal']==i and row['source_row_identity']=={'file_sha256':digest(source_bytes),'row_ordinal':i},'SIDECAR_ROW_IDENTITY_MISMATCH')
        require(row['source_row_text']==source_lines[i] and preserved_digest(row['source_row_text'])==row['source_row_sha256'],'SIDECAR_ROW_TEXT_MISMATCH')
        require(row['selected_source_group_id']==partition.get(row['node_id']),'SIDECAR_GROUP_MISMATCH')
        result.append((row['display_name'],None if row['selected_source_group_id'] is None else str(row['selected_source_group_id']),i))
    require(Counter((k,s) for k,s,_ in result if s is not None)==Counter((k,s) for k,s,_ in emitted),'SIDECAR_OUTPUT_MISMATCH')
    return result

def read(run, store):
    a = run["artifacts"]; text = text_bytes(store.read(a["assignment"]))
    members = []; label = None; declared = set()
    for line in text.splitlines():
        if not line.strip(): continue
        if line.startswith("cluster:"):
            label = line.split(":", 1)[1].strip(); require(label.isdigit(), "INVALID_DATA_CENTRIC_CLUSTER")
            require(label not in declared, 'DUPLICATE_NATIVE_GROUP', label); declared.add(label)
        else:
            require(label is not None, "DATA_CENTRIC_MEMBER_WITHOUT_CLUSTER")
            members.append((line.strip(), label, None))
    if a.get("axis"): store.json(a["axis"])
    stages=[]
    if a.get('table_axis'):
        try:
            table_axis=store.json(a['table_axis'])
            table_rows=table_axis if isinstance(table_axis,list) else table_axis.get('rows') if isinstance(table_axis, dict) else None
            require(isinstance(table_rows, list), 'INVALID_TABLE_AXIS')
            run['_native_auxiliary']={'table_axis_artifact':a['table_axis'],'table_row_count':len(table_rows),'stages':stages}
        except InputError as exc: run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='TABLE_AXIS'))
    stage_refs = a.get('table_stages', [])
    if not isinstance(stage_refs, list):
        run.setdefault('_auxiliary_findings', []).append(dict(InputError('INVALID_TABLE_STAGE_REFS').record(), scope='TABLE_STAGE')); stage_refs = []
    for ref in stage_refs:
        try:
            member = artifact_ref(ref).get('member') or ''
            stages.append({'unit':'TABLE' if '/table-stage/' in member else 'TABLE_SOURCE_CONSTRAINT_SEEDS','artifact':ref,'native_text':text_bytes(store.read(ref)),'role':'AUXILIARY_NATIVE_STAGE'})
        except InputError as exc: run.setdefault('_auxiliary_findings', []).append(dict(exc.record(), scope='TABLE_STAGE', artifact=ref))
    if any(role in a for role in ('selected_source_assignment', 'louvain_trials', 'native_row_source')):
        side = store.json(artifact_role(a, 'selected_source_assignment'))
        fields(side, {'native_row_source': dict}, 'INVALID_SOURCE_SIDECAR')
        fields(side['native_row_source'], {'sha256': str}, 'INVALID_SOURCE_SIDECAR')
        trials=store.json(artifact_role(a, 'louvain_trials'))
        source_ref=dict(artifact_ref(artifact_role(a, 'native_row_source')))
        require(source_ref.get('sha256', source_ref.get('expected_sha256')) in (None, side['native_row_source']['sha256']), 'CONTRADICTORY_EXPECTED_DIGEST')
        source_ref['sha256'] = side['native_row_source']['sha256']
        members=ordinal_memberships(side,trials,store.read(source_ref),members)
    return [Candidate("selected-source", members, metadata={"projection": "fixed_code_projection_v1", "table_stage_separate": True})]
