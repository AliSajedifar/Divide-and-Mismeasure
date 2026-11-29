"""Independent COPY with exact binding checks; never replace differing bytes."""
from __future__ import annotations

import hashlib
import stat
from pathlib import Path

from ..petclinic_c0.common import require


def stream_binding(path):
    path=Path(path);info=path.stat()
    require(path.is_file() and not path.is_symlink() and not (getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT),'ordinary file required')
    h=hashlib.sha256();size=0
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk);size+=len(chunk)
    return dict(bytes=size,sha256=h.hexdigest())


def copy_bound(source,destination,expected):
    source=Path(source);destination=Path(destination)
    require(stream_binding(source)==expected,'source changed after verification')
    if destination.exists():
        require(stream_binding(destination)==expected,'immutable destination conflict')
        return dict(source=str(source),destination=str(destination),**expected,action='IDENTICAL_BYTES_REUSED',readback='PASS')
    destination.parent.mkdir(parents=True,exist_ok=True)
    # Guard all existing ancestors against junction/symlink redirection.
    for parent in [destination.parent,*destination.parents]:
        require(not parent.is_symlink() and not (getattr(parent.stat(),'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT),'destination reparse point')
    h=hashlib.sha256();size=0
    with source.open('rb') as src,destination.open('xb') as dst:
        for chunk in iter(lambda:src.read(1024*1024),b''):dst.write(chunk);h.update(chunk);size+=len(chunk)
    require(dict(bytes=size,sha256=h.hexdigest())==expected,'source changed during publication; copied file must not be selected')
    require(stream_binding(destination)==expected,'publication readback mismatch')
    return dict(source=str(source),destination=str(destination),**expected,action='INDEPENDENT_COPY',readback='PASS')


def preserve(baseline,repo):
    for relative,digest in baseline['wip'].items():require(stream_binding(repo/relative)['sha256']==digest,'pre-existing WIP changed: '+relative)
    for path,digest in baseline['selectors'].items():require(stream_binding(Path(path))['sha256']==digest,'pre-existing selector changed: '+path)
    return dict(status='PASS',prior_wip_files=len(baseline['wip']),prior_selectors=baseline['selectors'])
