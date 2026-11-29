"""One-subject successor intake and complete context-key dependency comparison."""
import argparse
import base64
import hashlib
import json
import sqlite3
import time
from functools import lru_cache
from pathlib import Path

import ijson

from ..core.serialization import canonical_json_bytes, write_json
from .contracts import require
from .intake import RawIndex, UniqueMap, binding, read, snapshot
from .produce import write_package
from .projection import Projection
from .publication import PublicationSession, environment_record, implementation_identity, seal
from .verify import Expected


def validate_key(row, context):
    ingredients = {k: str(v['id'] if isinstance(v, dict) else v) for k, v in row['key']['ingredients'].items()}
    kind = row['key']['kind']
    semantic = f'go-id-v1|kind={len(kind.encode())}:{kind}' + ''.join(f'|{k}={len(v.encode())}:{v}' for k,v in sorted(ingredients.items()))
    require(ingredients['context'] == context and semantic == row['semantic_key'], 'old semantic key/context')
    require(row['id'] == kind + ':' + hashlib.sha256(('identity-scheme=go-id-v1\n'+semantic).encode()).hexdigest(), 'old native identity')


def signatures(get, identifiers, context):
    active=set()
    @lru_cache(maxsize=None)
    def signature(identifier):
        require(identifier not in active, 'cyclic semantic identity')
        active.add(identifier)
        row=get(identifier); validate_key(row,context)
        ingredients={}
        for key,value in row['key']['ingredients'].items():
            if key=='context': ingredients[key]='<BOUND_CONTEXT>'
            elif isinstance(value,dict):
                require(set(value)=={'id'}, 'unknown identity reference shape')
                ingredients[key]={'anchor':signature(value['id'])}
            else: ingredients[key]=value
        result=hashlib.sha256(canonical_json_bytes({'kind':row['key']['kind'],'ingredients':ingredients})).hexdigest()
        active.remove(identifier)
        return result
    mapping={i:signature(i) for i in identifiers}
    require(len(set(mapping.values()))==len(mapping), 'ambiguous semantic correspondence')
    return mapping


def remap_record(value, ids, context, key=''):
    if isinstance(value,dict):
        return {k:remap_record(v,ids,context,k) for k,v in value.items() if k not in {'semantic_key','pointer'}}
    if isinstance(value,list): return [remap_record(x,ids,context,key) for x in value]
    if isinstance(value,str) and key=='id': return ids.get(value,value)
    if key=='context' and value==context: return '<BOUND_CONTEXT>'
    return value


def compare(old_entry, raw, work, resumed_old=None):
    start=time.perf_counter(); olddir=Path(old_entry['path'])
    oldfiles={n:binding(olddir/n) for n in old_entry['members']}
    require(oldfiles=={n:{k:r[k] for k in ('bytes','sha256')} for n,r in old_entry['members'].items()}, 'old input hashes')
    dbpath=work/'old-comparison.sqlite'
    require((not dbpath.exists()) if resumed_old is None else binding(dbpath)==resumed_old, 'old comparison recovery binding')
    db=sqlite3.connect(dbpath)
    if resumed_old is None:
        db.executescript('CREATE TABLE records(id TEXT PRIMARY KEY, ordinal INTEGER UNIQUE, raw TEXT); CREATE TABLE sources(id TEXT PRIMARY KEY, bytes BLOB);')
        with (olddir/'native.json').open('rb') as f:
            for ordinal,row in enumerate(ijson.items(f,'records.item',map_type=UniqueMap)):
                data=row['data']
                if row['family']=='file' and 'content_base64' in data:
                    source=base64.b64decode(data.pop('content_base64'),validate=True)
                    require(len(source)==data['byte_length'] and hashlib.sha256(source).hexdigest()==data['sha256'],'old source bytes')
                    db.execute('INSERT INTO sources VALUES(?,?)',(row['id'],source))
                db.execute('INSERT INTO records VALUES(?,?,?)',(row['id'],ordinal,json.dumps(row,separators=(',',':'),ensure_ascii=False)))
        db.commit()
    def oldget(i):
        found=db.execute('SELECT raw FROM records WHERE id=?',(i,)).fetchone()
        require(found is not None,'old dangling key reference')
        return json.loads(found[0])
    oldctx=oldfiles['input.json']['sha256'];newctx=raw.inputs['input.json']['sha256']
    oldsig=signatures(oldget,[r[0] for r in db.execute('SELECT id FROM records ORDER BY ordinal')],oldctx)
    newsig=signatures(raw.get,[r[0] for r in raw.db.execute('SELECT id FROM records ORDER BY ordinal')],newctx)
    reverse={s:i for i,s in newsig.items()}
    require(set(oldsig.values())==set(reverse),'added/deleted/changed native semantic anchors')
    mapping={i:reverse[s] for i,s in oldsig.items()}
    differences=[];order=[];sources=0;counts={}
    for oldid,ordinal,encoded in db.execute('SELECT id,ordinal,raw FROM records ORDER BY ordinal'):
        old=json.loads(encoded);new=raw.get(mapping[oldid]);order.append({'old_id':oldid,'old_ordinal':ordinal,'new_id':new['id'],'new_pointer':new['pointer']})
        a=remap_record(old,mapping,oldctx);b=remap_record(new,{},newctx)
        if a!=b: differences.append({'old_pointer':f'/records/{ordinal}','new_pointer':new['pointer'],'old_normalized':a,'new_normalized':b})
        counts[old['family']]=counts.get(old['family'],0)+1
    for oldid,source in db.execute('SELECT id,bytes FROM sources'):
        require(bytes(source)==raw.source(mapping[oldid]),'changed original source bytes')
        sources+=1
    oldinput=read(olddir/'input.json');newinput=json.loads(json.dumps(raw.input))
    oldrevision=oldinput['extractor'].pop('revision');newrevision=newinput['extractor'].pop('revision')
    require(oldinput==newinput,'changed nonrevision input dependency')
    with (olddir/'native.json').open('rb') as f: oldanalysis=next(ijson.items(f,'analysis'))
    analysis_differences={k:{'old':oldanalysis.get(k),'new':raw.analysis.get(k)} for k in oldanalysis.keys()|raw.analysis.keys() if oldanalysis.get(k)!=raw.analysis.get(k)}
    result={'subject':work.name,'old_directory':str(olddir),'old_members':oldfiles,'new_directory':str(raw.directory),'new_members':raw.inputs,'old_revision':oldrevision,'new_revision':newrevision,'analysis_differences':analysis_differences,'record_counts':counts,'bijection_count':len(mapping),'exact_source_count':sources,'record_difference_count':len(differences),'differences':differences,'ordered_array_policy':'All nested arrays compared in original order. Only top record identity order represented by explicit old/new ordinal map. No hash/string substitution.','normalization':'Context ingredient only; referenced semantic identities resolved recursively and bijectively. Original semantic keys/hash IDs checked before omission from comparison representation.','seconds':time.perf_counter()-start,'status':'EQUAL_DEPENDENCIES_MODULO_CONTEXT_IDENTITIES' if not differences else 'CHANGED_OR_UNRESOLVED_DEPENDENCIES'}
    write_json(work/'dependency-comparison.json',result);write_json(work/'identity-correspondence.json',order)
    db.close()
    require(set(analysis_differences)<={'input_sha256','facts_sha256','assembler_revision'},'changed analysis dependency')
    require(oldanalysis['assembler_revision']=='7e7e109f66d9437625d7d1d58e2169b5f5b3bd56dd68162169aab1f351ec09bd' and raw.analysis['assembler_revision']=='9df72d19a0a0562049f732295e1bc451c1556623c34003548c37640dd55d141f','unrecognized assembler transition')
    require(not differences,'native values/order changed; inspect exact comparison before production')
    return mapping


