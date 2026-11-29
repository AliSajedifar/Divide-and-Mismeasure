import re
from ..contracts import Candidate, require, InputError, fields

def read(run, store):
    data = store.json(run["artifacts"]["assignment"])
    require(isinstance(data, dict) and all(re.fullmatch(r"partition_-?\d+", key) and isinstance(v, list) and all(isinstance(n, str) for n in v) for key, v in data.items()), "INVALID_RLDEC_FORMAT")
    if run["artifacts"].get("axis"): store.json(run["artifacts"]["axis"])
    issues = []; config = None; members = []
    if any(int(key.split('_')[1]) < 0 for key in data):
        try:
            require(run['artifacts'].get('native_config') is not None, 'RLDEC_OUTLIER_SEMANTICS_NOT_AVAILABLE', status='UNAVAILABLE')
            config = store.json(run['artifacts']['native_config'])
            fields(config, {'atoms': list, 'consider_outliers': bool}, 'INVALID_RLDEC_CONFIG')
            require(type(config['consider_outliers']) is bool and set(config['atoms']) == {n for names in data.values() for n in names}, 'RLDEC_CONFIG_AXIS_MISMATCH')
        except InputError as exc: issues.append(exc.record())
    for key, names in data.items():
        label = int(key.split('_')[1])
        if label < 0:
            if label != -1 or (config and config.get('consider_outliers') is False):
                issues.append(InputError('INVALID_RLDEC_NEGATIVE_LABEL', key).record())
            if issues: continue
            service = None
        else: service = key
        members.extend((name, service, None) for name in names)
    return [Candidate('final-production', members, issues=issues, metadata={'selection_policy': 'SAVED_FINAL_PRODUCTION_EPISODE', 'search_states_promoted': False, 'declared_slots': list(data), 'consider_outliers': config.get('consider_outliers') if config else None, 'native_negative_rows': {k: v for k, v in data.items() if int(k.split('_')[1]) < 0}})]
