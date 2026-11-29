"""Writer-side bounded source-declared relational/document DCP treatments."""
import collections
import json
import re
from .policy import canonical, check, sha
from .source_syntax import tokens, end, value, plain, witness, model_declarations


def vue(native):
    path='server/db/Database.js'; _,data=native.by_path(path); text=data.decode(); ts=tokens(text)
    at=next(i for i in range(len(ts)-4) if [t[1] for t in ts[i:i+4]]==['this','.','tables','=']); begin=at+4; finish=end(ts,begin)
    names=plain(value(ts[begin:finish+1],text)); check(len(names)==len(set(names)),'duplicate Vue table')
    # Source-specific creator and finite Info mapping; no require/app execution.
    check('CREATE TABLE IF NOT EXISTS ${tableName} (?)' in text and 'tableFields.join' in text and 'capitalizeAndClean(table)' in text,'Vue creator changed')
    _,util=native.by_path('server/utils/index.js'); check(b'capitalizeAndClean:' in util,'missing Vue mapping helper')
    creator=witness(native,path,ts[begin][2],ts[finish][3]); tables=[]; relations=[]; trace=[]
    for name in names:
        info='server/db/'+re.sub(r'(^|_)([a-z]+)',lambda m:m[1]+m[2][0].upper()+m[2][1:],name)+'Info.js'
        _,raw=native.by_path(info); source=raw.decode(); st=tokens(source); start=next(i+2 for i in range(len(st)-2) if st[i][1]=='fields' and st[i+1][1]==':'); stop=end(st,start)
        specs=value(st[start:stop+1],source); columns=[]; pk=[]; evidence=[]
        for ordinal,clause in enumerate(specs['array']):
            check(isinstance(clause,str),'nonliteral DDL clause'); span=next(t for t in st[start:stop] if t[0]=='string' and value([t],source)==clause); w=witness(native,info,span[2],span[3]); evidence.append(w)
            if re.match(r'foreign\s+key',clause,re.I):
                m=re.fullmatch(r'foreign\s+key\s*\(([^)]+)\)\s+references\s+(\w+)\(([^)]+)\)\s+on\s+delete\s+(\w+)',clause,re.I);check(m is not None,'unsupported Vue FK clause')
                relations.append(dict(kind='EXPLICIT_SQL_FOREIGN_KEY',source=name,source_paths=[x.strip() for x in m[1].split(',')],target=m[2],target_paths=[x.strip() for x in m[3].split(',')],endpoint_status='KNOWN_LOCAL',delete_action=m[4].upper(),update_action='NOT_SPECIFIED',provenance=w))
            else:
                column=clause.split()[0]; columns.append({'path':column,'kind':'SQL_COLUMN','declaration':clause,'provenance':w})
                if re.search(r'\bprimary\s+key\b',clause,re.I):pk.append(column)
            trace.append({'ordinal':len(trace),'operation':'DDL_CLAUSE','object':name,'source_ordinal':ordinal,'outcome':'DECLARED','provenance':w})
        tables.append(dict(name=name,kind='RELATIONAL_TABLE',columns=columns,primary_key=pk,owners=[creator,witness(native,info,st[start][2],st[stop][3])],indexes=[]))
    return {'mode':'JS_MYSQL_FRESH_BRANCH_DECLARATIONS_V1','objects':tables,'relationships':relations,'trace':trace,'uncertainty':[],'boundary':{'deployed_state':'UNKNOWN','execution':'NOT_RUN','ordering':'Declarative finite table list; Promise.all completion/order not asserted','excluded_persistence':['Redis expiring refresh-token key/value storage'],'tables_list':creator}}