def main(argv):
    parser=argparse.ArgumentParser();parser.add_argument('--subject-record',type=Path,required=True);parser.add_argument('--validator',type=Path,required=True);parser.add_argument('--root',type=Path,required=True);parser.add_argument('--resume-intake-json',type=Path)
    args=parser.parse_args(argv);row=read(args.subject_record);subject=row['subject'];work=args.root/'subjects'/subject
    require(not work.exists() or args.resume_intake_json is not None,'subject operation already started; recover explicitly')
    work.mkdir(parents=True,exist_ok=True);validator=read(args.validator)
    entry={'subject':subject,'native_directory_absolute':row['new_locally_read_selection']['path'],'files':{n:{k:r[k] for k in ('bytes','sha256')} for n,r in row['new_locally_read_selection']['members'].items()}}
    resumed=read(args.resume_intake_json) if args.resume_intake_json else None
    start=time.perf_counter();directory=snapshot(entry,work,validator,accepted_early_execution=resumed['native_validation_sha256'] if resumed else None)
    if resumed:
        require(binding(work/'neutral-index.sqlite')==resumed['neutral_index'],'new index recovery binding')
        raw=object.__new__(RawIndex);raw.directory=directory;raw.database=work/'neutral-index.sqlite'
        raw.inputs={n:binding(directory/n) for n in entry['files']};raw.input=read(directory/'input.json');raw.complete=read(directory/'complete.json');raw.validation=read(directory/'validation.json')
        with (directory/'native.json').open('rb') as f:raw.analysis=next(ijson.items(f,'analysis'))
        raw.db=sqlite3.connect(raw.database.as_uri()+'?mode=ro&immutable=1',uri=True)
        raw.universe=raw.audit_universe()
    else:
        write_json(work/'intake-timing.json',{'seconds':time.perf_counter()-start})
        raw=RawIndex(directory,work/'neutral-index.sqlite')
    try:
        compare(row['old_adapter_input'],raw,work,resumed['old_index'] if resumed else None)
        write_json(work/'exported-universe.json',raw.universe)
        producer=implementation_identity(validator,environment_record());write_json(work/'producer.json',producer)
        projection=Projection(raw);expected=Expected(raw);publisher=PublicationSession(expected,producer,subject)
        for method in ('rldec','mo2om','msextractor','hierdec','magnet','monoembed'):
            start=time.perf_counter();stage=work/'staging'/method;write_package(projection,method,subject,stage,producer);seal(stage)
            cell=publisher.publish(stage,args.root/'outputs'/method/subject/producer['sha256'][:16],method,work/(method+'-observation.json'))
            cell['successor_seconds']=time.perf_counter()-start;write_json(work/(method+'-checkpoint.json'),cell)
            print('PUBLISHED',subject,method,cell['terminal'],flush=True)
    finally:raw.close()
    return 0
