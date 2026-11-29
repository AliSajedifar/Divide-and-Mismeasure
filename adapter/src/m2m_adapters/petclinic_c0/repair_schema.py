"""C0-only source schemas. No subject, ORM, migration or database execution."""
from __future__ import annotations

import ast
import copy
from pathlib import Path

from .common import binding, canonical, read, require, sha, span_pair
from .dcp import sql_projection

PYTHON_RULES = {
    'identity': 'PETCLINIC_SQLALCHEMY_2_0_52_STATIC_DECLARATIONS_V1',
    'version_basis': 'Hash-authenticated release scope authority petclinic-python/README.md lines 10-14; recorded environment, not a fully locked dependency resolution',
    'attribute_column': 'An unnamed db.Column assigned to a declarative attribute takes that exact attribute key as name/key; an explicit string name wins.',
    'mixin': 'For this bounded single-local-base chain, declared Column objects are copied into the registered db.Model subclass; the base itself is not a table.',
    'column_order': 'Adapter canonical order: ancestor declarations before descendant declarations, each in original source order. This is not an assertion of ORM runtime column order.',
    'foreign_keys': 'Only explicit db.ForeignKey literals and explicit ForeignKeyConstraint ordered pairs produce physical source-declared FK records; relationship is logical only.',
    'defaults': 'Only literal primary_key=True marks a PK. Nullable/server/default execution values are not guessed; supplied expressions are retained unevaluated.',
    'runtime': 'NOT_EXECUTED; actual environment installation, deployed schema, runtime ordering and dynamic defaults are not established',
    'framework_source': 'Not imported or executed; no vendor source installed/downloaded. This is an Adapter-owned bounded interpretation of the pinned declarative syntax, not native Parser enrichment.'}


def _path(node):
    if isinstance(node, ast.Name): return node.id
    if isinstance(node, ast.Attribute): return _path(node.value)+'.'+node.attr
    return None


def _literal(node):
    require(isinstance(node, ast.Constant) and isinstance(node.value, (str, bool, int, float, type(None))), 'nonliteral required schema value')
    return node.value


