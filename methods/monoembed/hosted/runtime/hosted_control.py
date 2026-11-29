"""Portable hosted orchestration. Imports, plan, status and export are numerical-free."""
import argparse
import contextlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
from contracts import *

NUMERIC={'numpy':'1.26.4','scipy':'1.13.1','scikit-learn':'1.5.0','pandas':'1.5.3','pyarrow':'16.1.0',
    'joblib':'1.6.0','threadpoolctl':'3.7.0','python-dateutil':'2.9.0.post0','pytz':'2026.3.post1','six':'1.17.0'}
def hosted_only():
    if not (os.environ.get('COLAB_RELEASE_TAG') or os.environ.get('COLAB_BACKEND_VERSION')):
        raise RuntimeError('Hosted Google Colab runtime required; local MonoEmbed computation is forbidden')

def run_context(plan,cell,repeat):
    context=dict(campaign=plan['campaign_id'],arm=cell['arm'],subject=cell['subject'],language=cell['language'],
        method='monoembed',condition=cell['condition'],repeat_id=repeat,cell_id=cell['cell_id'])
    return dict(context,logical_id=identity(context),effective_seeds=effective_seeds('monoembed',repeat))

def setup(root,mode='ap',runner=subprocess.run):
    """Only explicitly called by notebook setup/execute; never by status or export."""
    hosted_only();root=Path(root)
    if mode not in ('ap','encoder'):raise ValueError(mode)
    env=os.environ.copy()
    for k in ['HF_TOKEN','HUGGING_FACE_HUB_TOKEN','PYTHONPATH']:env.pop(k,None)
    env.update(PYTHONNOUSERSITE='1',HF_HUB_DISABLE_TELEMETRY='1',UV_PYTHON_INSTALL_DIR=str(root/'.managed-python'),
        UV_CACHE_DIR=str(root/'.uv-cache'),TOKENIZERS_PARALLELISM='false',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
    home=root/('.encoder' if mode=='encoder' else '.numeric');python=home/'bin/python'
    spec=dict(mode=mode,python='3.11.11',numeric=NUMERIC,
        encoder_requirements_sha256=sha(root/'requirements.txt') if mode=='encoder' else None)
    marker=home/'ready.json'
    if python.is_file() and read(marker)==spec:return python
    bootstrap=root/'.bootstrap'
    def command(args):runner([str(x) for x in args],env=env,check=True)
    if not (bootstrap/'uv').is_dir():command([sys.executable,'-m','pip','install','--disable-pip-version-check','--no-input','--target',bootstrap,'uv==0.6.17'])
    env['PYTHONPATH']=str(bootstrap)
    command([sys.executable,'-m','uv','venv','--python','3.11.11','--python-preference','only-managed','--seed',home])
    env.pop('PYTHONPATH',None)
    command([python,'-m','pip','install','--disable-pip-version-check','--no-input',*[k+'=='+v for k,v in NUMERIC.items()]])
    if mode=='encoder':
        command([python,'-m','pip','install','--disable-pip-version-check','--no-input','torch==2.3.1','--index-url','https://download.pytorch.org/whl/cu121'])
        command([python,'-m','pip','install','--disable-pip-version-check','--no-input','-r',root/'requirements.txt'])
        command([python,'-m','pip','install','--disable-pip-version-check','--no-input','--no-deps','llm2vec==0.1.8'])
    write(marker,spec);return python

@contextlib.contextmanager
def writer(state):
    """Local flock plus exclusive durable owner; never automatically steals a stale Drive claim."""
    state=Path(state);state.mkdir(parents=True,exist_ok=True)
    owner=dict(session=uuid.uuid4().hex,pid=os.getpid(),utc=utc())
    with local_lock(state/'session.lock'):
        write(state/'active-writer.json',owner,exclusive=True)
        try:yield owner
        finally:
            if read(state/'active-writer.json')==owner:
                write(state/'sessions'/f"{owner['session']}.json",dict(owner,ended=utc()))
                (state/'active-writer.json').unlink()

def validate_fit(root,cell,context,attempt,fit):
    marker=read(Path(attempt)/'ap-attempt.json')
    expected=dict(context,attempt=1,job_id=cell['representation']['job_id'],axis_sha256=cell['axis']['sha256'],
        parameters=dict(cell['ap'],random_state=context['repeat_id']))
    if not marker or any(marker.get(k)!=v for k,v in expected.items()):raise ValueError('Attempt identity mismatch')
    if fit['attempt_identity']!=identity(marker) or fit['context']!=context:raise ValueError('Fit identity mismatch')
    if fit['raw_sha256']!=marker['raw_sha256'] or fit['runtime']!=marker['runtime']:raise ValueError('Fit raw/runtime mismatch')
    if fit['parameters']!=marker['parameters']:raise ValueError('Fit parameter mismatch')
    if marker['runtime']['python']!='3.11.11' or marker['runtime']['packages']!=NUMERIC:raise ValueError('Generation runtime violates frozen numerical condition')
    if fit['runtime']['condition_source_id']!=read(Path(root)/'HOSTED_PLAN.json')['runtime_source_id']:raise ValueError('Generation code condition mismatch')
    if 'L4' not in marker['runtime']['gpu'].split(',')[0] or marker['runtime'].get('thread_env')!={k:'1' for k in ['OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS']}:raise ValueError('Saved device/thread condition mismatch')
    if len(fit['labels'])!=cell['rows'] or any(type(n) is not int for n in fit['labels']):raise ValueError('Invalid native labels')
    if any(type(n) is not int or not 0<=n<cell['rows'] for n in fit['centers']) or type(fit['n_iter']) is not int or not 0<=fit['n_iter']<=cell['ap']['max_iter']:raise ValueError('Invalid centers/iteration count')
    return marker

def finalize_fit(root,cell,context,attempt):
    fit=read(Path(attempt)/'ap-fit-complete.json')
    validate_fit(root,cell,context,attempt,fit)
    axis=read(verify(cell['axis'],root));groups={}
    for row,label in zip(axis,fit['labels']):groups.setdefault(str(label),[]).append(row['native_key'])
    result=dict(schema='m2m-hosted-native-result-v1',context=context,
        status='COMPLETED_NONCONVERGED' if fit['nonconverged'] else 'COMPLETED',
        native_assignments=[dict(ordinal=i,native_key=row['native_key'],label=fit['labels'][i]) for i,row in enumerate(axis)],
        native_groups=groups,raw_sha256=fit['raw_sha256'],axis_sha256=cell['axis']['sha256'],
        fit_sha256=sha(Path(attempt)/'ap-fit-complete.json'),external_metrics=False)
    previous=read(Path(attempt)/'native-result.json')
    if previous and previous!=result:raise ValueError('Conflicting finalization')
    if not previous:write(Path(attempt)/'native-result.json',result,exclusive=True)
    return result
