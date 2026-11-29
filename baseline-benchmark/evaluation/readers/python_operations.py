"""m2m-common-semantic-1.1: original name bytes and exact MODULE ownership."""
from collections import Counter
from evaluation.contracts import require
from .support import inventory, operation, slice_name, owner_in_population, source_bytes


def read(cache,universe,local_root):
    native=cache.index('entities');files=cache.index('source_files');details=cache.index('executables','entity_id')
    inventories=inventory(universe,files,lambda f:f.get('parse_status')=='PARSED' and f.get('capture_status')=='CAPTURED',
                          'm2m-common-semantic-1.1 PARSED source AST declaration walk, including nested FunctionDef/AsyncFunctionDef')
    ops=[];exclusions=Counter();traces=[];raw=0
    for r in native.values():
        if r['kind']!='EXECUTABLE':continue
        owner=owner_in_population(r,native,universe)
        if owner is None:exclusions['OUTSIDE_FIXED_MODULE_POPULATION']+=1;continue
        require(universe[owner]['file_id']==r['file_id'],'PYTHON_MODULE_FILE')
        raw+=1;kind=r['native_kind']
        if kind=='LAMBDA':
            exclusions['ANONYMOUS_LAMBDA']+=1
            if not any(t.get('category')=='excluded' for t in traces):traces.append(dict(category='excluded',native=r,reason='ANONYMOUS_LAMBDA',owner_entity_id=owner))
            continue
        if kind not in ('FUNCTION','ASYNC_FUNCTION') or r.get('availability')!='AVAILABLE':
            inventories[owner]['state']='unknown';inventories[owner]['reason']='UNKNOWN_OPERATION_ORIGIN'
        d=details.get(r['id']);require(d is not None and d['owner_id']==r['owner_id'],'PYTHON_EXECUTABLE_JOIN')
        name=slice_name(files[r['file_id']],r.get('name_span'),'python')
        op=operation(r,owner,name,kind,None,'Source AST FUNCTION/ASYNC_FUNCTION; name_span slices retained original bytes without NFKC/mangling',
                     signature_basis=dict(reason='TYPE_ANNOTATION_EXPORT_NOT_SELECTED',parameter_ids=d.get('parameter_ids')))
        ops.append(op)
        if not any(t.get('category')=='included' for t in traces):
            a,b=r['name_span'];rawbytes=source_bytes(files[r['file_id']],'python')
            traces.append(dict(category='included',native=r,detail=d,operation=op,source_window=rawbytes[max(0,a-20):b+80].decode(files[r['file_id']]['encoding'])))
    return ops,inventories,dict(raw_operation_count_in_population=raw,excluded_counts=dict(exclusions),
                               ned=dict(applicable=False,reason='UNJUSTIFIED_SIZE_BAND_UNIT',basis='MODULE is not an approved class-compatible unit')),traces
