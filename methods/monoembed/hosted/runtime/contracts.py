"""Shared identity, durable JSON, archive and locking primitives; standard library only."""
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import zipfile
from datetime import datetime, timezone

SCHEMA='m2m-java-legacy5-v1'
METHODS=('msextractor','hierdec','mo2om','rldec','magnet','data-centric','monoembed')
def utc(): return datetime.now(timezone.utc).isoformat()
def canonical(v): return json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
def identity(v): return hashlib.sha256(canonical(v)).hexdigest()
def sha(path):
    with Path(path).open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def ref(path):
    p=Path(path);return dict(path=str(p),bytes=p.stat().st_size,sha256=sha(p))
def read(path,default=None):
    p=Path(path)
    return json.loads(p.read_text(encoding='utf-8-sig')) if p.exists() else default
def write(path,value,exclusive=False):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    raw=json.dumps(value,indent=2,ensure_ascii=False,allow_nan=False)+'\n'
    if exclusive:
        with p.open('x',encoding='utf-8',newline='\n') as f: f.write(raw);f.flush();os.fsync(f.fileno())
    else:
        t=p.with_name(p.name+'.tmp-'+str(os.getpid()))
        with t.open('w',encoding='utf-8',newline='\n') as f: f.write(raw);f.flush();os.fsync(f.fileno())
        t.replace(p)
    if read(p)!=json.loads(raw):raise RuntimeError('Durable JSON verification failed: '+str(p))
def verify(item,root=None):
    p=Path(item['path'])
    if root is not None:
        if p.is_absolute():raise ValueError('Operational payload reference is absolute')
        p=under(root,item['path'])
    if not p.is_file() or p.stat().st_size!=item['bytes'] or sha(p)!=item['sha256']:
        raise ValueError('Frozen artifact mismatch: '+str(p))
    return p
def safe_name(name):
    p=PurePosixPath(name)
    if not name or p.is_absolute() or any(x in ('..','.','') for x in name.split('/')) or '\\' in name or ':' in name:
        raise ValueError('Unsafe archive/path name: '+name)
    return name
def under(root,name):
    p=Path(root).resolve()/safe_name(name)
    if not p.resolve().is_relative_to(Path(root).resolve()):raise ValueError('Path escapes root')
    return p
def files(root,exclude=()):
    return [dict(path=p.relative_to(root).as_posix(),bytes=p.stat().st_size,sha256=sha(p))
        for p in sorted(Path(root).rglob('*')) if p.is_file() and p.relative_to(root).as_posix() not in exclude
        and '__pycache__' not in p.parts]
def archive_check(path,manifest_name='MANIFEST.json'):
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        if len(names)!=len(set(n.casefold() for n in names)):raise ValueError('Duplicate archive member')
        for i in z.infolist():
            safe_name(i.filename)
            if i.is_dir() or stat.S_ISLNK(i.external_attr>>16):raise ValueError('Non-file ZIP member')
        if z.testzip() is not None:raise ValueError('CRC failure')
        m=json.loads(z.read(manifest_name))
        records=m['files']
        if len(records)!=len({r['path'] for r in records}):raise ValueError('Duplicate manifest member')
        if set(names)!={r['path'] for r in records}|{manifest_name}:raise ValueError('Unmanifested archive member')
        for r in records:
            b=z.read(r['path'])
            if len(b)!=r['bytes'] or hashlib.sha256(b).hexdigest()!=r['sha256']:raise ValueError('Member hash mismatch')
    return m
def zip_files(path,members,metadata):
    records=[dict(path=safe_name(n),bytes=Path(p).stat().st_size,sha256=sha(p)) for n,p in sorted(members.items())]
    manifest=dict(metadata,files=records)
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    temporary=Path(path).with_suffix('.zip.partial')
    with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for n,p in sorted(members.items()):z.write(p,n)
        z.writestr('MANIFEST.json',json.dumps(manifest,indent=2)+'\n')
    archive_check(temporary)
    temporary.replace(path)
    return ref(path)
@contextlib.contextmanager
def local_lock(path):
    p=Path(path);p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('a+b') as f:
        if not p.stat().st_size:f.write(b'0');f.flush()
        f.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:yield
        finally:
            f.seek(0)
            if os.name=='nt':msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(f,fcntl.LOCK_UN)
def effective_seeds(method,r):
    if type(r) is not int or r not in range(5):raise ValueError('Repeat must be 0..4')
    return {'msextractor':{'evolution':r,'pythonhashseed':0},'hierdec':{'stochastic_stage':None},
      'mo2om':{'trainable_initialization':r,'representation':42,'sampler':42},
      'rldec':{'trainer':r,'fresh_optimizer_replay':True},
      'magnet':{'master':r,'candidate_formula':'1000*repeat_id+K','fixed_features':True},
      'data-centric':{'KMeans':77+r,'Louvain':r,'inactive_branches':'not seeded'},
      'monoembed':{'random_state':r,'fixed_raw_representation':True}}[method]
