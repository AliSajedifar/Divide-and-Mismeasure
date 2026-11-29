"""Content-bound metric details and commit-last receipts for a single writer."""
from collections import Counter
import hashlib
import json
import os
import math
import tempfile
from pathlib import Path
from common.io import digest
from .final_io import reject_constant
from .final_contract import IDS, KEYS
from .final_vendor.contracts import require

def bound_bytes(path, expected):
    """Hash the same byte buffer that the caller decodes; never use cached refs."""
    require(Path(path).is_file(), 'MISSING_METRIC_BOUND_FILE', str(path))
    raw=Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest()==expected['sha256'], 'METRIC_CACHE_HASH_MISMATCH', str(path))
    require(len(raw)==expected['bytes'], 'METRIC_CACHE_SIZE_MISMATCH', str(path))
    return raw


def receipt_path(detail):
    return Path(detail).with_suffix('.complete.json')


def unique_fields(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), 'DUPLICATE_SCORE_FIELD')
    return fields


def load_score(detail, identity, membership, published):
    detail=Path(detail); key=digest(identity); proof=None
    # Historical identities always require their pinned manifest, even if someone
    # has placed a receipt next to a legacy file. Current receipts stand alone.
    legacy=published.entries.get(key) if published is not None else None
    if legacy is not None: proof=legacy['file']
    receipt=receipt_path(detail)
    if receipt.exists():
        r=json.loads(receipt.read_bytes(), parse_constant=reject_constant)
        require(r.get('schema')=='bl-f03-score-complete-v1' and r.get('identity')==identity,
                'METRIC_RECEIPT_IDENTITY_MISMATCH')
        require(r['detail']['name']==detail.name, 'METRIC_PROOF_PATH_MISMATCH')
        if proof is not None:
            require(all(proof[k]==r['detail'][k] for k in ('bytes','sha256')), 'CONFLICTING_METRIC_PROOF')
        else: proof=dict(path=str(detail.resolve()), bytes=r['detail']['bytes'], sha256=r['detail']['sha256'])
    require(proof is not None, 'MISSING_METRIC_PROOF', str(detail))
    d=json.loads(bound_bytes(detail,proof), parse_constant=reject_constant, object_pairs_hook=unique_fields)
    require(d.get('identity')==identity, 'STALE_METRIC_CACHE')
    require(d.get('membership')==membership, 'METRIC_CACHE_MEMBERSHIP_MISMATCH')
    require(set(d['measurements'])==set(KEYS), 'METRIC_CACHE_KEYS_MISMATCH')
    groups = Counter(membership.values())
    sizes = [groups[group] for group in sorted(groups)]
    for key, row in d['measurements'].items():
        require(row['metric_id'] == IDS[key], 'METRIC_DEFINITION_MISMATCH', key)
        support = row['support']
        require(support['K'] == len(sizes) and support['size_vector'] == sizes
                and support['unit_population_count'] == len(membership), 'METRIC_SUPPORT_AXIS_MISMATCH', key)
        require(isinstance(row['evidence_flags'], list), 'METRIC_FLAGS_SHAPE', key)
        value = row['value']
        if row['status'] == 'VALUE':
            require(type(value) in (float, int) and math.isfinite(value), 'METRIC_STATUS_VALUE_MISMATCH', key)
        else:
            require(value is None and isinstance(row['status'], str) and bool(row['status']),
                    'METRIC_STATUS_VALUE_MISMATCH', key)
    return d['measurements'], proof


def atomic_json(path, data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    raw=(json.dumps(data,ensure_ascii=True,indent=2,allow_nan=False)+'\n').encode('utf-8')
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,prefix=path.name+'.',suffix='.tmp',delete=False) as f:
            temporary=Path(f.name);f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(temporary,path)
    finally:
        if temporary is not None: temporary.unlink(missing_ok=True)
    return dict(name=path.name,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())


def save_score(detail, identity, membership, measurements):
    detail=Path(detail)
    require(not detail.exists() and not receipt_path(detail).exists(), 'METRIC_OUTPUT_COLLISION')
    spec=atomic_json(detail,dict(identity=identity,membership=membership,measurements=measurements))
    atomic_json(receipt_path(detail),dict(schema='bl-f03-score-complete-v1',identity=identity,detail=spec))
    return dict(path=str(detail.resolve()),bytes=spec['bytes'],sha256=spec['sha256'])
