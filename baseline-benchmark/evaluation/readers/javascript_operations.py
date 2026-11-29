"""RC1 physical declarations from retained entities, contexts, regions and units.

EXPLICIT name_status is source spelling; ANONYMOUS/COMPUTED are not names.
No root executable signature display string is treated as typed evidence.
"""
from collections import Counter, defaultdict
from common.io import digest
from evaluation.contracts import require
from .support import operation, source_bytes


def anchors(r):
    spans=r.get('source_segments') or [r.get('span')]
    require(all(s is not None for s in spans),'JS_SOURCE_ANCHOR_MISSING')
    require(all(s['file_id']==r['file_id'] for s in spans),'JS_SOURCE_ANCHOR_FILE')
    return tuple((s['start_original_byte'],s['end_original_byte']) for s in spans)


def collapse(ops):
    """Deduplicate cross-context aliases; coincident conflicting metadata is invalid."""
    groups={}
    for op in ops:
        key=(op['file_id'],tuple(map(tuple,op['physical_anchors'])),op['owner_physical_key'])
        if key not in groups:groups[key]=op;continue
        prior=groups[key]
        require(all(prior[k]==op[k] for k in ('simple_name','origin','signature','native_kind','owner_entity_id','source_digest')),
                'CONFLICTING_JS_CONTEXT_ALIASES')
        require(not set(prior['native_context_ids'])&set(op['native_context_ids']), 'DUPLICATE_JS_DECLARATION_IN_CONTEXT')
        prior['native_operation_ids']+=op['native_operation_ids'];prior['native_context_ids']+=op['native_context_ids']
    result=[]
    for key,op in groups.items():
        op['operation_id']='physical-operation:'+digest(key)
        op['native_operation_ids'].sort();op['native_context_ids'].sort();result.append(op)
    return sorted(result,key=lambda r:r['operation_id'])


