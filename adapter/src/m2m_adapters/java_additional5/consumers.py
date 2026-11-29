"""Focused real input readers; only exact inert legacy function ASTs are loaded."""
from pathlib import Path
import hashlib
import json
from collections import Counter, defaultdict

import numpy as np

from ..petclinic_c0.common import binding, read, require
from ..petclinic_c0.consumers import load_functions
from ..core.serialization import read_adjacency_npz
from . import receivers


def check(root,method,c,e,methods):
    spec,units,docs,member,touched=receivers.package(root)
    axis=e['op_axis'] if method=='magnet' else e['axis'];require(spec['axis']==axis,'no-model intended axis')
    receipts=[];observed={}
    if method=='mo2om':
        result=receivers.load_mo2om(root)
        require(result['axis']==axis and [v['source'] for v in result['classes'].values()]==[d['content'] for d in e['docs']],'real Mo2oM complete type/source population')
        observed=dict(rows=len(result['classes']),adaptation='EXPLICIT_CANONICAL_TYPED_CALL_FRONTEND',members_read=result['members_read'])
        receipts.append(dict(path=str(Path(receivers.__file__)),**binding(receivers.__file__),functions=['load_mo2om']))
    elif method=='data-centric':
        result=receivers.load_dcp(root);require(result['axis']==axis and result['texts']==[d['content'] for d in e['docs']],'DCP actual code/document load')
        observed=dict(objects=len(result['table_ids']),relationships=len(result['relationships']),key_states=result['primary_key_states'],
                      ownerless_objects=[t for t in result['table_ids'] if all(t not in own for own in result['owned'].values())],
                      unknowns=result['unknowns'],members_read=result['members_read'])
        receipts.append(dict(path=str(Path(receivers.__file__)),**binding(receivers.__file__),functions=['load_dcp']))
    else:
        env=dict(Path=Path,json=json,hashlib=hashlib,np=np,read=read,member=member,MEMBERS=read(root/'manifest.json')['members'],Counter=Counter,defaultdict=defaultdict,ROW={'language':'java','subject':c.subject})
        worker=methods/'exp-code/seed0-first-wave-v1.3'
        receipts.append(load_functions(worker/'worker_common.py',['mapped_axis','parquet','unit_kind'],env))
        actual,_=env['mapped_axis']();require(actual==axis,'current method reader canonical axis')
        if method in ('rldec','msextractor'):
            from .package import MATRICES
            for name,key in MATRICES[method].items():
                df=env['parquet'](name);require(list(df.index)==axis and list(df.columns)==(e['terms'] if key=='T' else axis),'real Parquet pandas index metadata')
                observed[name]=dict(shape=list(df.shape),dtype=str(df.values.dtype))
        if method=='monoembed':
            receipts.append(load_functions(worker/'hosted/payload/runtime/worker.py',['selected_documents'],env));env['ROOT']=root
            texts,keys=env['selected_documents']({'language':'java','subject_id':c.subject,'source_document':str(member(spec['documents']).resolve())})
            require(texts==[d['content'] for d in e['docs']] and len(keys)==len(set(keys))==len(axis),'real manifest-driven MonoEmbed documents')
            observed=dict(rows=len(keys),content_sha256=[hashlib.sha256(t.encode()).hexdigest() for t in texts],loaded_keys=keys)
        if method=='hierdec':
            descriptor=read(member('hierdec-input.json'));require(descriptor['atoms']==axis,'HierDec atom axis')
            for modality,key in [('structural','C'),('semantic','T')]:
                a=np.load(member(descriptor[modality]),allow_pickle=False);require(read(member(modality+'/class_names.json'))==axis and np.allclose(a,e[key],rtol=1e-12,atol=1e-14),'HierDec inert numerical loader')
            observed=dict(rows=len(axis),cosine_aggregation='NOT_RUN')
        if method=='magnet':
            require(np.array_equal(read_adjacency_npz(member('adjacency.npz')),e['A']),'MAGNET actual adjacency load')
            observed=dict(rows=len(axis),readiness='ADJACENCY_AND_DOCUMENT_BOUNDARY_ONLY',features='NOT_SUPPLIED',selector='NOT_RUN_NOT_READY')
    return dict(status='PASS_NO_MODEL_INPUT_BOUNDARY',subject=c.subject,method=method,functions=receipts,observations=observed,
                members_read=sorted(touched),models=0,selectors=0,downloads=0,parser_extractions=0)
