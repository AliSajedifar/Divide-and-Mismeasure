import re
from common.io import digest


class ContractError(ValueError):
    pass


def logical_path(path):
    if not isinstance(path, str) or not path or '\\' in path or path.startswith('/') or re.match(r'^[A-Za-z]:', path) or any(p in ('', '.', '..') for p in path.split('/')):
        raise ContractError(f'Invalid repository-relative path: {path!r}')
    return path


def integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ContractError(f'{name} must be an integer in {minimum}..{maximum}')
    return value


def validate_input(data):
    if data.get('schema_version') != 'mono2micro-baseline-input-v1':
        raise ContractError('Unsupported normalized input schema')
    unsigned = {k: v for k, v in data.items() if k != 'input_id'}
    if data.get('input_id') != digest(unsigned):
        raise ContractError('Input identity mismatch')
    ids = [e['id'] for e in data['entities']]
    if len(set(ids)) != len(ids):
        raise ContractError('Duplicate entity IDs')
    id_set = set(ids)
    if ids != sorted(ids):
        raise ContractError('Entities must be in canonical ID order')
    for e in data['entities']:
        logical_path(e['path'])
        row = e['lexical']
        if row['state'] not in ('observed_nonempty', 'observed_empty', 'partial', 'unavailable'):
            raise ContractError('Unknown lexical state')
        if row['state'] == 'unavailable':
            if row['tokens'] is not None:
                raise ContractError('Unavailable text must have tokens=null')
        else:
            if not isinstance(row['tokens'], dict) or any(not isinstance(t, str) or not t or type(c) is not int or c <= 0 for t, c in row['tokens'].items()):
                raise ContractError('Invalid identifier counts')
            if row['state'] == 'observed_empty' and row['tokens'] or row['state'] == 'observed_nonempty' and not row['tokens']:
                raise ContractError('Inconsistent lexical state')
    channel = data['calls']
    if channel['state'] not in ('available', 'partial', 'unavailable', 'invalid'):
        raise ContractError('Unknown call channel state')
    seen = set()
    for edge in channel['edges']:
        key = edge['source_id'], edge['target_id']
        if key in seen or any(x not in id_set for x in key) or type(edge['site_count']) is not int or edge['site_count'] <= 0:
            raise ContractError('Invalid call edge')
        seen.add(key)
    if channel['state'] in ('unavailable','invalid') and channel['edges']:
        raise ContractError('Unusable channel must not expose a reduced graph')
    if data['population_id'] != digest({'policy': data['population_policy'], 'entity_unit': data['entity_unit'], 'entity_ids': ids}):
        raise ContractError('Population identity mismatch')
    return data
