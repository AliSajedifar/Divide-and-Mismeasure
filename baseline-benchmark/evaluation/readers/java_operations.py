"""Java 2.1 base rows and selected schema-r2 extension declaration leaves."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from common.io import read_json, write_json
from evaluation.contracts import require
from .support import sha256, inventory, operation, slice_name


class HashedReader:
    def __init__(self,f): self.f=f; self.hash=hashlib.sha256(); self.size=0
    def read(self,n=-1):
        b=self.f.read(n); self.hash.update(b); self.size+=len(b); return b


def value(events,event,item):
    if event=='start_map':
        out={}
        while True:
            _,e,k=next(events)
            if e=='end_map': return out
            require(e=='map_key','EXTENSION_MAP')
            _,e,v=next(events); out[k]=value(events,e,v)
    if event=='start_array':
        out=[]
        while True:
            _,e,v=next(events)
            if e=='end_array': return out
            out.append(value(events,e,v))
    return item


def extension(cache, local_root):
    """A single bounded stream; compact leaves survive subsequent scoring."""
    import ijson
    package=Path(cache.subject['native_selection']['package_root'])
    path=package/'java-static-semantics-extension.json'
    manifest_path=package/'package-manifest.json'; manifest=read_json(manifest_path)
    selected=next(m for m in manifest['members'] if m['path']==path.name)
    base=next(m for m in manifest['members'] if m['path']=='canonical-bundle.json')
    require(base['sha256']==cache.receipt['sha256'], 'EXTENSION_PACKAGE_BASE_BINDING')
    out=Path(local_root)/'java_extension_selected.json'
    if out.exists():
        retained=read_json(out)
        require(retained['source_sha256']==selected['sha256'], 'SELECTED_EXTENSION_BINDING')
        cache.consumed[str(out)]=sha256(out)
        return retained
    declarations=[]; headers=[]; coverage=[]; current=-1; base_hash=None; version=None
    with path.open('rb') as f:
        reader=HashedReader(f); events=iter(ijson.parse(reader,use_float=True))
        for prefix,event,item in events:
            if prefix=='base_canonical_sha256': base_hash=item
            if prefix=='extension_version': version=item
            if prefix=='extensions.item' and event=='start_map': current+=1
            if prefix=='extensions.item.payload.declarations.item' and event=='start_map':
                d=value(events,event,item)
                if d['kind'] in ('EXECUTABLE_DETAIL','PARAMETER'):
                    declarations.append(dict(extension=current, data={k:v for k,v in d.items() if k not in ('semantic_key','exact_source_slice','requirement_refs')}))
            elif prefix=='extensions.item.payload.coverage_families.item' and event=='start_map':
                d=value(events,event,item)
                if 'declaration' in d['family'] or 'executable' in d['family'] or 'parameter' in d['family']:
                    coverage.append(dict(extension=current,data=d))
            elif prefix in ('extensions.item.payload.schema_version','extensions.item.payload.source_file_id','extensions.item.payload.base_analysis_id') and event=='string':
                headers.append(dict(extension=current,key=prefix.rsplit('.',1)[1],value=item))
    require(reader.hash.hexdigest()==selected['sha256'] and reader.size==selected['bytes'], 'EXTENSION_HASH_BINDING')
    require(base_hash==cache.receipt['sha256'], 'EXTENSION_BASE_HASH')
    require(version=='java-static-semantics-extension-v1', 'EXTENSION_VERSION')
    retained=dict(source_path=str(path),source_sha256=selected['sha256'],source_bytes=reader.size,
                  base_canonical_sha256=base_hash,version=version,headers=headers,coverage=coverage,declarations=declarations,
                  manifest_path=str(manifest_path),manifest_sha256=sha256(manifest_path))
    write_json(out,retained)
    cache.consumed[str(path)]=selected['sha256'];cache.consumed[str(manifest_path)]=sha256(manifest_path)
    cache.consumed[str(out)]=sha256(out)
    return retained


def explicit_parameters(rows, executable):
    """Lambda parameter extension rows can share an enclosing base owner.

    Only formals in the recorded declaration header belong to this signature.
    This slices an established coordinate domain; it does not parse source.
    """
    declaration=executable.get('declaration_span')
    if not declaration:return []
    end=(executable.get('body_span') or declaration).get('start_original_byte') if executable.get('body_span') else declaration['end_original_byte']
    start=declaration['start_original_byte']
    return sorted((p for p in rows if p.get('declaration_span') and
                   start <= p['declaration_span']['start_original_byte'] < p['declaration_span']['end_original_byte'] <= end),
                  key=lambda p:p['declaration_span']['start_original_byte'])


def parameter_types(params, executable, file):
    """Preserve native type atoms; recover only explicit final-formal varargs.

    No type inference or generic splitting. Native declaration/name spans establish
    ordering; the source prefix and exported flag must agree. Unknown stays unknown.
    """
    flag=executable.get('varargs')
    if type(flag) is not bool:return None
    if flag and not params:return None
    result=[]
    for i,p in enumerate(params):
        atom=p.get('declared_type_syntax')
        if not isinstance(atom,str) or not atom:return None
        span=p.get('declaration_span'); name=p.get('name_span')
        if not span or not name:return None
        require(span['file_id']==name['file_id']==file['id'],'JAVA_VARARGS_FILE')
        require(span['start_original_byte']<=name['start_original_byte']<name['end_original_byte']<=span['end_original_byte'],'JAVA_VARARGS_ORDER')
        if i:require(params[i-1]['declaration_span']['end_original_byte']<=span['start_original_byte'],'JAVA_VARARGS_PARAMETER_ORDER')
        prefix=slice_name(file,[span['start_original_byte'],name['start_original_byte']],'java').rstrip()
        written=prefix.endswith('...')
        expected=flag and i==len(params)-1
        require(written==expected,'JAVA_VARARGS_SOURCE_FLAG_CONTRADICTION')
        if atom.endswith('...'):require(expected,'JAVA_VARARGS_ATOM_CONTRADICTION')
        elif expected:atom+='...'
        result.append(atom)
    return result


def read(cache, universe, local_root, *, extension_data=None):
    native=cache.index('entities'); files=cache.index('source_files')
    executables=cache.index('executables','entity_id'); types=cache.index('java_types','entity_id')
    ext=extension(cache,local_root) if extension_data is None else extension_data
    details={}; parameters=defaultdict(list)
    for wrapped in ext['declarations']:
        d=wrapped['data']
        if d['kind']=='EXECUTABLE_DETAIL':
            require(d['base_entity_id'] not in details,'DUPLICATE_EXECUTABLE_DETAIL')
            details[d['base_entity_id']]=d
        else: parameters[d['owner_id']].append(d)
    inventories=inventory(universe,files,lambda f:f.get('parse_status')=='PARSED_FULL',
                          'Java 2.1 source file PARSED_FULL; retained complete entities/executables inventories')
    ops=[]; exclusions=Counter(); traces=[]; raw=0
    for r in native.values():
        if r['kind']!='EXECUTABLE': continue
        owner=r.get('owner_id')
        if owner not in universe: exclusions['OUTSIDE_FIXED_TYPE_POPULATION']+=1;continue
        raw+=1; e=executables.get(r['id'])
        require(e is not None,'JAVA_EXECUTABLE_JOIN')
        require(e['owner_type_id']==owner and native[owner]['file_id']==r['file_id'], 'JAVA_OWNER_JOIN')
        if e.get('implicit') is True:
            exclusions['IMPLICIT_UNWRITTEN_OPERATION']+=1
            if not traces: traces.append(dict(category='excluded',native=r,detail=e,reason='IMPLICIT_UNWRITTEN_OPERATION',owner_entity_id=owner))
            continue
        kind=e['executable_kind']; d=details.get(r['id']); name=None; sig=None; reason='MISSING_EXECUTABLE_DETAIL'
        if e.get('implicit') is not False or not r.get('span') or e.get('origin') not in ('HANDWRITTEN','GENERATED'):
            inventories[owner]['state']='unknown';inventories[owner]['reason']='UNKNOWN_OPERATION_ORIGIN'
        if d is not None:
            require(d['owner_id']==owner and d.get('implicit') is False,'JAVA_DETAIL_OWNER_OR_ORIGIN')
            name=slice_name(files[r['file_id']],d.get('name_span'),'java')
            require(name==d.get('exact_name_slice'), 'JAVA_SOURCE_NAME_MISMATCH')
            params=explicit_parameters(parameters[r['id']],e)
            types_list=e.get('source_parameter_types')
            complete=isinstance(types_list,list) and len(params)==len(types_list)
            corrected_types=parameter_types(params,e,files[r['file_id']])
            complete &= corrected_types is not None
            atoms=set(); basis=[]
            for i,p in enumerate(params):
                pname=slice_name(files[r['file_id']],p.get('name_span'),'java')
                ptype=corrected_types[i] if corrected_types is not None else None
                complete &= bool(pname and ptype and p.get('implicit') is False)
                if pname and ptype: atoms.update((pname,ptype))
                basis.append(p['id'])
            out=d.get('return_type_syntax')
            constructor=kind=='CONSTRUCTOR'
            complete &= constructor or isinstance(out,str) and bool(out)
            if complete:
                sig=dict(inputs=sorted(atoms),outputs=[] if constructor or out=='void' else [out]);reason=None
            else: reason='INCOMPLETE_PARAMETER_OR_RETURN_METADATA'
        op=operation(r,owner,name,kind,sig,'Java source-backed base EXECUTABLE + implicit=false; extension exact name span',
                     signature_basis=dict(reason=reason,parameter_ids=[p['id'] for p in explicit_parameters(parameters[r['id']],e)],
                                          excluded_body_parameter_ids=[p['id'] for p in parameters[r['id']] if p not in explicit_parameters(parameters[r['id']],e)],
                                          rule='PARAMETER name + full native declared type; explicit varargs=true + ordered final formal + source ellipsis restores one trailing ...; arrays/generics retained; return_type_syntax; constructor/void => empty outputs',
                                          normalization_policy='java_written_final_varargs_v1',native_varargs=e.get('varargs')),
                     native_detail_id=d['id'] if d else None)
        if name is None: inventories[owner]['reason']='MISSING_SOURCE_NAME'
        ops.append(op)
        if not any(t.get('category')=='included' for t in traces) or kind=='CONSTRUCTOR' and not any(t.get('category')=='constructor' for t in traces):
            traces.append(dict(category='constructor' if kind=='CONSTRUCTOR' else 'included',native=r,detail=d,operation=op,
                               source_window=r.get('exact_source_slice','')[:240]))
    kinds=Counter(types[u]['declaration_kind'] for u in universe)
    ned=dict(applicable=set(kinds)=={'CLASS'},declaration_kinds=dict(kinds),
             basis='Pure native CLASS required; no prior class-compatible approval for mixed TYPE inventories',
             reason=None if set(kinds)=={'CLASS'} else 'UNJUSTIFIED_SIZE_BAND_UNIT')
    return ops,inventories,dict(raw_operation_count_in_population=raw,excluded_counts=dict(exclusions),ned=ned,
                              additional_native_read=dict(path=ext['source_path'],sha256=ext['source_sha256'],bytes=ext['source_bytes'])),traces
