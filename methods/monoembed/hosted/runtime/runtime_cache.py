"""Pinned runtime-local model assets; durable scientific state stays on Drive."""
import os,sys,uuid,urllib.request
from pathlib import Path
from contracts import read,write,sha,verify,ref

def valid(path,spec):
    return path.is_file() and path.stat().st_size==spec['bytes'] and sha(path)==spec['sha256']

def cache_root(root):return Path(root)/'runtime-cache-v3'

def asset_path(root,spec):
    return cache_root(root)/'model-cache'/('models--'+spec['repo_id'].replace('/','--'))/'snapshots'/spec['revision']/spec['filename']

def needs_access(root):
    return any(not valid(asset_path(root,s),s) for s in read(Path(root)/'asset-pins.json')['files'])

def prepare_assets(root,secret=None):
    from huggingface_hub import hf_hub_download,try_to_load_from_cache
    root=Path(root);cache=cache_root(root)/'model-cache';records=[]
    for spec in read(root/'asset-pins.json')['files']:
        target=asset_path(root,spec)
        if not valid(target,spec):
            # Use our own local cache only; preserve corrupt entries as evidence.
            if target.exists() or target.is_symlink():
                target.rename(target.with_name(target.name+'.invalid-'+uuid.uuid4().hex))
            path=hf_hub_download(spec['repo_id'],spec['filename'],revision=spec['revision'],cache_dir=cache,
                token=secret or False,force_download=True)
            verify(dict(spec,path=str(path)))
        verify(dict(spec,path=str(target)));records.append(dict(spec,path=str(target)))
        print('PINNED_ASSET_VERIFIED',spec['model'],spec['filename'],flush=True)
    # The exact replication-package adapter is remotely hash-authenticated;
    # no model weight is included in the portable upload payload.
    for spec in read(root/'adapter-downloads.json')['files']:
        target=root/spec['path'];target.parent.mkdir(parents=True,exist_ok=True)
        if not valid(target,spec):
            if target.exists():target.rename(target.with_name(target.name+'.invalid-'+uuid.uuid4().hex))
            temporary=target.with_name(target.name+'.partial-'+uuid.uuid4().hex)
            with urllib.request.urlopen(spec['url'],timeout=120) as source,temporary.open('xb') as dest:
                while True:
                    data=source.read(4*1024**2)
                    if not data:break
                    dest.write(data)
                dest.flush();os.fsync(dest.fileno())
            verify(dict(spec,path=str(temporary)));temporary.replace(target)
        verify(dict(spec,path=str(target)))
        print('PINNED_ADAPTER_VERIFIED',target.name,flush=True)
    write(cache_root(root)/'ASSET_READBACK.json',dict(complete=True,files=records,
        adapter=[ref(root/s['path']) for s in read(root/'adapter-downloads.json')['files']]))
    return dict(complete=True,files=records)

def make_backend(root,drive,plan):
    from hosted_science import Backend
    class CachedBackend(Backend):
        def assets(self):
            if needs_access(self.root) and self.secret is None:self.secret=sys.stdin.readline().strip()
            try:return prepare_assets(self.root,self.secret)
            finally:self.secret=None
    return CachedBackend(Path(root),cache_root(root),plan)
