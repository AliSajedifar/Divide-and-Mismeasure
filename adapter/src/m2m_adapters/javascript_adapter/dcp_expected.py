"""Independent DCP reconstruction from neutral source syntax, not writer state."""
import collections
import re
from .policy import check,canonical
from .source_syntax import tokens,end,value,plain,witness
from .expected_boundaries import registered_models

def reconstruct_vue(native):
    path='server/db/Database.js'; _,raw=native.by_path(path); code=raw.decode(); lexical=tokens(code)
    marker=[i for i in range(len(lexical)-4) if [x[1] for x in lexical[i:i+4]]==['this','.','tables','=']];check(len(marker)==1,'Vue ambiguous table list')
    a=marker[0]+4;b=end(lexical,a); names=plain(value(lexical[a:b+1],code)); origin=witness(native,path,lexical[a][2],lexical[b][3]); objects=[];relations=[];transitions=[]
    for name in names:
        title='_'.join(part[0].upper()+part[1:] for part in name.split('_')); path='server/db/'+title+'Info.js';_,data=native.by_path(path); text=data.decode();tt=tokens(text)
        i=next(i+2 for i,t in enumerate(tt[:-2]) if t[1]=='fields' and tt[i+1][1]==':');j=end(tt,i); literals=[t for t in tt[i:j] if t[0]=='string'];fields=[];keys=[]
        for ordinal,lit in enumerate(literals):
            clause=value([lit],text); w=witness(native,path,lit[2],lit[3]);words=clause.split()
            if words[0].lower()=='foreign':
                match=re.search(r'\(([^)]+)\).*?references\s+(\w+)\(([^)]+)\).*?delete\s+(\w+)$',clause,re.I);check(match is not None,'invalid SQL relationship')
                relations.append(dict(kind='EXPLICIT_SQL_FOREIGN_KEY',source=name,source_paths=[s.strip() for s in match[1].split(',')],target=match[2],target_paths=[s.strip() for s in match[3].split(',')],endpoint_status='KNOWN_LOCAL',delete_action=match[4].upper(),update_action='NOT_SPECIFIED',provenance=w))
            else:
                fields.append(dict(path=words[0],kind='SQL_COLUMN',declaration=clause,provenance=w))
                if 'PRIMARY KEY' in clause.upper():keys.append(words[0])
            transitions.append(dict(ordinal=len(transitions),operation='DDL_CLAUSE',object=name,source_ordinal=ordinal,outcome='DECLARED',provenance=w))
        objects.append(dict(name=name,kind='RELATIONAL_TABLE',columns=fields,primary_key=keys,owners=[origin,witness(native,path,tt[i][2],tt[j][3])],indexes=[]))
    return dict(mode='JS_MYSQL_FRESH_BRANCH_DECLARATIONS_V1',objects=objects,relationships=relations,trace=transitions,uncertainty=[],boundary=dict(deployed_state='UNKNOWN',execution='NOT_RUN',ordering='Declarative finite table list; Promise.all completion/order not asserted',excluded_persistence=['Redis expiring refresh-token key/value storage'],tables_list=origin))

