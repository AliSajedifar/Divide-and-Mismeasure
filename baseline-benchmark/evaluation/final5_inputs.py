"""Immutable JSON records and verified reads."""
from pathlib import Path
from common.io import write_json
from .final_io import read, lines
from .final_vendor.contracts import require


def put(path, value):
    path = Path(path)
    if path.exists():
        require(read(path) == value, 'FINAL5_IMMUTABLE_COLLISION', str(path))
    else:
        write_json(path, value)


def bound_read(b, spec):
    return read(b.verify(spec))


def axis_rows(b, cell):
    candidates=[r for r in cell['input_artifacts'] if r['path'].endswith(('unit-map.jsonl','entity-order-manifest.json'))]
    require(len(candidates)==1,'FINAL_AXIS_NOT_UNIQUE',cell['cell_id'])
    ref=candidates[0];path=b.verify(ref)
    raw=lines(path) if path.suffix=='.jsonl' else read(path)
    if isinstance(raw,dict):
        if 'entries' in raw: raw=raw['entries']
        else:
            d=raw.get('data',raw)
            if 'aliases' in d:
                raw=[dict(id=u,alias=a) for u,a in d['aliases'].items()]
            else: raise ValueError('unsupported final axis '+str(path))
    rows=[]
    for r in raw:
        u=r.get('canonical_id',r.get('id',r.get('unit_id',r.get('file_id'))))
        rows.append(dict(r,id=u,alias=r.get('native_alias',r.get('alias',u))))
    require(len({r['id'] for r in rows})==len(rows),'DUPLICATE_FINAL_AXIS')
    return rows,ref