def pluralize(name,dependency_root,subject='mern'):
    source=(dependency_root/('mongoose-legacy-pluralize-1.0.2/package/index.js' if subject=='mern' else 'mongoose-8.1.1/package/lib/helpers/pluralize.js')).read_text()
    block=source.split('exports.uncountables = [',1)[1].split('];',1)[0]; uncountable=re.findall(r"'([^']+)'",block); text=name.lower()
    if text in uncountable:return text
    rules=re.findall(r"\[/((?:\\.|[^/])*)/([a-z]*), '([^']*)'\]",source)
    check(bool(rules),'missing pinned pluralization rules')
    for regex,flags,replacement in rules:
        if re.search(regex,text,re.I if 'i' in flags else 0):
            replacement=re.sub(r'\$(\d+)',r'\\g<\1>',replacement)
            return re.sub(regex,replacement,text,count=0 if 'g' in flags else 1,flags=re.I if 'i' in flags else 0)
    return text


def models(native,dependency_root):
    declarations=model_declarations(native); names={r['name'] for r in declarations}; objects=[]; relationships=[]; uncertainty=[]; trace=[]
    framework='mongoose-'+('5.9.16' if native.short=='mern' else '8.1.1'); compiled={}
    for declaration in declarations:
        name=declaration['name']; path=declaration['path']; fields=[]; refs=[]; options=plain(declaration['options']) if declaration['options'] else {}
        check(not options,'unhandled explicit Schema options')
        def add_default(prefix,version=False):
            fields.append({'path':prefix+('_id' if not version else '__v'),'kind':'FRAMEWORK_PATH','type':'ObjectId' if not version else 'Number','options':{'auto':True} if not version else {},'provenance':{'framework':framework,'rule':'Schema automatic _id' if not version else 'Model.compile versionKey __v','owner':declaration['schema_witness']}})
        def descend(obj,prefix='',embedded=False):
            check(isinstance(obj,dict) and 'object' in obj,'nonliteral document definition')
            for prop in obj['object']:
                node=prop['value']; field=prefix+prop['key']; w=witness(native,path,prop['start'],prop['end']); opts=plain(node) if isinstance(node,dict) and 'object' in node else {}
                shape=node; typ=opts.get('type') if 'type' in opts else None
                if typ is not None:shape=next(p['value'] for p in node['object'] if p['key']=='type')
                if isinstance(shape,dict) and 'array' in shape:
                    check(len(shape['array'])==1,'non-single element schema array'); item=shape['array'][0]; pitem=plain(item)
                    if isinstance(item,dict) and 'expression' in item and item['expression'] in declaration['schemas']:
                        schema_name=item['expression']; child=declaration['schemas'][schema_name]['args'][0]
                        fields.append(dict(path=field,kind='EMBEDDED_ARRAY',type='Schema',options=opts,provenance=w)); refs.append(dict(kind='EMBEDDED_CONTAINMENT',source=name,source_paths=[field],target=name,target_paths=[field+'[]'],endpoint_status='INLINE_CONTAINMENT',delete_action='NOT_SQL',update_action='NOT_SQL',provenance=w))
                        descend(child,field+'[].',True)
                        if schema_name in compiled.get(path,set()):add_default(field+'[].',True)
                    elif isinstance(item,dict) and 'object' in item and 'type' not in pitem:
                        fields.append(dict(path=field,kind='EMBEDDED_ARRAY',type='InlineSchema',options=opts,provenance=w));refs.append(dict(kind='EMBEDDED_CONTAINMENT',source=name,source_paths=[field],target=name,target_paths=[field+'[]'],endpoint_status='INLINE_CONTAINMENT',delete_action='NOT_SQL',update_action='NOT_SQL',provenance=w));descend(item,field+'[].',True)
                    else:
                        leaf=pitem.get('type',pitem) if isinstance(pitem,dict) else pitem; text=leaf.get('expression',str(leaf)) if isinstance(leaf,dict) else str(leaf)
                        fields.append(dict(path=field,kind='SCALAR_ARRAY',type=text,options=pitem if isinstance(pitem,dict) and 'type' in pitem else opts,provenance=w))
                        if isinstance(pitem,dict) and 'ref' in pitem:refs.append(reference(name,field+'[]',pitem['ref'],names,w))
                elif isinstance(node,dict) and 'object' in node and 'type' not in opts:
                    fields.append(dict(path=field,kind='NESTED_OBJECT',type='Nested',options={},provenance=w));descend(node,field+'.')
                else:
                    p=plain(shape); text=p.get('expression',str(p)) if isinstance(p,dict) else str(p); kind='OPEN_MIXED' if text.endswith('.Mixed') else 'SCALAR'
                    fields.append(dict(path=field,kind=kind,type=text,options=opts,provenance=w))
                    if 'ref' in opts:refs.append(reference(name,field,opts['ref'],names,w))
                    if kind=='OPEN_MIXED':uncertainty.append({'model':name,'path':field,'status':'OPEN_SCHEMA','loss':'Unknown nested paths and relationships; no finite expansion','provenance':w})
            if embedded and '_id' not in [p['key'] for p in obj['object']]:add_default(prefix)
        descend(declaration['schema'])
        if '_id' not in [p['key'] for p in declaration['schema']['object']]:add_default('')
        add_default('',True); compiled.setdefault(path,set()).add(declaration['variable'])
        for rel in refs:
            relationships.append(rel)
            if rel['endpoint_status']=='UNDECLARED_IN_BOUNDARY':uncertainty.append({'model':name,'path':rel['source_paths'][0],'status':'UNDECLARED_MODEL_ENDPOINT','target_literal':rel['target'],'loss':'Omitted from local relation-text projection; external registration/runtime resolution unknown','provenance':rel['provenance']})
        collection=declaration['collection'] if declaration['collection'] is not None else pluralize(name,dependency_root,native.short)
        objects.append(dict(name=name,kind='LOGICAL_DOCUMENT_MODEL',collection_name=collection,collection_status='FRAMEWORK_DEFAULT_NAME_NOT_OBSERVED_COLLECTION',columns=fields,primary_key=['_id'],owners=[declaration['schema_witness'],declaration['registration']],indexes=[],version_key='__v',strict_default=True))
        trace.append({'ordinal':len(trace),'operation':'REGISTER_MODEL','object':name,'schema_variable':declaration['variable'],'outcome':'DECLARED_MODEL_CANDIDATE','provenance':declaration['registration']})
    return {'mode':'JS_MONGOOSE_'+('5_9_16' if native.short=='mern' else '8_1_1')+'_LOGICAL_MODELS_V1','objects':objects,'relationships':relationships,'trace':trace,'uncertainty':uncertainty,'boundary':{'runtime':'NOT_RUN','database_enforced_relationships':'NOT_ASSERTED','framework':framework,'root_version_key':'__v; compiled reused schema retains this path when embedded','plugins':'slug-generator hooks existing String paths; autopopulate hooks existing ref paths; neither supplies new model endpoints','source_ref_occurrences':len({canonical(r['provenance']) for r in relationships if r['kind']=='MODEL_REFERENCE'}),'logical_reference_uses':sum(r['kind']=='MODEL_REFERENCE' for r in relationships),'open_schema':'Explicit Mixed paths remain open; deployed documents unknown'}}


def reference(source,path,target,names,w):
    check(isinstance(target,str),'dynamic ref unsupported')
    return dict(kind='MODEL_REFERENCE',source=source,source_paths=[path],target=target,target_paths=['_id'],endpoint_status='KNOWN_LOCAL' if target in names else 'UNDECLARED_IN_BOUNDARY',delete_action='NOT_SQL',update_action='NOT_SQL',provenance=w)


def collect(native,dependency_root):
    if native.short=='vue':return vue(native)
    if native.short in ('mern','idurar'):return models(native,dependency_root)
    if native.short=='obojobo':
        from .migrations import collect_migrations
        return collect_migrations(native,dependency_root)
    raise ValueError('DecentCMS requires immutable revision-bound tenant settings/types/parts/storage evidence')
