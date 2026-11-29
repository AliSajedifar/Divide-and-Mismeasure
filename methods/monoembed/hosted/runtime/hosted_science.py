"""Real scientific backend, imported only inside the explicit hosted Execute action."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import warnings
import inspect
import importlib.metadata as metadata
import shutil
from contracts import *
from hosted_control import NUMERIC,hosted_only

class Backend:
    def __init__(self,root,drive,plan):
        self.root=Path(root);self.drive=Path(drive);self.plan=plan;self.model=None;self.placement=None
        self.secret=None;self.runtime_cache={}
    def runtime(self,encoding=False):
        hosted_only()
        if encoding in self.runtime_cache:return self.runtime_cache[encoding]
        if platform.python_version()!='3.11.11':raise RuntimeError('Required managed Python 3.11.11 is not active')
        actual={k:metadata.version(k) for k in NUMERIC}
        if actual!=NUMERIC:raise RuntimeError('Pinned numerical runtime mismatch')
        from sklearn.cluster import AffinityPropagation
        from sklearn.preprocessing import scale
        from threadpoolctl import threadpool_info
        sources=[dict(object=x.__module__+'.'+x.__name__,**ref(inspect.getsourcefile(x))) for x in [AffinityPropagation,scale]]
        # nvidia-smi is observational; AP remains the original sklearn CPU implementation.
        gpu=subprocess.check_output(['nvidia-smi','--query-gpu=name,memory.total,memory.free','--format=csv,noheader,nounits'],text=True).strip()
        if len(gpu.splitlines())!=1 or 'L4' not in gpu.split(',')[0]:raise RuntimeError('This condition requires one NVIDIA L4; no device substitution')
        mem={}
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.split(':')[0] in ['MemTotal','MemAvailable']:mem[line.split(':')[0]]=int(line.split()[1])*1024
        value=dict(python=platform.python_version(),packages=actual,numerical_sources=sources,
            condition_source_id=self.plan['runtime_source_id'],gpu=gpu,host_memory=mem,
            disk_free=shutil.disk_usage(self.root).free,threads=threadpool_info(),
            thread_env={k:os.environ.get(k) for k in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']},encoding=encoding)
        if any(value['thread_env'][k]!='1' for k in value['thread_env']):raise RuntimeError('Frozen numerical thread policy requires 1')
        if encoding:
            expected=read(self.root/'environment-pins.json')['packages']
            actual_encoder={k:metadata.version(k) for k in expected}
            if actual_encoder!=expected:raise RuntimeError('Pinned encoder runtime mismatch')
            import torch
            if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():raise RuntimeError('CUDA BF16 unavailable')
            if torch.cuda.mem_get_info()[0]<=3*1024**3 or mem.get('MemAvailable',0)<=4*1024**3:
                raise RuntimeError('Insufficient free memory for the unchanged BF16 dispatch reserve; release other work, no recipe fallback')
            # Retain exact source closure used for generation, including tokenizer/PEFT/dispatch.
            from llm2vec import LLM2Vec
            from llm2vec.models import LlamaBiModel
            from peft.tuners.lora.layer import Linear
            from accelerate import load_checkpoint_and_dispatch
            from transformers import PreTrainedTokenizerFast
            value.update(encoder_packages=actual_encoder,torch_cuda=torch.version.cuda,
                encoder_sources=[dict(object=x.__module__+'.'+x.__name__,**ref(inspect.getsourcefile(x)))
                    for x in [LLM2Vec,LlamaBiModel,Linear,load_checkpoint_and_dispatch,PreTrainedTokenizerFast]],dtype='bfloat16')
        self.runtime_cache[encoding]=value
        return value
    def validate_raw(self,path,cell):
        hosted_only()
        import numpy as np
        import pandas as pd
        frame=pd.read_parquet(path);axis=read(verify(cell['axis'],self.root))
        if frame.shape!=(cell['rows'],4096) or frame.index.tolist()!=[r['native_key'] for r in axis]:raise ValueError('Raw population/axis mismatch')
        if frame.columns.tolist()!=[f'f{i}' for i in range(4096)] or {str(t) for t in frame.dtypes}!={'float32'} or not np.isfinite(frame.values).all():raise ValueError('Raw dtype/columns/nonfinite mismatch')
        return frame
    def fit(self,path,cell,parameters):
        """Same native scale(axis=0) then sklearn AP; fresh read and estimator for every repeat."""
        hosted_only()
        from sklearn.preprocessing import scale
        from sklearn.cluster import AffinityPropagation
        from sklearn.exceptions import ConvergenceWarning
        frame=self.validate_raw(path,cell);start=time.perf_counter()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            values=scale(frame.to_numpy(copy=True),axis=0)
            estimator=AffinityPropagation(**parameters)
            labels=estimator.fit_predict(values)
        centers=getattr(estimator,'cluster_centers_indices_',None)
        return dict(labels=[int(v) for v in labels],centers=[int(v) for v in centers] if centers is not None else [],
            n_iter=int(estimator.n_iter_),seconds=time.perf_counter()-start,
            warnings=[dict(category=x.category.__name__,message=str(x.message)) for x in caught],
            nonconverged=any(issubclass(x.category,ConvergenceWarning) for x in caught),
            parameters=parameters,scaling='sklearn.preprocessing.scale(axis=0); complete final raw population; fresh copy per fit')
    def assets(self):
        from huggingface_hub import hf_hub_download,try_to_load_from_cache
        cache=self.drive/'model-cache';records=[]
        for expected in read(self.root/'asset-pins.json')['files']:
            path=try_to_load_from_cache(expected['repo_id'],expected['filename'],revision=expected['revision'],cache_dir=cache)
            if not isinstance(path,str) or not Path(path).is_file():
                if self.secret is None:self.secret=sys.stdin.readline().strip()
                try:
                    path=hf_hub_download(expected['repo_id'],expected['filename'],revision=expected['revision'],cache_dir=cache,
                        token=self.secret or False)
                except Exception:
                    raise RuntimeError('Pinned asset unavailable: '+expected['repo_id']+'@'+expected['revision']+'/'+expected['filename']+
                        '; grant gated model access and enable Colab HF_TOKEN secret or supply the verified cache. Token omitted from error.') from None
            verify(dict(expected,path=str(path)));records.append(dict(expected,path=str(path)))
        self.secret=None
        return dict(complete=True,files=records)
    def load_encoder(self):
        if self.model is not None:return self.model
        from low_memory import compose_checkpoint,load_dispatched,DispatchedLLM2Vec
        # Derived cache and offload are separate from raw artifacts; original loader uses bounded BF16 dispatch.
        inventory=self.assets();self.emit=lambda stage,**details:None
        need=sum(x['bytes'] for x in inventory['files'] if x['model']=='base')
        if shutil.disk_usage(self.root).free<2*need+2*1024**3:
            raise RuntimeError('Insufficient local disk for BF16 derived checkpoint and offload; base cache remains available to this runtime')
        cache,base,mntp,adapter,composition=compose_checkpoint(self.root,inventory,self.emit)
        native,tokenizer,config,placement=load_dispatched(cache,base,mntp,adapter,self.root/'offload',self.emit)
        if not placement['bidirectional'] or placement['unmerged_340K_modules']!=224:raise RuntimeError('Native adapter composition mismatch')
        self.model=DispatchedLLM2Vec(native,tokenizer,**config);self.placement=placement
        write(self.drive/'model-cache'/'composition-evidence.json',dict(composition=composition,placement=placement,assets=inventory))
        return self.model
    def produce(self,cell,jobdir,runtime):
        hosted_only();job=cell['representation']
        import numpy as np
        import pandas as pd
        rows=read(verify(cell['documents'],self.root));names=[r['native_key'] for r in rows]
        out=Path(jobdir)/'raw.pq';encode=Path(jobdir)/'encode';encode.mkdir(parents=True,exist_ok=True)
        recipe=dict(job_id=job['job_id'],producer=job['producer'],runtime=runtime,
            instruction=read(self.root/'pins.json')['inference']['instruction'])
        # Stable runtime binding excludes session-dependent free resources and local source locations.
        stable={k:runtime[k] for k in ['python','packages','condition_source_id','encoder_packages','torch_cuda','dtype'] if k in runtime}
        stable['source_hashes']=[dict(object=r['object'],sha256=r['sha256']) for r in runtime.get('encoder_sources',[])]
        stable['gpu_name']=runtime['gpu'].split(',')[0]
        recipe['runtime']=stable
        self.restore_rows(jobdir,recipe)
        rowfiles=[encode/'rows'/f'{i:02d}.json' for i in range(len(rows))]
        existing=[read(p) for p in rowfiles if p.is_file()]
        for r in existing:
            if r['identity']!=recipe or r['native_key']!=names[r['ordinal']]:raise ValueError('Encoding resume runtime/input mismatch; existing rows preserved')
            if sha(encode/'rows'/f"{r['ordinal']:02d}.npy")!=r['sha256']:raise ValueError('Changed durable row')
        if job['mode']=='DERIVE_ADMITTED_RAW':
            admission=job.get('derivation_admission')
            if not admission or admission.get('admitted') is not True:raise ValueError('No exact admitted derivation contract')
            source=verify(job['source_raw'],self.root);frame=pd.read_parquet(source)
            values=frame.iloc[admission['ordinals']].to_numpy(copy=True)
        elif len(existing)==len(rows):
            values=np.concatenate([np.load(p.with_suffix('.npy'),allow_pickle=False) for p in rowfiles])
        else:
            model=self.load_encoder()
            def event(stage,**details):
                if stage=='row_complete' and details.get('completed',0)%10==0:self.snapshot_rows(jobdir)
            model.configure_evidence(encode,names,recipe,event)
            write(encode/'inference-identity.json',dict(identity=recipe,placement=self.placement))
            values=model.encode([[recipe['instruction'],r['content'],0] for r in rows],batch_size=1,convert_to_numpy=True)
            self.snapshot_rows(jobdir)
        if values.shape!=(len(names),4096) or str(values.dtype)!='float32' or not np.isfinite(values).all():raise ValueError('Encoder output shape/dtype/nonfinite')
        tmp=out.with_suffix('.pq.partial');pd.DataFrame(values,index=names,columns=[f'f{i}' for i in range(4096)]).to_parquet(tmp)
        tmp.replace(out);self.validate_raw(out,cell)
        return out
    def restore_rows(self,jobdir,recipe):
        """Restore missing/damaged checkpoint files only from an authenticated committed generation."""
        base=Path(jobdir);pointer=read(base/'row-generations.json',{'generations':[]});rowdir=base/'encode/rows'
        for generation in reversed(pointer['generations']):
            directory=base/'generations'/generation;manifest=read(directory/'MANIFEST.json')
            if not manifest or identity(manifest['files'])!=generation:continue
            try:
                for r in manifest['files']:verify(r,directory)
            except (ValueError,OSError):continue
            records={r['path']:r for r in manifest['files']}
            for name,r in records.items():
                if not name.endswith('.json'):continue
                record=read(directory/name)
                if record['identity']!=recipe:raise ValueError('Committed checkpoint generation has a different frozen encoding identity')
                for relative in (name,str(Path(name).with_suffix('.npy')).replace('\\','/')):
                    spec=records[relative];p=under(rowdir,relative)
                    if p.is_file() and p.stat().st_size==spec['bytes'] and sha(p)==spec['sha256']:continue
                    if p.is_file() and relative.endswith('.json') and read(p).get('identity')!=recipe:raise ValueError('Existing row identity conflict')
                    p.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(under(directory,relative),p);verify(spec,rowdir)
            return
    def snapshot_rows(self,jobdir):
        """Verified two-generation row snapshots; attempts and errors never rotate away."""
        base=Path(jobdir);rowdir=base/'encode/rows';inventory=files(rowdir);generation=identity(inventory)
        dest=base/'generations'/generation;dest.mkdir(parents=True,exist_ok=True)
        for r in inventory:
            p=under(rowdir,r['path']);q=under(dest,r['path']);q.parent.mkdir(parents=True,exist_ok=True)
            if not q.exists():shutil.copyfile(p,q)
            verify(r,dest)
        old=read(base/'row-generations.json',{'generations':[]})
        keep=([g for g in old['generations'] if g!=generation]+[generation])[-2:]
        write(dest/'MANIFEST.json',dict(files=inventory,generation=generation))
        write(base/'row-generations.json',dict(generations=keep))
        # Commit verified replacements first, then retain the last two complete generations.
        for older in (base/'generations').iterdir():
            if older.name not in keep and older.is_dir() and older.resolve().is_relative_to((base/'generations').resolve()):
                shutil.rmtree(older)
