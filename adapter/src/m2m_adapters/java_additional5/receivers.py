"""Additive method-side input receivers for the separate Java Additional5 index.

Only input decoding and the adopted Mo2oM structural frontend are implemented.
There are no imports of model code, fallback parsers, installers or selectors.
This file is copied unchanged into the delivered cohort's consumer directory.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

COHORT = 'JAVA_ADDITIONAL5_LATEST_AVAILABLE_NATIVE'


def require(value, message):
    if not value: raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text('utf-8'))


def package(root):
    root = Path(root).resolve(); m = read(root/'manifest.json'); touched = set()
    require(m['cohort'] == COHORT, 'receiver cohort')

    def member(name):
        require(name in m['members'], 'undeclared input member')
        path = (root/name).resolve(); require(path.is_relative_to(root), 'input path traversal')
        raw = path.read_bytes(); spec = m['members'][name]
        require(len(raw) == spec['bytes'] and hashlib.sha256(raw).hexdigest() == spec['sha256'], 'input bytes changed')
        touched.add(name); return path
    spec = read(member('input-contract.json'))
    require(spec['cohort'] == COHORT and spec['native_subject_id'] == m['subject'] and spec['method'] == m['method'], 'receiver subject/method')
    units = [json.loads(line) for line in member('unit-map.jsonl').read_text('utf-8').splitlines()]
    op = spec['method'] == 'magnet'; axis = [r['entity_id'] if op else r['id'] for r in units]
    require(axis == spec['axis'] and len(axis) == len(set(axis)) and [r['ordinal'] for r in units] == list(range(len(axis))), 'receiver ordinal axis')
    docs = [json.loads(line) for line in member('operation-documents.jsonl' if op else 'source-documents.jsonl').read_text('utf-8').splitlines()]
    require([r.get('entity_id',r.get('id')) for r in docs] == axis, 'receiver document identity')
    require(all(hashlib.sha256(r['content'].encode()).hexdigest() == r['content_sha256'] for r in docs), 'receiver document content hash')
    return spec, units, docs, member, touched


def parquet(member, name, rows, columns):
    import pandas as pd
    frame = pd.read_parquet(member(name))
    if '__entity__' in frame.columns: frame = frame.set_index('__entity__')
    require(list(frame.index) == rows and list(frame.columns) == columns, 'consumer Parquet index/axes')
    a = frame.values
    require(a.dtype == np.float64 and np.isfinite(a).all(), 'consumer numerical dtype')
    return frame


def load_mo2om(root):
    spec,units,docs,member,touched=package(root);axis=spec['axis']
    require(spec['frontend']=='JAVA_ADDITIONAL5_CANONICAL_TYPED_CALL_ADAPTATION_V1' and spec['structural_recipe']=='ADMITTED_TYPED_METHOD_CALL_C_V1','explicit Mo2oM adaptation required')
    classes=read(member('classes.json'));require(list(classes)==axis and [v['source'] for v in classes.values()]==[d['content'] for d in docs],'Mo2oM canonical source identity')
    values=parquet(member,'class_calls.parquet',axis,axis).values
    require((values>=0).all() and (values==np.floor(values)).all(),'Mo2oM raw count values')
    # Same input-facing normalization as the adopted canonical typed frontend.
    incoming=values.sum(axis=0);safe=incoming.copy();safe[safe==0]=np.inf
    divisor=(incoming!=0)[None,:].astype(int)+(incoming!=0)[:,None].astype(int)
    structural=np.triu(np.divide(values/safe+(values/safe).T,divisor,out=np.zeros_like(values),where=divisor!=0),1)
    return dict(classes=classes,structural=structural,axis=axis,members_read=sorted(touched),normalization='ALREADY_APPLIED_ONCE_BY_THIS_RECEIVER')


def load_dcp(root):
    spec,units,docs,member,touched=package(root);axis=spec['axis']
    data=read(member('data.json'));order=read(member('table-order.json'));schema=read(member('schema.json'))
    require(order and len(order)==len(set(order)) and set(order)==set(data),'DCP object axis')
    columns={c['id']:(tid,c['name']) for tid in order for c in data[tid]['columns']}
    require(len(columns)==sum(len(data[t]['columns']) for t in order),'DCP column identity')
    for tid in order:
        require(data[tid]['primary_key_state']!='' and all(columns[k][0]==tid for k in data[tid]['primary_key']),'DCP key state/endpoints')
    rels=read(member('relationships.json'))
    require(len({r['id'] for r in rels})==len(rels),'DCP relation identity')
    for r in rels:
        require(r['kind'] in {'SOURCE_DECLARED_PHYSICAL_FOREIGN_KEY','FRAMEWORK_DERIVED_LOGICAL_REFERENCE'},'DCP relation semantics')
        require(r['source_table'] in data and r['target_table'] in data and r['source_columns'] and len(r['source_columns'])==len(r['target_columns']),'DCP ordered relation arity')
        require(all(columns[x][0]==r['source_table'] for x in r['source_columns']) and all(columns[x][0]==r['target_table'] for x in r['target_columns']),'DCP directed endpoint ownership')
    ownership=read(member('file-ownership.json'));require([o['id'] for o in ownership]==axis,'DCP source ownership axis')
    require(all(set(o['table_ids'])<=set(order) and o['other_ownership']=='UNKNOWN' for o in ownership),'DCP ownership domain/mask')
    source=read(member('source-structure-reference.json'));require(source['axis']==axis and source['layer']=='C','DCP source graph recipe')
    calls=Counter()
    for r in source['contributions']:
        require(r['source'] in axis and r['target'] in axis and isinstance(r['count'],int) and r['count']>0,'DCP real call occurrence')
        calls[r['source'],r['target']]+=r['count']
    return dict(table_ids=order,data=data,relationships=rels,axis=axis,texts=[d['content'] for d in docs],owned={o['id']:o['table_ids'] for o in ownership},
                directed_calls=calls,unknowns=schema['unknowns'],primary_key_states={t:data[t]['primary_key_state'] for t in order},
                label_transfer='UNANIMOUS_ONLY; conflicts remain unseeded; no labels computed',members_read=sorted(touched))
