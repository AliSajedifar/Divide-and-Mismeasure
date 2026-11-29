"""go-native-v1 declarations: exact source names and typed parameter/result refs."""
from collections import Counter
from evaluation.contracts import require
from .support import inventory, operation, slice_name

KINDS={'FUNCTION','METHOD','INTERFACE_METHOD','INIT_FUNCTION'}


def signature(d, declarations, oid):
    if d.get('signature_status')!='KNOWN' or not isinstance(d.get('parameters'),list) or not isinstance(d.get('results'),list):
        return None,'SIGNATURE_NOT_KNOWN'
    inputs=set(); outputs=set()
    receiver=d.get('receiver',{}).get('parameter',{}).get('id')
    for field,kind in [('parameters','PARAMETER'),('results','RESULT')]:
        refs=d[field]
        require(len({r['id'] for r in refs})==len(refs),'DUPLICATE_FORMAL_REF')
        for ref in refs:
            require(ref['scope']=='LOCAL' and ref['id'] in declarations,'GO_FORMAL_JOIN')
            require(ref['id']!=receiver,'RECEIVER_IN_EXPLICIT_PARAMETERS')
            p=declarations[ref['id']]
            require(p['kind']==kind and p['owner']['id']==oid and p['file']==d['file'],'GO_FORMAL_OWNER')
            if p.get('type_status')!='KNOWN' or not p.get('type_text'):
                return None,'FORMAL_TYPE_UNKNOWN'
            if field=='parameters':
                inputs.add(p['type_text'])
                # Schema omits name + name_span for genuinely unnamed formals.
                if p.get('name'): inputs.add(p['name'])
                elif p.get('name_span'): return None,'FORMAL_NAME_MISSING'
            else: outputs.add(p['type_text'])
    return dict(inputs=sorted(inputs),outputs=sorted(outputs)),None


def read(cache, universe, local_root):
    decl=cache.index('declaration',unwrap=True); files=cache.index('file',unwrap=True)
    for fid,f in files.items(): f['id']=fid
    def complete(f):
        inv=f.get('inventory',{}); cats=[c for c in inv.get('categories',[]) if c['category']=='DECLARATION']
        return f.get('parse_status')=='OK' and inv.get('status')=='OBSERVED' and len(cats)==1 and cats[0].get('unavailable')==0 and cats[0].get('excluded')==0 and cats[0].get('observed')==cats[0].get('emitted')
    inventories=inventory(universe,files,complete,'go-native-v1 file.inventory DECLARATION observed=emitted, excluded=unavailable=0; parse_status OK')
    ops=[]; exclusions=Counter(); traces=[]; raw=0
    for oid,d in decl.items():
        kind=d['kind']
        if kind not in KINDS|{'CLOSURE','INITIALIZER'}:continue
        owner=d['file']['id']
        if owner not in universe: exclusions['OUTSIDE_FIXED_FILE_POPULATION']+=1;continue
        raw+=1
        if kind in ('CLOSURE','INITIALIZER'):
            exclusions[kind]+=1
            if not any(t.get('category')=='excluded' for t in traces):traces.append(dict(category='excluded',native=dict(id=oid,data=d),reason=kind,owner_entity_id=owner))
            continue
        if d.get('origin') not in ('AUTHORED','GENERATED'):
            inventories[owner]['state']='unknown';inventories[owner]['reason']='UNKNOWN_OPERATION_ORIGIN'
        name=slice_name(files[owner],d.get('name_span'),'go')
        if name is not None: require(name==d.get('name'),'GO_SOURCE_NAME_MISMATCH')
        sig,reason=signature(d,decl,oid)
        r=dict(id=oid,file_id=owner,name_span=d.get('name_span'),span=d['span'],origin=d.get('origin'))
        op=operation(r,owner,name,kind,sig,'go-native-v1 named source declaration kind + source name span',
                     signature_basis=dict(reason=reason,parameters=d.get('parameters'),results=d.get('results'),receiver_excluded=d.get('receiver')))
        ops.append(op)
        if not any(t.get('category')=='included' for t in traces) or kind=='METHOD' and not any(t.get('category')=='receiver' for t in traces):
            traces.append(dict(category='receiver' if kind=='METHOD' else 'included',native=dict(id=oid,data=d),
                               operation=op,formal_records=[dict(id=r['id'],data=decl[r['id']]) for r in d.get('parameters',[])+d.get('results',[])]))
    return ops,inventories,dict(raw_operation_count_in_population=raw,excluded_counts=dict(exclusions),
                               ned=dict(applicable=False,reason='UNJUSTIFIED_SIZE_BAND_UNIT',basis='FILE is not an approved class-compatible unit')),traces
