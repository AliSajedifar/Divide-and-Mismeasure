from collections import Counter
from common.contracts import ContractError
from common.io import digest


def canonical_memberships(ids, labels):
    if len(ids) != len(labels) or len(ids) != len(set(ids)):
        raise ContractError('Partition must cover unique U exactly')
    groups = {}
    for unit, label in zip(ids, labels):
        if label is None or type(label) not in (int, str):
            raise ContractError('Cluster label must be int or string (0 is valid)')
        groups.setdefault(label, []).append(unit)
    mapping = {label: index for index, (label, members) in enumerate(sorted(groups.items(), key=lambda pair: min(pair[1])))}
    return [{'entity_id': u, 'cluster_id': mapping[l]} for u, l in sorted(zip(ids, labels))], [{'native_label': l, 'cluster_id': n} for l, n in mapping.items()]


def make_partition(data, treatment, request_id, labels):
    assignments, mapping = canonical_memberships([e['id'] for e in data['entities']], labels)
    value = dict(schema_version='mono2micro-baseline-partition-v1', input_id=data['input_id'], population_id=data['population_id'], artifact_set_id=data['artifact_set_id'], treatment=treatment, partition_type='hard', request_id=request_id, assignments=assignments, native_label_mapping=mapping)
    value['candidate_id'] = digest(value)
    return value


def conditioning(data, partition):
    if partition.get('schema_version') not in ('mono2micro-baseline-partition-v1', 'mono2micro-comparison-candidate-v1') or partition.get('partition_type') != 'hard':
        raise ContractError('Conditioning requires a common hard partition')
    for key in ('input_id', 'population_id', 'artifact_set_id'):
        if partition.get(key) != data[key]:
            raise ContractError(f'Conditioning {key} mismatch')
    if partition.get('candidate_id') != digest({k: v for k, v in partition.items() if k != 'candidate_id'}):
        raise ContractError('Conditioning candidate digest mismatch')
    rows = partition['assignments']
    ids = [r['entity_id'] for r in rows]
    if len(ids) != len(set(ids)) or set(ids) != {e['id'] for e in data['entities']}:
        raise ContractError('Conditioning partition does not cover exact U')
    for row in rows:
        if partition['schema_version']=='mono2micro-baseline-partition-v1' and (type(row['cluster_id']) is not int or row['cluster_id'] < 0):
            raise ContractError('Invalid canonical cluster label')
        if partition['schema_version']=='mono2micro-comparison-candidate-v1' and (type(row['cluster_id']) not in (int,str) or row['cluster_id']==''):
            raise ContractError('Invalid imported cluster label')
    return sorted(Counter(r['cluster_id'] for r in rows).values(), reverse=True)