def reconstruct_models(native,dependency_root):
    raw=registered_models(native); local={r['name'] for r in raw}; objects=[];relations=[];unknown=[];trace=[];registered=collections.defaultdict(set)
    version='5.9.16' if native.short=='mern' else '8.1.1';framework='mongoose-'+version
    plural_source=(dependency_root/('mongoose-legacy-pluralize-1.0.2/package/index.js' if native.short=='mern' else 'mongoose-8.1.1/package/lib/helpers/pluralize.js')).read_text()
    exceptions=re.findall(r"'([^']+)'",plural_source.partition('exports.uncountables = [')[2].partition('];')[0]); rules=re.findall(r"\[/((?:\\.|[^/])*)/([a-z]*), '([^']*)'\]",plural_source)
    def collection_name(name):
        name=name.lower()
        if name in exceptions:return name
        for pattern,flags,replacement in rules:
            compiled=re.compile(pattern,re.I if 'i' in flags else 0)
            if compiled.search(name):return compiled.sub(lambda m:re.sub(r'\$(\d+)',lambda n:m.group(int(n[1])) or '',replacement),name,count=0 if 'g' in flags else 1)
        return name
    for model in raw:
        fields=[];name=model['name'];path=model['path']
        def default_field(prefix,key):
            fields.append(dict(path=prefix+key,kind='FRAMEWORK_PATH',type='ObjectId' if key=='_id' else 'Number',options={'auto':True} if key=='_id' else {},provenance=dict(framework=framework,rule='Schema automatic _id' if key=='_id' else 'Model.compile versionKey __v',owner=model['schema_witness'])))
        def relation(field,target,origin,embedded=False):
            status='INLINE_CONTAINMENT' if embedded else ('KNOWN_LOCAL' if target in local else 'UNDECLARED_IN_BOUNDARY')
            row=dict(kind='EMBEDDED_CONTAINMENT' if embedded else 'MODEL_REFERENCE',source=name,source_paths=[field],target=target,target_paths=[field+'[]'] if embedded else ['_id'],endpoint_status=status,delete_action='NOT_SQL',update_action='NOT_SQL',provenance=origin);relations.append(row)
            if status=='UNDECLARED_IN_BOUNDARY':unknown.append(dict(model=name,path=field,status='UNDECLARED_MODEL_ENDPOINT',target_literal=target,loss='Omitted from local relation-text projection; external registration/runtime resolution unknown',provenance=origin))
        def visit(properties,prefix='',subdocument=False):
            for p in properties:
                field=prefix+p['key'];v=p['value'];origin=witness(native,path,p['start'],p['end']);mapping=plain(v) if isinstance(v,dict) and 'object' in v else {};actual=v
                if 'type' in mapping:actual=[x['value'] for x in v['object'] if x['key']=='type'][0]
                if isinstance(actual,dict) and 'array' in actual:
                    check(len(actual['array'])==1,'unsupported document array shape');element=actual['array'][0];decoded=plain(element);binding=element.get('expression') if isinstance(element,dict) else None
                    if binding in model['schemas']:
                        fields.append(dict(path=field,kind='EMBEDDED_ARRAY',type='Schema',options=mapping,provenance=origin));relation(field,name,origin,True);visit(model['schemas'][binding]['args'][0]['object'],field+'[].',True)
                        if binding in registered[path]:default_field(field+'[].','__v')
                    elif isinstance(element,dict) and 'object' in element and 'type' not in decoded:
                        fields.append(dict(path=field,kind='EMBEDDED_ARRAY',type='InlineSchema',options=mapping,provenance=origin));relation(field,name,origin,True);visit(element['object'],field+'[].',True)
                    else:
                        scalar=decoded.get('type',decoded) if isinstance(decoded,dict) else decoded;type_name=scalar.get('expression',str(scalar)) if isinstance(scalar,dict) else str(scalar)
                        fields.append(dict(path=field,kind='SCALAR_ARRAY',type=type_name,options=decoded if isinstance(decoded,dict) and 'type' in decoded else mapping,provenance=origin))
                        if isinstance(decoded,dict) and 'ref' in decoded:relation(field+'[]',decoded['ref'],origin)
                elif isinstance(v,dict) and 'object' in v and 'type' not in mapping:
                    fields.append(dict(path=field,kind='NESTED_OBJECT',type='Nested',options={},provenance=origin));visit(v['object'],field+'.')
                else:
                    decoded=plain(actual);type_name=decoded.get('expression',str(decoded)) if isinstance(decoded,dict) else str(decoded);is_open=type_name.endswith('.Mixed')
                    fields.append(dict(path=field,kind='OPEN_MIXED' if is_open else 'SCALAR',type=type_name,options=mapping,provenance=origin))
                    if is_open:unknown.append(dict(model=name,path=field,status='OPEN_SCHEMA',loss='Unknown nested paths and relationships; no finite expansion',provenance=origin))
                    if 'ref' in mapping:relation(field,mapping['ref'],origin)
            if subdocument and not any(p['key']=='_id' for p in properties):default_field(prefix,'_id')
        visit(model['schema']['object'])
        if not any(p['key']=='_id' for p in model['schema']['object']):default_field('','_id')
        default_field('','__v');registered[path].add(model['variable'])
        objects.append(dict(name=name,kind='LOGICAL_DOCUMENT_MODEL',collection_name=model['collection'] if model['collection'] is not None else collection_name(name),collection_status='FRAMEWORK_DEFAULT_NAME_NOT_OBSERVED_COLLECTION',columns=fields,primary_key=['_id'],owners=[model['schema_witness'],model['registration']],indexes=[],version_key='__v',strict_default=True))
        trace.append(dict(ordinal=len(trace),operation='REGISTER_MODEL',object=name,schema_variable=model['variable'],outcome='DECLARED_MODEL_CANDIDATE',provenance=model['registration']))
    # Normative masks put open paths at their source visit then unresolved refs
    # at model completion. Source models currently never combine those classes.
    return dict(mode='JS_MONGOOSE_'+version.replace('.','_')+'_LOGICAL_MODELS_V1',objects=objects,relationships=relations,trace=trace,uncertainty=unknown,boundary=dict(runtime='NOT_RUN',database_enforced_relationships='NOT_ASSERTED',framework=framework,root_version_key='__v; compiled reused schema retains this path when embedded',plugins='slug-generator hooks existing String paths; autopopulate hooks existing ref paths; neither supplies new model endpoints',source_ref_occurrences=len({canonical(r['provenance']) for r in relations if r['kind']=='MODEL_REFERENCE'}),logical_reference_uses=sum(r['kind']=='MODEL_REFERENCE' for r in relations),open_schema='Explicit Mixed paths remain open; deployed documents unknown'))

def reconstruct_dcp(native,dependency_root):
    if native.short=='vue':return reconstruct_vue(native)
    if native.short in ('mern','idurar'):return reconstruct_models(native,dependency_root)
    if native.short=='obojobo':
        from .migration_expected import reconstruct_migrations
        return reconstruct_migrations(native,dependency_root)
    raise ValueError('DecentCMS immutable tenant supplement missing')
