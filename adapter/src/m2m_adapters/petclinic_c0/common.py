"""Byte custody and source-coordinate primitives; no feature selection here."""
from __future__ import annotations

import base64
import hashlib
import json
import stat
from pathlib import Path

METHODS = ('rldec', 'mo2om', 'msextractor', 'hierdec', 'magnet', 'data-centric', 'monoembed')
CONDITION = 'PETCLINIC_C0_ADMITTED_SOURCE_FEATURES_V1'
DISTRIBUTION = 'c0-v1.0.0-r1-public4'
COMMIT = '326f164e65c97326537fb4b9832bf7f446c1bd00'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    d = {}
    for k, v in pairs:
        require(k not in d, 'duplicate JSON key: ' + k)
        d[k] = v
    return d


def read(path):
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(canonical(obj) + b'\n')


def binding(path):
    p = Path(path)
    require(p.is_file() and not p.is_symlink() and not (getattr(p.stat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), 'not an ordinary file: ' + str(p))
    data = p.read_bytes()
    return {'bytes': len(data), 'sha256': sha(data)}


def authenticate(path, expected):
    actual = binding(path)
    require(actual['sha256'] == expected['sha256'], 'SHA mismatch: ' + str(path))
    size = expected.get('bytes', expected.get('byte_length'))
    if size is not None:
        require(actual['bytes'] == size, 'length mismatch: ' + str(path))
    return actual


def copy_file(source, target, ledger, expected=None):
    source, target = Path(source), Path(target)
    actual = authenticate(source, expected) if expected else binding(source)
    payload = source.read_bytes()
    require({'bytes': len(payload), 'sha256': sha(payload)} == actual, 'source changed during copy')
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        require(binding(target) == actual, 'immutable destination conflict: ' + str(target))
    else:
        with target.open('xb') as out:
            out.write(payload)
    require(binding(target) == actual, 'copy readback mismatch')
    ledger.append({'source': str(source), 'destination': str(target), **actual, 'readback': 'PASS'})


def keyed(rows, field='id'):
    result = {r[field]: r for r in rows}
    require(len(result) == len(rows), 'duplicate identity: ' + field)
    return result


def span_pair(span):
    if isinstance(span, list):
        return tuple(span)
    if 'start' in span:
        return span['start'], span['end']
    return span['start_original_byte'], span['end_original_byte']


def unbase(value):
    return base64.b64decode(value, validate=True)


def slice_segments(chunks, extent):
    """Intersect original-coordinate chunks with an extent; never bridge a gap."""
    a, b = span_pair(extent)
    require(0 <= a <= b, 'invalid extent')
    out = []
    for c in chunks:
        s, e = max(a, c['start']), min(b, c['end'])
        if s < e:
            raw = c['bytes'][s-c['start']:e-c['start']]
            raw.decode('utf-8')
            out.append({'start': s, 'end': e, 'bytes': raw})
    return out


def segment_records(chunks):
    return [{'start': c['start'], 'end': c['end'], 'sha256': sha(c['bytes'])} for c in chunks]
