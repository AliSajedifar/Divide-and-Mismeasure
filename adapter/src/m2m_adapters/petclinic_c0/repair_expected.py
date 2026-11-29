"""Source-first checks for repaired schemas, independent of repair_schema writers."""
import ast
import re
from .common import require, sha
from ..go_adapter.dcp_sqlcheck import create_tables


def python_expected(raw, class_units):
    tree=ast.parse(raw.decode()); types={n.name:n for n in tree.body if isinstance(n,ast.ClassDef)}
    is_call=lambda n,name:isinstance(n,ast.Call) and ast.unparse(n.func)==name
    assigns=lambda cls:[n for n in cls.body if isinstance(n,ast.Assign)]
    registrants={n.name:next((s.value.value for s in assigns(n) if any(isinstance(x,ast.Name) and x.id=='__tablename__' for x in s.targets)),None) for n in types.values()}
    registrants={k:v for k,v in registrants.items() if v is not None}
    output=[]; fks=[]; association_refs={}
    for cls in types.values():
        if cls.name not in registrants: continue
        for stmt in assigns(cls):
            if is_call(stmt.value,'db.relationship'):
                for kw in stmt.value.keywords:
                    if kw.arg=='secondary': association_refs.setdefault(kw.value.id,[]).append(class_units[cls.name])
    for node in tree.body:
        if isinstance(node,ast.Assign) and is_call(node.value,'db.Table'):
            name=node.value.args[0].value; cols=[]; keys=[]
            for col in node.value.args[1:]:
                require(is_call(col,'db.Column'),'unexpected independent association column')
                cn=col.args[0].value; cols.append(cn)
                if any(k.arg=='primary_key' and k.value.value is True for k in col.keywords): keys.append(cn)
                for arg in col.args:
                    if is_call(arg,'db.ForeignKey'):
                        target,remote=arg.args[0].value.split('.'); fks.append((name,[cn],target,[remote]))
            output.append({'name':name,'columns':cols,'primary_key':keys,'owners':sorted(set(association_refs.get(node.targets[0].id,[])))})
        elif isinstance(node,ast.ClassDef) and node.name in registrants:
            name=registrants[node.name]; lineage=[]; current=node
            while True:
                require(current.name not in [x.name for x in lineage],'independent inheritance cycle')
                lineage.append(current)
                bases=[b.id for b in current.bases if isinstance(b,ast.Name)]
                if not bases: break
                require(len(bases)==1 and bases[0] in types,'independent unsupported ancestry')
                current=types[bases[0]]
            cols=[]; keys=[]
            for ancestor in reversed(lineage):
                for stmt in assigns(ancestor):
                    if not is_call(stmt.value,'db.Column'): continue
                    call=stmt.value; literal=call.args and isinstance(call.args[0],ast.Constant) and isinstance(call.args[0].value,str)
                    cn=call.args[0].value if literal else stmt.targets[0].id
                    cols.append(cn)
                    if any(k.arg=='primary_key' and k.value.value is True for k in call.keywords): keys.append(cn)
                    for arg in call.args:
                        if is_call(arg,'db.ForeignKey'):
                            target,remote=arg.args[0].value.split('.'); fks.append((name,[cn],target,[remote]))
            for stmt in assigns(node):
                if stmt.targets[0].id=='__table_args__':
                    for call in stmt.value.elts:
                        if is_call(call,'db.ForeignKeyConstraint'):
                            local=[a.value for a in call.args[0].elts]; remote=[a.value.split('.') for a in call.args[1].elts]
                            fks.append((name,local,remote[0][0],[x[1] for x in remote]))
            output.append({'name':name,'columns':cols,'primary_key':keys,'owners':[class_units[node.name]]})
    return output,fks


def java_expected(c, axis, sql):
    tables=create_tables(sql)
    table_map={t['name']:t for t in tables}
    for source,local,target,remote in re.findall(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+CONSTRAINT\s+\w+\s+FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+(\w+)\s*\(([^)]+)\)',sql,re.I):
        table_map[source]['foreign_keys'].append(([v.strip() for v in local.split(',')],target,[v.strip() for v in remote.split(',')]))
    owned={name:set() for name in table_map}
    for fact in c.bundle['annotation_facts']:
        if fact['annotation_type'].get('descriptor') not in ['jakarta.persistence.Table','jakarta.persistence.JoinTable']: continue
        target=c.entities[fact['target_id']]
        while target['id'] not in axis and target.get('owner_id') in c.entities:
            target=c.entities[target['owner_id']]
        if target['id'] not in axis: continue
        for member in fact['member_values']:
            if member['member_name']=='name' and member['origin']=='EXPLICIT':
                name=member['normalized_value']['canonical_value']; require(name in owned,'independent annotation name not in SQL')
                owned[name].add(target['id'])
    return ([{'name':t['name'],'columns':t['columns'],'primary_key':t['primary_key'],'owners':sorted(owned[t['name']])} for t in tables],
            [(t['name'],local,remote_table,remote_cols) for t in tables for local,remote_table,remote_cols in t['foreign_keys']])


def check_schema(schema, expected_tables, expected_relationships):
    actual=[{'name':t['name'],'columns':[c['name'] for c in t['columns']],'primary_key':t['primary_key'], 'owners':sorted({r['unit_id'] for r in t['owner_records']})} for t in schema['tables']]
    require(actual==expected_tables,'independent table/column/ordered-key/owner mismatch')
    relationships=[(r['source'],r['source_columns'],r['target'],r['target_columns']) for r in schema['relationships']]
    require(relationships==expected_relationships,'independent typed FK endpoint/order mismatch')
    names={t['name']:{c['name'] for c in t['columns']} for t in schema['tables']}
    for source,local,target,remote in relationships:
        require(target in names and set(local)<=names[source] and set(remote)<=names[target] and len(local)==len(remote),'independent invalid endpoint')
    return {'status':'PASS_SOURCE_FIRST_SCHEMA','tables':len(actual),'columns':sum(len(t['columns']) for t in actual),'physical_foreign_keys':len(relationships),
            'direct_owner_records':sum(len(t['owner_records']) for t in schema['tables']),'canonical_schema_sha256':sha(str((actual,relationships)).encode()),'native_framework_statuses':'UNCHANGED','runtime_schema':'NOT_EXECUTED'}