def read(cache,universe,local_root):
    native=cache.index('entities');files=cache.index('source_files')
    headers=defaultdict(dict)
    for r in cache.rows('extension_headers'): headers[r['extension']][r['key']]=r['value']
    def leaves(family,kind):
        out={}
        for r in cache.rows(family):
            if headers[r['extension']].get('payload_kind')!=kind:continue
            d=r['data'];require(d['id'] not in out or out[d['id']]==d,'JS_LEAF_CONFLICT')
            if kind=='SOURCE_SEMANTICS':require(d['file_id']==headers[r['extension']]['source_file_id'],'JS_EXTENSION_FILE')
            out[d['id']]=d
        return out
    contexts=leaves('contexts','CONTEXT_CATALOG');profiles=leaves('syntax_profiles','CONTEXT_CATALOG')
    members=leaves('memberships','CONTEXT_CATALOG');regions=leaves('regions','SOURCE_SEMANTICS');units=leaves('parse_units','SOURCE_SEMANTICS')
    member_keys={(m['file_id'],m['context_id'],r) for m in members.values() if m['inclusion_state']=='INCLUDED' for r in m['region_ids']}
    by_file=defaultdict(list);by_unit=defaultdict(list)
    for r in regions.values():by_file[r['file_id']].append(r)
    for u in units.values():by_unit[u['file_id']].append(u)
    inventories={}
    for fid in universe:
        f=files[fid];rs=by_file[fid];us=by_unit[fid];reasons=[]
        if f.get('acquisition_status')!='ACQUIRED' or f.get('decode_status')!='DECODED':reasons.append('SOURCE_UNAVAILABLE')
        # Deferred markup/style has no source-named JS declarations; deferred JS does.
        js=[r for r in rs if r['language'] in ('JAVASCRIPT','JSX')]
        if any(r['admission']!='INCLUDED' for r in js):reasons.append('DEFERRED_OR_UNAVAILABLE_JS_REGION')
        for r in js:
            for ctx in r['context_ids']:
                if (fid,ctx,r['id']) not in member_keys:continue
                covered=[u for u in us if u['context_id']==ctx and r['id'] in u['region_ids']]
                if not covered or any(u.get('coverage_complete') is not True or u.get('parse_status')!='PARSED_FULL' for u in covered):reasons.append('INCOMPLETE_JS_PARSE_UNIT')
        if not rs:reasons.append('NO_REGION_INVENTORY')
        inventories[fid]=dict(state='unknown' if reasons else 'complete',reason_codes=sorted(set(reasons)),eligible_operation_count=0,
                              basis='RC1 admitted region/context union; coverage_complete PARSED_FULL units; deferred non-JS containers separately retained')
    ops=[];raw=0;exclusions=Counter();traces=[]
    for r in native.values():
        if r['kind']!='EXECUTABLE':continue
        fid=r['file_id']
        if fid not in universe:exclusions['OUTSIDE_FIXED_FILE_POPULATION']+=1;continue
        raw+=1;ctx=r['context_id'];reg=regions[r['region_id']]
        require(ctx in contexts and contexts[ctx]['syntax_profile_id'] in profiles,'JS_CONTEXT_JOIN')
        require(reg['file_id']==fid,'JS_REGION_FILE')
        if r.get('inclusion_state')!='INCLUDED' or reg['admission']!='INCLUDED' or (fid,ctx,reg['id']) not in member_keys:
            exclusions['OUTSIDE_ADMITTED_CONTEXT']+=1;continue
        status=r.get('name_status')
        if status in ('ANONYMOUS','COMPUTED'):
            exclusions[status]+=1
            if not any(t.get('category')=='excluded' for t in traces):traces.append(dict(category='excluded',native={k:v for k,v in r.items() if k!='exact_source_slice'},reason=status,owner_entity_id=fid,source_window=r.get('exact_source_slice','')[:180]))
            continue
        if status!='EXPLICIT' or r.get('origin') not in ('HANDWRITTEN','GENERATED'):
            inventories[fid]['state']='unknown';inventories[fid].setdefault('reason_codes',[]).append('UNKNOWN_NAME_OR_ORIGIN_SEMANTICS')
        name=r.get('name');source=source_bytes(files[fid],'javascript');parts=anchors(r)
        require(all(0<=a<b<=len(source) for a,b in parts),'JS_SOURCE_ANCHOR_BOUNDS')
        owner=native.get(r.get('owner_id'));require(owner is not None and owner['file_id']==fid,'JS_OWNER_FILE')
        # Owner anchors strip context IDs while retaining real lexical ownership.
        owner_key=digest(dict(kind=owner['kind'],anchors=anchors(owner)))
        op=operation(r,fid,name,'EXECUTABLE',None,'RC1 EXECUTABLE EXPLICIT name_status and source origin; physical source/context union',
                     signature_basis=dict(reason='TYPED_PARAMETER_AND_RETURN_ATOMS_NOT_EXPORTED'),
                     physical_anchors=parts,owner_physical_key=owner_key,source_digest=digest([source[a:b].hex() for a,b in parts]))
        ops.append(op)
        if not any(t.get('category')=='included' for t in traces):traces.append(dict(category='included',native={k:v for k,v in r.items() if k!='exact_source_slice'},operation=op,source_window=r.get('exact_source_slice','')[:240]))
    merged=collapse(ops)
    aliases=next((r for r in merged if len(r['native_operation_ids'])>1),None)
    if aliases:traces.append(dict(category='context_alias',operation=aliases,rule='same file, physical declaration anchors, physical owner, name/origin/source equality; distinct contexts'))
    return merged,inventories,dict(raw_operation_count_in_population=raw,eligible_native_operation_count=len(ops),
              context_aliases_collapsed=len(ops)-len(merged),excluded_counts=dict(exclusions),
              context_alias_example_observed=bool(aliases),ned=dict(applicable=False,reason='UNJUSTIFIED_SIZE_BAND_UNIT',basis='FILE is not an approved class-compatible unit')),traces
