"""Verifier's independent list-based migration reconstruction and full trace."""
import copy
import re
from .migration_syntax import decoded_migrations,sql_statements
from .policy import canonical,check,sha

def reconstruct_migrations(native,dependency_root):
    original=decoded_migrations(native); tables=[]; temporary=[]; auxiliary=[]; removed=[]; history=[]
    def digest():return sha(canonical({'tables':{t['name']:t for t in tables},'temporary':{t['name']:t for t in temporary},'auxiliary':auxiliary}))
    def find(name):
        matches=[t for t in tables if t['name']==name];check(len(matches)==1,'verifier table identity');return matches[0]
    def new_column(name,spec,origin):
        definition={'type':spec} if isinstance(spec,str) else dict(spec)
        check('type' in definition and 'foreignKey' not in definition,'unsupported verifier column')
        return dict(path=name,kind='SQL_COLUMN',spec=definition,nullable=not(definition.get('notNull',False) is True or definition.get('primaryKey',False) is True),provenance=[origin])
    for file in original:
        for fact in file['calls']:
            op=fact['api'];a=fact['args'];w=fact['provenance'];previous=digest();actions=[];owner_table=None
            if op=='createTable':
                check(not any(t['name']==a[0] for t in tables),'verifier create duplicate')
                columns=[new_column(n,s,w) for n,s in a[1].items()]
                tables.append(dict(name=a[0],kind='RELATIONAL_TABLE',columns=columns,primary_key=[c['path'] for c in columns if c['spec'].get('primaryKey') is True],owners=[w],indexes=[]));actions=['CREATE_TABLE']
            elif op=='dropTable':
                target=find(a[0]);removed.append(dict(object=copy.deepcopy(target),drop_provenance=w));tables.remove(target);actions=['DROP_TABLE']
            elif op=='renameTable':
                target=find(a[0]);check(not any(t['name']==a[1] for t in tables),'verifier rename collision');target['name']=a[1];owner_table=target;actions=['RENAME_TABLE']
            elif op in ['addColumn','removeColumn','renameColumn','changeColumn','addIndex','removeIndex']:
                target=find(a[0]);owner_table=target;columns=target['columns'];matching=[c for c in columns if c['path']==a[1]]
                if op=='addColumn':
                    check(not matching,'verifier add duplicate');columns.append(new_column(a[1],a[2],w))
                if op=='removeColumn':
                    check(len(matching)==1,'verifier missing removal');columns.remove(matching[0]);target['primary_key']=[k for k in target['primary_key'] if k!=a[1]]
                    target['indexes']=[ix for ix in target['indexes'] if a[1] not in ix['columns']]
                if op=='renameColumn':
                    check(len(matching)==1 and not any(c['path']==a[2] for c in columns),'verifier rename column')
                    matching[0]['path']=a[2];matching[0]['provenance']+=[w]
                    target['primary_key']=[a[2] if p==a[1] else p for p in target['primary_key']]
                    for ix in target['indexes']:ix['columns']=[a[2] if p==a[1] else p for p in ix['columns']]
                if op=='changeColumn':
                    check(len(matching)==1,'verifier change unknown');c=matching[0];old=c['spec'];new={k:v for k,v in old.items() if k!='defaultValue'}
                    new['notNull']=a[2].get('notNull',False) is True
                    new.update({k:v for k,v in a[2].items() if k in ['type','length','defaultValue','unique']});c.update(spec=new,nullable=not new['notNull']);c['provenance']+=[w]
                if op=='addIndex':
                    check(not any(ix['name']==a[1] for ix in target['indexes']),'verifier duplicate index');check(set(a[2])<={c['path'] for c in columns},'verifier index endpoints')
                    target['indexes'].append(dict(name=a[1],columns=a[2],unique=(a[3] is True if len(a)>3 else False),provenance=w))
                if op=='removeIndex':
                    found=[ix for ix in target['indexes'] if ix['name']==a[1]];check(len(found)==1,'verifier remove index');target['indexes'].remove(found[0])
                actions=[op]
            elif op=='dataOnlyHelper':actions=['DATA_ONLY_HELPER_STATIC_NO_SCHEMA_CHANGE']
            elif op=='runSql':
                if isinstance(a[0],dict):actions=['BOUNDED_DYNAMIC_DML_NO_SCHEMA_CHANGE']
                else:
                    for statement in sql_statements(a[0]):
                        words=statement.split();verb=words[0].upper()
                        if verb in ['SELECT','INSERT','UPDATE','DELETE']:actions.append('DML_OR_QUERY_NO_SCHEMA_CHANGE');continue
                        if verb=='ALTER':
                            check(len(words)==9 and [x.upper() for x in words[:2]]==['ALTER','TABLE'] and [x.upper() for x in words[3:5]]==['ADD','COLUMN'] and [x.upper() for x in words[-2:]]==['NOT','NULL'],'verifier unsupported ALTER')
                            target=find(words[2]);check(words[5] not in [c['path'] for c in target['columns']],'verifier duplicate SQL column');target['columns'].append(new_column(words[5],{'type':words[6],'notNull':True},w));owner_table=target;actions.append('SQL_ADD_COLUMN');continue
                        if verb=='DROP':
                            check(len(words)==3 and words[1].upper()=='TABLE','verifier unsupported drop');tmp=[t for t in temporary if t['name']==words[2]];check(len(tmp)==1,'verifier unbound temporary drop');temporary.remove(tmp[0]);actions.append('DROP_TEMPORARY_QUERY_RESULT');continue
                        if verb=='CREATE' and words[1].upper()=='TEMP':
                            check(words[2].upper()=='TABLE' and words[4].upper()=='AS' and words[5].upper()=='SELECT','verifier temp shape');check(not any(t['name']==words[3] for t in temporary),'verifier duplicate temp')
                            temporary.append(dict(name=words[3],kind='TEMPORARY_QUERY_RESULT',column_universe='QUERY_RESULT_NOT_EXPANDED; excluded from persistent schema',query=statement,provenance=w));actions.append('CREATE_TEMPORARY_QUERY_RESULT');continue
                        check(verb=='CREATE' and (words[1].upper() in ['EXTENSION','TYPE'] or [x.upper() for x in words[1:4]]==['OR','REPLACE','FUNCTION']),'verifier unknown schema SQL')
                        auxiliary.append(dict(sql=statement,provenance=w,kind='NON_TABLE_SCHEMA_DECLARATION'));actions.append('NON_TABLE_SCHEMA_DECLARATION')
            else:raise ValueError('verifier unsupported API '+op)
            if owner_table is not None and w['file_id'] not in [p['file_id'] for p in owner_table['owners']]:owner_table['owners'].append(w)
            history.append(dict(ordinal=len(history),migration=file['path'],operation=op,arguments=a,outcomes=actions,before_sha256=previous,after_sha256=digest(),provenance=w))
    check(not temporary,'verifier surviving temp schema')
    return dict(mode='JS_POSTGRES_58_UP_DECLARATIONS_V1',objects=sorted(tables,key=lambda t:t['name']),relationships=[],trace=history,uncertainty=[],boundary=dict(migration_files=[dict(path=f['path'],file=f['file'],up_witness=f['up_witness'],source_hazards=f['source_hazards']) for f in original],deployed_state='UNKNOWN',execution='NOT_RUN',scope='Three registered first-party directories; lexical unique basename order after source-defined consolidation; outside installed optional migrations excluded',foreign_keys='KNOWN_EMPTY_WITHIN_SUPPORTED_SOURCE_DECLARATION_BOUNDARY; not deployed absence',defaults='db-migrate 0.11.12/base 2.3.1/pg 1.2.2; no invented id/PK/FK; changeColumn resets notNull and drops absent defaultValue',auxiliary_declarations=auxiliary,dropped_table_objects=removed))