def python_source_schema(raw, file_id, source_hash, class_units, registered_ids, admitted_ranges):
    """Interpret only the constructs present in the bound models module and fixtures."""
    require(sha(raw) == source_hash, 'Python schema source identity')
    lines=raw.splitlines(keepends=True); starts=[0]
    for line in lines: starts.append(starts[-1]+len(line))
    tree=ast.parse(raw.decode('utf-8'))

    def witness(node, rule='SOURCE_LITERAL'):
        low=starts[node.lineno-1]+node.col_offset
        high=starts[node.end_lineno-1]+node.end_col_offset
        require(any(a <= low and high <= b for a,b in admitted_ranges), 'schema declaration crosses an excluded source segment')
        return {'file_id':file_id,'start':low,'end':high,'sha256':sha(raw[low:high]),'source_sha256':source_hash,'rule':rule}

    def assignment(node):
        require(isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name),'unsupported schema assignment')
        return node.targets[0].id,node.value

    def column(call, attribute=None):
        require(_path(call.func)=='db.Column','unsupported column constructor')
        args=list(call.args); explicit=bool(args and isinstance(args[0],ast.Constant) and isinstance(args[0].value,str))
        name=_literal(args.pop(0)) if explicit else attribute
        require(isinstance(name,str) and name,'column name absent')
        kwargs={k.arg:k.value for k in call.keywords}
        require(None not in kwargs and set(kwargs)<={'primary_key','nullable','default','server_default','unique','index','name','key'},'unsupported column keyword')
        require('name' not in kwargs and 'key' not in kwargs,'explicit Column name/key keyword requires its own qualified rule')
        types=[]; foreign=[]
        for arg in args:
            path=_path(arg.func) if isinstance(arg,ast.Call) else _path(arg)
            if path=='db.ForeignKey':
                require(len(arg.args)==1 and not arg.keywords,'unsupported ForeignKey options')
                target=_literal(arg.args[0]); require(isinstance(target,str) and len(target.split('.'))==2,'explicit two-part FK endpoint required')
                foreign.append({'target_table':target.split('.')[0],'target_columns':[target.split('.')[1]],'source_columns':[name],'witness':witness(arg)})
            else:
                require(path in {'db.Integer','db.String','db.Date'},'unqualified column type')
                require(not isinstance(arg,ast.Call) or not arg.keywords,'unqualified type arguments')
                types.append({'constructor':path,'arguments':[_literal(x) for x in arg.args] if isinstance(arg,ast.Call) else [],'basis':'EXPLICIT_SOURCE_TYPE'})
        require(len(types)==1,'column type absent/ambiguous')
        pk=_literal(kwargs['primary_key']) if 'primary_key' in kwargs else False
        require(isinstance(pk,bool),'nonboolean PK')
        return {'name':name,'attribute_key':attribute or name,'name_basis':'EXPLICIT_LITERAL' if explicit else 'FRAMEWORK_DECLARATIVE_ATTRIBUTE_NAME',
                'type':types[0],'primary_key':pk,'primary_key_basis':'EXPLICIT_LITERAL' if 'primary_key' in kwargs else 'NO_PK_DECLARATION',
                'nullable':{'state':'EXPLICIT','value':_literal(kwargs['nullable'])} if 'nullable' in kwargs else {'state':'UNSPECIFIED_NOT_INFERRED'},
                'declared_options':{k:ast.unparse(v) for k,v in kwargs.items() if k not in ('primary_key','nullable')},
                'witness':witness(call,'SOURCE_LITERAL' if explicit else PYTHON_RULES['identity']), 'foreign_keys':foreign}

    classes={n.name:n for n in tree.body if isinstance(n,ast.ClassDef)}
    require(len(classes)==sum(isinstance(n,ast.ClassDef) for n in tree.body),'duplicate class spelling in bounded module')
    table_nodes=[]; association_symbols={}; class_tables={}; logical=[]
    for node in tree.body:
        if isinstance(node,ast.Assign) and isinstance(node.value,ast.Call) and _path(node.value.func)=='db.Table':
            symbol,call=assignment(node); require(call.args and not call.keywords,'unsupported table form')
            name=_literal(call.args[0]); require(isinstance(name,str),'literal table name required')
            cols=[column(arg) for arg in call.args[1:] if isinstance(arg,ast.Call) and _path(arg.func)=='db.Column']
            require(len(cols)==len(call.args)-1 and cols,'lost table argument/column')
            table_nodes.append((node,{'name':name,'columns':cols,'source_kind':'EXPLICIT_ASSOCIATION_TABLE','registration':witness(node),'owner_records':[],'constraints':[]}))
            association_symbols[symbol]=name
        elif isinstance(node,ast.ClassDef):
            names=[s for s in node.body if isinstance(s,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='__tablename__' for t in s.targets)]
            if not names: continue
            require(len(names)==1 and any(_path(b)=='db.Model' for b in node.bases),'registration must directly include db.Model and one table literal')
            _,value=assignment(names[0]); name=_literal(value); require(isinstance(name,str),'literal __tablename__ required')
            require(node.name in registered_ids and node.name in class_units,'registered class native binding absent')
            class_tables[node.name]=name

            def collect(cls,stack=()):
                require(cls.name not in stack,'cyclic mixin chain')
                local=[b for b in cls.bases if _path(b)!='db.Model']
                require(len(local)<=1 and all(isinstance(b,ast.Name) and b.id in classes for b in local),'unqualified multiple/external inheritance')
                inherited=collect(classes[local[0].id],stack+(cls.name,)) if local else []
                result=copy.deepcopy(inherited)
                for stmt in cls.body:
                    if isinstance(stmt,ast.Assign) and isinstance(stmt.value,ast.Call) and _path(stmt.value.func)=='db.Column':
                        attribute,call=assignment(stmt)
                        require(attribute not in {c['attribute_key'] for c in result},'column override requires separate qualification')
                        col=column(call,attribute); col['declaration_class']=cls.name
                        col['inherited_from_context']=cls.name!=node.name
                        result.append(col)
                return result

            cols=collect(node); constraints=[]
            for stmt in node.body:
                if isinstance(stmt,ast.Assign):
                    attr,val=assignment(stmt)
                    if attr=='__table_args__':
                        require(isinstance(val,ast.Tuple),'table arguments must be tuple')
                        for arg in val.elts:
                            require(isinstance(arg,ast.Call),'unsupported table argument')
                            kind=_path(arg.func)
                            if kind=='db.UniqueConstraint':
                                constraints.append({'kind':'UNIQUE','columns':[_literal(x) for x in arg.args],'name':next((_literal(k.value) for k in arg.keywords if k.arg=='name'),None),'witness':witness(arg)})
                            elif kind=='db.ForeignKeyConstraint':
                                require(len(arg.args)==2 and all(isinstance(x,(ast.List,ast.Tuple)) for x in arg.args),'ordered FK constraint arguments')
                                localcols=[_literal(x) for x in arg.args[0].elts]; remote=[_literal(x).split('.') for x in arg.args[1].elts]
                                require(remote and all(len(x)==2 for x in remote) and len({x[0] for x in remote})==1,'mixed/missing composite target')
                                constraints.append({'kind':'FOREIGN_KEY','source_columns':localcols,'target_table':remote[0][0],'target_columns':[x[1] for x in remote],'witness':witness(arg)})
                            else: raise ValueError('unqualified table constraint '+str(kind))
                    elif isinstance(val,ast.Call) and _path(val.func)=='db.relationship':
                        require(val.args and isinstance(val.args[0],ast.Constant),'logical target must be literal')
                        secondary=next((k.value for k in val.keywords if k.arg=='secondary'),None)
                        logical.append({'owner_class':node.name,'attribute':attr,'target_class':_literal(val.args[0]),'secondary_symbol':_path(secondary) if secondary else None,'kind':'LOGICAL_ORM_RELATIONSHIP_NOT_FK','witness':witness(val)})
            table_nodes.append((node,{'name':name,'columns':cols,'source_kind':'REGISTERED_DECLARATIVE_MODEL','registration':witness(names[0]),'native_registration_id':registered_ids[node.name],
                                      'owner_records':[{'unit_id':class_units[node.name],'native_id':registered_ids[node.name],'kind':'DIRECT_MODEL_REGISTRATION','witness':witness(names[0])}], 'constraints':constraints}))
    table_nodes.sort(key=lambda pair:(pair[0].lineno,pair[0].col_offset))
    tables=[t for _,t in table_nodes]; names={t['name']:t for t in tables}
    require(tables and len(names)==len(tables),'empty/duplicate table identity')
    for rel in logical:
        require(rel['target_class'] in class_tables,'logical target registration unresolved')
        if rel['secondary_symbol']:
            require(rel['secondary_symbol'] in association_symbols,'secondary symbol unresolved')
            names[association_symbols[rel['secondary_symbol']]]['owner_records'].append({'unit_id':class_units[rel['owner_class']],'native_id':registered_ids[rel['owner_class']], 'kind':'EXPLICIT_ASSOCIATION_SECONDARY_REFERENCE','witness':rel['witness']})
    relationships=[]
    for table in tables:
        cols=table['columns']; cnames=[c['name'] for c in cols]
        require(cols and len(cnames)==len(set(cnames)),'empty/duplicate columns')
        table['primary_key']=[c['name'] for c in cols if c['primary_key']]
        for constraint in table['constraints']:
            if constraint['kind']=='UNIQUE': require(set(constraint['columns'])<=set(cnames),'unknown UNIQUE column')
        fks=[fk for c in cols for fk in c['foreign_keys']]+[x for x in table['constraints'] if x['kind']=='FOREIGN_KEY']
        for fk in fks:
            require(fk['target_table'] in names,'unknown FK table endpoint')
            require(len(fk['source_columns'])==len(fk['target_columns']) and fk['source_columns'],'FK arity')
            require(set(fk['source_columns'])<=set(cnames),'unknown local FK column')
            require(set(fk['target_columns'])<={c['name'] for c in names[fk['target_table']]['columns']},'unknown remote FK column')
            relationships.append({'source':table['name'],'source_columns':fk['source_columns'],'target':fk['target_table'],'target_columns':fk['target_columns'],
                                  'kind':'SOURCE_DECLARED_PHYSICAL_FOREIGN_KEY','endpoint_status':'KNOWN_LOCAL_UNDER_DECLARED_RULES','witness':fk['witness']})
    return {'producer':PYTHON_RULES['identity'],'rules':PYTHON_RULES,'tables':tables,'relationships':relationships,'logical_references':logical,
            'deployment':'UNKNOWN_NOT_EXECUTED','runtime_column_order':'NOT_CLAIMED','unknown_framework_candidates':'UNCHANGED_NATIVE_UNKNOWN',
            'ownership_policy':'Direct model registration plus explicit secondary association reference; no naming or usage heuristic; all coowners retained'}


