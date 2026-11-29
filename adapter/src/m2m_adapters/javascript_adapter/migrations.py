"""Writer-side finite UP declaration replay; never migration execution."""
import copy
import re
from .migration_syntax import decoded_migrations,sql_statements
from .policy import canonical,check,sha

def collect_migrations(native,dependency_root):
    migrations=decoded_migrations(native); state={}; trace=[]; auxiliary=[]; temporary={}; dropped=[]
    def shape():return sha(canonical({'tables':state,'temporary':temporary,'auxiliary':auxiliary}))
    def column(name,spec,w):
        if isinstance(spec,str):spec={'type':spec}
        check('type' in spec,'new column lacks type');check('foreignKey' not in spec,'unimplemented explicit FK must not disappear')
        return {'path':name,'kind':'SQL_COLUMN','spec':copy.deepcopy(spec),'nullable':not(spec.get('notNull') is True or spec.get('primaryKey') is True),'provenance':[w]}
    def owner(table,w):
        if not any(x['file_id']==w['file_id'] for x in table['owners']):table['owners'].append(w)
    for migration in migrations:
        for call in migration['calls']:
            api,args,w=call['api'],call['args'],call['provenance']; before=shape(); outcomes=[]
            if api=='createTable':
                name,specs=args;check(name not in state,'create existing table')
                check(isinstance(specs,dict) and 'columns' not in specs,'unsupported create options')
                state[name]={'name':name,'kind':'RELATIONAL_TABLE','columns':[column(k,v,w) for k,v in specs.items()],'primary_key':[k for k,v in specs.items() if isinstance(v,dict) and v.get('primaryKey') is True],'owners':[w],'indexes':[]};outcomes=['CREATE_TABLE']
            elif api=='dropTable':
                name=args[0];check(name in state,'drop unknown table');dropped.append({'object':copy.deepcopy(state.pop(name)),'drop_provenance':w});outcomes=['DROP_TABLE']
            elif api=='renameTable':
                old,new=args;check(old in state and new not in state,'rename table endpoint');table=state.pop(old);table['name']=new;owner(table,w);state[new]=table;outcomes=['RENAME_TABLE']
            elif api in ('addColumn','removeColumn','renameColumn','changeColumn','addIndex','removeIndex'):
                table=state[args[0]];owner(table,w); cols=table['columns']; index={c['path']:i for i,c in enumerate(cols)}
                if api=='addColumn':check(args[1] not in index,'duplicate added column');cols.append(column(args[1],args[2],w))
                elif api=='removeColumn':
                    check(args[1] in index,'removed column missing');cols.pop(index[args[1]]);table['primary_key']=[x for x in table['primary_key'] if x!=args[1]];table['indexes']=[x for x in table['indexes'] if args[1] not in x['columns']]
                elif api=='renameColumn':
                    check(args[1] in index and args[2] not in index,'rename column endpoint');cols[index[args[1]]]['path']=args[2];cols[index[args[1]]]['provenance'].append(w);table['primary_key']=[args[2] if x==args[1] else x for x in table['primary_key']]
                    for ix in table['indexes']:ix['columns']=[args[2] if x==args[1] else x for x in ix['columns']]
                elif api=='changeColumn':
                    col=cols[index[args[1]]];spec=args[2];col['spec']['notNull']=spec.get('notNull') is True;col['nullable']=not col['spec']['notNull'];col['spec'].pop('defaultValue',None)
                    for key in ('type','length','defaultValue','unique'):
                        if key in spec:col['spec'][key]=spec[key]
                    col['provenance'].append(w)
                elif api=='addIndex':
                    check(all(c in index for c in args[2]),'index unknown column');check(not any(x['name']==args[1] for x in table['indexes']),'duplicate index')
                    table['indexes'].append({'name':args[1],'columns':args[2],'unique':len(args)>3 and args[3] is True,'provenance':w})
                else:
                    check(any(x['name']==args[1] for x in table['indexes']),'remove unknown index');table['indexes']=[x for x in table['indexes'] if x['name']!=args[1]]
                outcomes=[api]
            elif api=='dataOnlyHelper':outcomes=['DATA_ONLY_HELPER_STATIC_NO_SCHEMA_CHANGE']
            elif api=='runSql':
                if not isinstance(args[0],str):outcomes=['BOUNDED_DYNAMIC_DML_NO_SCHEMA_CHANGE']
                else:
                    for sql in sql_statements(args[0]):
                        if re.match(r'(SELECT|INSERT|UPDATE|DELETE)\b',sql,re.I):outcomes.append('DML_OR_QUERY_NO_SCHEMA_CHANGE')
                        elif m:=re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)\s+(\w+)\s+NOT\s+NULL',sql,re.I):
                            table=state[m[1]];check(m[2] not in [c['path'] for c in table['columns']],'SQL duplicate column');table['columns'].append(column(m[2],{'type':m[3],'notNull':True},w));owner(table,w);outcomes.append('SQL_ADD_COLUMN')
                        elif m:=re.match(r'CREATE\s+TEMP\s+TABLE\s+(\w+)\s+AS\s+SELECT\b',sql,re.I):
                            check(m[1] not in temporary,'duplicate temporary table');temporary[m[1]]={'name':m[1],'kind':'TEMPORARY_QUERY_RESULT','column_universe':'QUERY_RESULT_NOT_EXPANDED; excluded from persistent schema','query':sql,'provenance':w};outcomes.append('CREATE_TEMPORARY_QUERY_RESULT')
                        elif m:=re.fullmatch(r'DROP\s+TABLE\s+(\w+)',sql,re.I):
                            check(m[1] in temporary,'unclassified SQL table drop');temporary.pop(m[1]);outcomes.append('DROP_TEMPORARY_QUERY_RESULT')
                        elif re.match(r'CREATE\s+(EXTENSION|TYPE|OR\s+REPLACE\s+FUNCTION)\b',sql,re.I):
                            auxiliary.append({'sql':sql,'provenance':w,'kind':'NON_TABLE_SCHEMA_DECLARATION'});outcomes.append('NON_TABLE_SCHEMA_DECLARATION')
                        else:raise ValueError('unsupported schema-changing SQL: '+sql)
            else:raise ValueError('unsupported migration API '+api)
            trace.append({'ordinal':len(trace),'migration':migration['path'],'operation':api,'arguments':args,'outcomes':outcomes,'before_sha256':before,'after_sha256':shape(),'provenance':w})
    check(not temporary,'surviving temporary schema requires explicit treatment')
    return {'mode':'JS_POSTGRES_58_UP_DECLARATIONS_V1','objects':[state[k] for k in sorted(state)],'relationships':[],'trace':trace,'uncertainty':[],'boundary':{'migration_files':[{'path':m['path'],'file':m['file'],'up_witness':m['up_witness'],'source_hazards':m['source_hazards']} for m in migrations],'deployed_state':'UNKNOWN','execution':'NOT_RUN','scope':'Three registered first-party directories; lexical unique basename order after source-defined consolidation; outside installed optional migrations excluded','foreign_keys':'KNOWN_EMPTY_WITHIN_SUPPORTED_SOURCE_DECLARATION_BOUNDARY; not deployed absence','defaults':'db-migrate 0.11.12/base 2.3.1/pg 1.2.2; no invented id/PK/FK; changeColumn resets notNull and drops absent defaultValue','auxiliary_declarations':auxiliary,'dropped_table_objects':dropped}}