def java_source_schema(c, p, evidence_root):
    assets=evidence_root/'dcp-assets/java'
    lock=read(c.root/'_handoff/provenance/scope-lock.json')
    admitted=[r for r in lock['admitted'] if r['relative_path'].endswith(('schema.sql','application.properties'))]
    records=[]; schema=None
    for row in admitted:
        path=assets/row['relative_path']; require(binding(path)=={'bytes':row['bytes'],'sha256':row['sha256']},'Java exact admitted context asset')
        records.append({'published_source':str(path),'scope_record':row,**binding(path)})
        if row['relative_path'].endswith('schema.sql'):
            text=b''.join(path.read_bytes().splitlines(keepends=True)[9:65]).decode()
            schema=sql_projection(text,{'path':row['relative_path'],'sha256':row['sha256'],'lines':[10,65]})
    require(schema is not None,'admitted SQL absent')
    unit_ids={u['id'] for u in p['units']}; parents={e['id']:e.get('owner_id') for e in c.entities.values()}
    names={t['name']:t for t in schema['tables']}
    for table in schema['tables']:
        table['owner_records']=[]
        for col in table['columns']: col['name_basis']='EXPLICIT_DDL'; col['type_basis']='EXPLICIT_DDL_DECLARATION'
    for i,a in enumerate(c.bundle['annotation_facts']):
        if a['annotation_type'].get('descriptor') not in ('jakarta.persistence.Table','jakarta.persistence.JoinTable'): continue
        uid=a['target_id']; visited=set()
        while uid and uid not in unit_ids:
            require(uid not in visited,'annotation owner cycle'); visited.add(uid); uid=parents.get(uid)
        if not uid: continue
        for value in a['member_values']:
            v=value['normalized_value']
            if value['member_name']=='name' and value['origin']=='EXPLICIT' and v.get('literal_kind')=='STRING':
                name=v['canonical_value']; require(name in names,'annotation table not in admitted schema')
                names[name]['owner_records'].append({'unit_id':uid,'native_id':a['target_id'],'kind':a['annotation_type']['descriptor'],'witness':{'pointer':'/annotation_facts/'+str(i),'span':a['span'],'file_id':a['file_id']}})
    schema['relationships']=[{'source':r['source'],'source_columns':r['source_paths'],'target':r['target'],'target_columns':r['target_paths'],'kind':'SOURCE_DECLARED_PHYSICAL_FOREIGN_KEY','endpoint_status':'KNOWN_LOCAL_UNDER_DECLARED_RULES','witness':r['provenance']} for r in schema['relationships']]
    schema.update(assets=records,ownership_policy='Direct explicit Table/JoinTable annotation joined through exact native target ownership; coownership retained; no label copying')
    return schema
