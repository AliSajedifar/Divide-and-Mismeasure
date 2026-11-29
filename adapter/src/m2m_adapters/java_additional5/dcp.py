"""Bounded source schemas: pinned SQL/MyBatis, JPA logical objects and Morphia.

No ORM, application, SQL statement, migration or database is executed. This
condition is cohort-local; it cannot amend older Java DCP rejection decisions.
"""
from __future__ import annotations

import collections
import re
import xml.etree.ElementTree as ET

from ..go_adapter.dcp_interpret import parse_create, split_sql
from ..go_adapter.dcp_sqlcheck import create_tables
from ..petclinic_c0.common import binding, canonical, read, require, sha, span_pair, write


def value(annotation, name, default=None):
    if annotation is None: return default
    rows = [v for v in annotation['member_values'] if v['member_name'] == name]
    require(len(rows) <= 1, 'duplicate annotation member')
    if not rows: return default
    v = rows[0]['normalized_value']
    if v['kind'] == 'LITERAL': return v['canonical_value']
    if v['kind'] == 'ENUM_CONSTANT': return v['constant_name']
    return v


def annotations(c):
    result = collections.defaultdict(dict)
    for a in c.bundle['annotation_facts']:
        name = a['annotation_type'].get('descriptor', '')
        if name.startswith(('javax.persistence.', 'jakarta.persistence.', 'org.mongodb.morphia.annotations.')):
            kind = name.rsplit('.', 1)[-1]
            require(kind not in result[a['target_id']], 'duplicate persistence annotation')
            result[a['target_id']][kind] = a
    return result


def witness(c, entity, rule='EXPLICIT_DECLARATION'):
    e = c.entities[entity] if isinstance(entity, str) else entity
    return dict(native_id=e['id'], file_id=e['file_id'], path=c.files[e['file_id']]['path'], span=e.get('span'),
                source_sha256=c.files[e['file_id']]['original_hash'], rule=rule)


def asset(work, c, relative):
    path = work/'supplementary'/c.subject/relative
    rows = [r for r in read(work/'supplementary-receipts.json') if r['subject'] == c.subject and r['path'] == relative]
    require(len(rows) == 1 and rows[0]['available'], 'missing exact supplementary bytes: '+relative)
    require(binding(path)['sha256'] == rows[0]['sha256'], 'supplementary evidence changed')
    return path.read_text('utf-8-sig'), rows[0]


def sql_schema(text, source):
    tables = []; transitions = []; changes = []
    clean = re.sub(r'--[^\r\n]*', '', text)
    for i, s in enumerate(split_sql(clean, ';')):
        s = s.strip()
        if not s: continue
        t = parse_create(s)
        if t:
            t.update(source_kind='EXPLICIT_SQL_TABLE', owner_records=[], source=source)
            for col in t['columns']: col.update(name_basis='EXPLICIT_SQL', witness=source)
            tables.append(t); kind = 'CREATE_TABLE'
        elif re.match(r'ALTER\s+TABLE', s, re.I): changes.append(s); kind = 'ALTER_TABLE'
        elif re.match(r'CREATE\s+(?:UNIQUE\s+)?INDEX', s, re.I): kind = 'INDEX'
        elif re.match(r'DROP\s+TABLE', s, re.I): kind = 'DROP_RECORDED_NOT_EXECUTED'
        else: raise ValueError('Unsupported selected SQL statement: '+s[:100])
        transitions.append(dict(ordinal=i, kind=kind, statement=s, witness=source))
    raw_expected = create_tables(text)
    require([dict(name=t['name'], columns=[c['name'] for c in t['columns']], primary_key=t['primary_key'], foreign_keys=[(f['columns'], f['ref_table'], f['ref_columns']) for f in t['foreign_keys']]) for t in tables] == raw_expected, 'independent SQL create/ordered key check')
    by_name = {t['name'].casefold(): t for t in tables}; require(len(by_name) == len(tables), 'SQL table ambiguity')
    for s in changes:
        m = re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+(?:CONSTRAINT\s+\w+\s+)?(PRIMARY\s+KEY|UNIQUE|FOREIGN\s+KEY)\s*\(([^)]+)\)(?:\s+REFERENCES\s+(\w+)\s*\(([^)]+)\))?', s, re.I)
        require(m is not None, 'unsupported selected SQL ALTER')
        t = by_name[m[1].casefold()]; cols = [x.strip() for x in m[3].split(',')]
        if m[2].upper().startswith('PRIMARY'):
            require(not t['primary_key'], 'duplicate SQL PK'); t['primary_key'] = cols
        elif m[2].upper().startswith('FOREIGN'):
            require(m[4] and m[5], 'SQL FK endpoint missing')
            t['foreign_keys'].append(dict(columns=cols, ref_table=m[4], ref_columns=[x.strip() for x in m[5].split(',')], clause=s))
        else: t['other_constraints'].append(s)
    relationships = []
    for t in tables:
        t['primary_key_state'] = 'KNOWN_DECLARED' if t['primary_key'] else 'KNOWN_NOT_DECLARED_IN_SELECTED_SQL'
        for fk in t['foreign_keys']:
            target = by_name[fk['ref_table'].casefold()]
            relationships.append(dict(source=t['name'], source_columns=fk['columns'], target=target['name'], target_columns=fk['ref_columns'],
                                      kind='SOURCE_DECLARED_PHYSICAL_FOREIGN_KEY', endpoint_status='KNOWN_LOCAL', witness=source))
    return tables, relationships, transitions


def owner_type(c, eid):
    seen = set()
    while eid in c.entities and c.entities[eid]['kind'] != 'TYPE':
        require(eid not in seen, 'DCP owner cycle'); seen.add(eid); eid = c.entities[eid].get('owner_id')
    return eid if eid in c.entities else None


def add_owner(table, uid, proof, role):
    row = dict(unit_id=uid, witness=proof, role=role)
    if row not in table['owner_records']: table['owner_records'].append(row)


def jpa_owners(c, tables, aa):
    by_name = {t['name'].casefold(): t for t in tables}
    for eid, kinds in aa.items():
        for kind in ('Table', 'JoinTable', 'TableGenerator'):
            a = kinds.get(kind)
            name = value(a, 'table' if kind == 'TableGenerator' else 'name')
            if name and name.casefold() in by_name:
                add_owner(by_name[name.casefold()], owner_type(c, eid), dict(annotation_id=a['id'], **witness(c, eid)), kind.upper())


def sql_jpa_links(c, tables, aa):
    """Retain inherited keys and derive direct owning references without FK claims."""
    byname={t['name'].casefold():t for t in tables}; mapped={}; inheritance={}; evidence=[]; relations=[]
    for eid,kinds in aa.items():
        name=value(kinds.get('Table'),'name')
        if 'Entity' in kinds and name and name.casefold() in byname:mapped[eid]=byname[name.casefold()]
    for ext in c.bundle['extensions']:
        if ext['namespace'].endswith('staticsemantics'):
            for r in ext['payload']['structural_relations']:
                if r['kind']=='EXTENDS' and r['resolution_status']=='RESOLVED_LOCAL':inheritance[r['source_declaration_id']]=r['resolved_target']
    for tid,table in mapped.items():
        ancestors=[];current=tid
        while current in c.entities:
            require(current not in ancestors,'JPA inheritance cycle');ancestors.append(current);current=inheritance.get(current)
        ids=[e for e in c.entities.values() if e.get('owner_id') in ancestors and 'Id' in aa.get(e['id'],{})]
        evidence.append(dict(kind='JPA_INHERITED_KEY_DECLARATIONS',table=table['name'],entity_id=tid,ancestor_ids=ancestors,
                             declarations=[witness(c,e) for e in ids],sql_primary_key=table['primary_key'],
                             qualification='Source schema establishes columns/order; inherited JPA declarations retained, never a first-PK name lookup'))
    if c.subject=='daytrader':
        field_details={f['entity_id']:f for f in c.bundle['fields']}
        def field_name(table,name):
            matches=[x['name'] for x in table['columns'] if x['name'].casefold()==name.casefold()]
            require(len(matches)==1,'unquoted source column binding absent/ambiguous');return matches[0]
        for eid,kinds in aa.items():
            join=kinds.get('JoinColumn')
            relation=next((k for k in ('OneToOne','ManyToOne') if k in kinds),None)
            if not join or not relation:continue
            source=mapped.get(owner_type(c,eid));target_id=field_details[eid]['declared_type'].get('target',{}).get('stable_id');target=mapped.get(target_id)
            require(source and target,'DayTrader direct owning association target missing')
            local=field_name(source,value(join,'name'));ref=value(join,'referencedColumnName')
            keys=[field_name(target,ref)] if ref else target['primary_key']
            require(len(keys)==1,'DayTrader default referenced key is not uniquely established')
            relations.append(dict(source=source['name'],source_columns=[local],target=target['name'],target_columns=keys,
                                  kind='FRAMEWORK_DERIVED_LOGICAL_REFERENCE',endpoint_status='KNOWN_LOCAL',multiplicity=relation,
                                  referenced_key_basis='EXPLICIT' if ref else 'FRAMEWORK_DERIVED_SINGLE_ID',
                                  witness=dict(annotation_id=join['id'],**witness(c,eid)),physical_FK='NOT_DECLARED_IN_SELECTED_SQL'))
    return evidence,relations


def jpetstore_owners(c, work, tables):
    """Every SQL-referenced table belongs to all exact declaring mapper types.

    Domain result/parameter types are retained as mapping evidence and coowners
    only when the admitted mapper method signature proves the local type. No
    simple-name-only alias guess becomes ownership.
    """
    by_name = {t['name'].casefold(): t for t in tables}; evidence = []
    types = {e.get('qualified_name'): e['id'] for e in c.entities.values() if e['kind'] == 'TYPE' and e.get('qualified_name')}
    for record in read(work/'supplementary-receipts.json'):
        if record['subject'] != c.subject or not record['path'].endswith('Mapper.xml'): continue
        text, proof = asset(work, c, record['path']); tree = ET.fromstring(text)
        namespace = tree.attrib['namespace']; require(namespace in types, 'MyBatis namespace canonical type missing')
        uid = types[namespace]
        for stmt in tree:
            if stmt.tag not in {'select', 'insert', 'update', 'delete'}: continue
            sql = ' '.join(' '.join(stmt.itertext()).split()); used = []
            for tname, table in by_name.items():
                # A bounded exact SQL identifier census, anchored at table positions.
                clauses = re.findall(r'\b(?:FROM|JOIN|UPDATE|INTO)\s+([^\n]+?)(?=\b(?:WHERE|SET|VALUES|ORDER|GROUP|LEFT|RIGHT|INNER|JOIN)\b|$)', sql, re.I)
                names = [part.strip().split()[0].strip('(),') for clause in clauses for part in clause.split(',') if part.strip()]
                if tname in {n.casefold() for n in names}:
                    used.append(table['name']); add_owner(table, uid, dict(resource=proof, statement=stmt.attrib['id']), 'EXPLICIT_MAPPER_SQL_TABLE_ACCESS')
            methods = [e for e in c.entities.values() if e['kind'] == 'EXECUTABLE' and e.get('owner_id') == uid and e['name'] == stmt.attrib['id']]
            require(len(methods) == 1, 'MyBatis statement-to-method join absent/ambiguous')
            method = methods[0]
            local_types = set()
            for ext in c.bundle['extensions']:
                if ext['namespace'].endswith('staticsemantics'):
                    for r in ext['payload']['structural_relations']:
                        source = r['source_declaration_id']
                        if source in c.declarations: source = c.declarations[source].get('owner_id') or c.declarations[source].get('base_entity_id')
                        if source == method['id'] and r['kind'] in {'RETURN_TYPE', 'PARAMETER_TYPE', 'GENERAL_TYPE_REFERENCE'} and r['resolution_status'] == 'RESOLVED_LOCAL':
                            target = c.entities.get(r['resolved_target'])
                            if target and target['kind'] == 'TYPE': local_types.add(target['id'])
            declared = [stmt.attrib[k] for k in ('resultType', 'parameterType') if k in stmt.attrib]
            proven = [tid for tid in local_types if c.entities[tid]['name'] in declared or c.entities[tid].get('qualified_name') in declared]
            for table_name in used:
                for tid in proven: add_owner(by_name[table_name.casefold()], tid, dict(resource=proof, statement=stmt.attrib['id'], method_id=method['id']), 'MAPPER_SIGNATURE_DOMAIN_COOWNER')
            evidence.append(dict(resource=proof['path'], statement=stmt.attrib['id'], mapper_id=uid, method_id=method['id'], tables=used,
                                 declared_types=declared, signature_proven_domain_types=proven, multiple_tables=len(used)>1,
                                 ownership='All mapper table accesses and signature-proven domain coowners; no exclusive-owner inference'))
    return evidence


def java_logical(c, aa, morphia=False):
    """Static default field/property interpretation with native source witnesses."""
    entities = c.entities; fields = {f['entity_id']: f for f in c.bundle['fields']}
    details = {d.get('base_entity_id'): d for d in c.declarations.values() if d.get('base_entity_id')}
    tables = []; type_table = {}; deferred = []; unknown = []; property_evidence = []
    prefix = 'org.mongodb.morphia.annotations.' if morphia else 'javax.persistence.'
    for eid, kinds in aa.items():
        a = kinds.get('Entity')
        if not a or not a['annotation_type']['descriptor'].startswith(prefix): continue
        name = value(a, 'value') if morphia else value(kinds.get('Table'), 'name')
        require(name and isinstance(name, str), 'explicit logical object name missing')
        table = dict(name=name, columns=[], primary_key=[], primary_key_state='UNKNOWN' if morphia else 'KNOWN_DECLARED',
                     owner_records=[dict(unit_id=eid, witness=witness(c, eid), role='PERSISTENCE_ENTITY')],
                     source_kind='MORPHIA_SOURCE_DOCUMENT' if morphia else 'JPA_SOURCE_LOGICAL_TABLE',
                     schema_name=value(kinds.get('Table'), 'schema', ''), foreign_keys=[], other_constraints=[],
                     source=witness(c, eid), access='FIELD', native_entity_id=eid)
        tables.append(table); type_table[eid] = table

    def persistent_members(tid, forced=None):
        members = [e for e in entities.values() if e.get('owner_id') == tid and e['kind'] in {'FIELD', 'EXECUTABLE'}]
        key_members = [e for e in members if {'Id', 'EmbeddedId'} & set(aa.get(e['id'], {}))]
        kinds = {e['kind'] for e in key_members}
        require(len(kinds) <= 1, 'mixed default JPA access')
        mode = forced or ('PROPERTY' if kinds == {'EXECUTABLE'} else 'FIELD')
        result = []
        for e in sorted(members, key=lambda e: span_pair(e['span']) if e.get('span') else (0, 0)):
            anns = aa.get(e['id'], {}); modifiers = [m.lower() for m in details.get(e['id'], {}).get('modifiers', [])]
            if 'static' in modifiers or 'transient' in modifiers or 'Transient' in anns: continue
            if mode == 'FIELD' and e['kind'] == 'FIELD': result.append((e, e['name']))
            if mode == 'PROPERTY' and e['kind'] == 'EXECUTABLE' and (e['name'].startswith('get') or e['name'].startswith('is')):
                detail = next(x for x in c.bundle['executables'] if x['entity_id'] == e['id'])
                if detail['source_parameter_types']: continue
                tail = e['name'][3:] if e['name'].startswith('get') else e['name'][2:]
                if tail: result.append((e, tail if len(tail)>1 and tail[:2].isupper() else tail[0].lower()+tail[1:]))
        property_evidence.append(dict(type_id=tid, access=mode, members=[e['id'] for e, _ in result], key_declarations=[e['id'] for e in key_members]))
        return mode, result

    def target_type(e):
        f = fields.get(e['id'])
        if f: return f['declared_type'].get('target', {}).get('stable_id')
        targets = {r['resolved_target'] for ext in c.bundle['extensions'] if ext['namespace'].endswith('staticsemantics') for r in ext['payload']['structural_relations'] if r['source_declaration_id'] == e['id'] and r['kind'] == 'RETURN_TYPE' and r['resolution_status'] == 'RESOLVED_LOCAL'}
        require(len(targets) <= 1, 'property type ambiguous')
        return next(iter(targets), None)

    def column(table, spelling, e, basis, key=False, annotations_for_member=None):
        # SQL identifier folding is explicit for Plants' unquoted logical schema.
        name = spelling if morphia else spelling.upper()
        existing = next((x for x in table['columns'] if x['name'] == name), None)
        proof = witness(c, e, basis)
        if existing:
            existing['additional_witnesses'].append(proof)
        else:
            anns = annotations_for_member or {}
            table['columns'].append(dict(name=name, source_spelling=spelling, name_basis=basis, native_member_id=e['id'],
                                        declared_type=fields.get(e['id'], {}).get('declared_type_syntax', details.get(e['id'], {}).get('return_type_syntax')),
                                        nullable=dict(state='EXPLICIT_OR_NATIVE_DEFAULT', value=value(anns.get('Column'), 'nullable')) if 'Column' in anns else dict(state='UNKNOWN_NOT_EXECUTED'),
                                        witness=proof, additional_witnesses=[]))
        if key and name not in table['primary_key']: table['primary_key'].append(name)
        return name

    for tid, table in type_table.items():
        mode, members = persistent_members(tid); table['access'] = mode
        for e, attribute in members:
            anns = aa.get(e['id'], {})
            if not morphia and 'EmbeddedId' in anns:
                target = target_type(e); require(target in entities and 'Embeddable' in aa.get(target, {}), 'EmbeddedId target is not an admitted embeddable')
                _, embedded = persistent_members(target, mode)
                for child, child_attr in embedded:
                    child_anns = aa.get(child['id'], {})
                    column(table, value(child_anns.get('Column'), 'name') or child_attr, child,
                           'EXPLICIT_COLUMN' if value(child_anns.get('Column'), 'name') else 'FRAMEWORK_DERIVED_JPA_ATTRIBUTE', True, child_anns)
                continue
            relation = next((k for k in ('ManyToOne', 'OneToOne', 'OneToMany', 'ManyToMany', 'Reference') if k in anns), None)
            if relation and not morphia:
                target = target_type(e); join = anns.get('JoinColumn')
                require(join is not None and target in type_table, 'JPA relationship target/join absent')
                name = value(join, 'name'); require(name, 'default join naming not established')
                local = column(table, name, e, 'EXPLICIT_JOIN_COLUMN', annotations_for_member=anns)
                deferred.append((table, local, type_table[target], value(join, 'referencedColumnName'), e, relation))
                continue
            if relation and morphia:
                unknown.append(dict(kind='MORPHIA_REFERENCE_ENDPOINT_UNKNOWN', native_id=e['id']))
            colann = anns.get('Property') if morphia else anns.get('Column')
            spelling = value(colann, 'value' if morphia else 'name') or attribute
            key = 'Id' in anns
            column(table, spelling, e, 'EXPLICIT_COLUMN' if colann else ('SOURCE_DOCUMENT_FIELD' if morphia else 'FRAMEWORK_DERIVED_JPA_ATTRIBUTE'), key, anns)
        if morphia and table['primary_key']: table['primary_key_state'] = 'KNOWN_EXPLICIT_ID'
        if morphia and not table['primary_key']:
            unknown.append(dict(kind='DOCUMENT_KEY_MAPPING_UNKNOWN', object=table['name'], detail='Authored _id spelling retained as a field; no @Id key semantics invented'))
    relations = []
    for table, local, target, ref, e, multiplicity in deferred:
        targets = [ref.upper()] if ref else target['primary_key']
        require(len(targets) == 1, 'default referenced key must be uniquely established, not first matching PK')
        relations.append(dict(source=table['name'], source_columns=[local], target=target['name'], target_columns=targets,
                             kind='FRAMEWORK_DERIVED_LOGICAL_REFERENCE', endpoint_status='KNOWN_LOCAL', multiplicity=multiplicity,
                             referenced_key_basis='EXPLICIT' if ref else 'FRAMEWORK_DERIVED_SINGLE_ID', witness=witness(c, e)))
    if not morphia:
        generators = {}
        for eid, kinds in aa.items():
            a = kinds.get('TableGenerator')
            if not a: continue
            name, pk, val = (value(a, k) for k in ('table', 'pkColumnName', 'valueColumnName'))
            require(name and pk and val, 'explicit generator schema absent')
            t = generators.setdefault(name, dict(name=name, source_kind='JPA_TABLE_GENERATOR_LOGICAL_OBJECT', columns=[], primary_key=[pk.upper()],
                                                 primary_key_state='FRAMEWORK_DERIVED_GENERATOR_KEY_NOT_ENFORCED_DB_PK', owner_records=[], foreign_keys=[], other_constraints=[], source=witness(c,eid)))
            for spelling in (pk, val):
                if spelling.upper() not in [x['name'] for x in t['columns']]: column(t, spelling, entities[eid], 'EXPLICIT_TABLE_GENERATOR_COLUMN')
            add_owner(t, owner_type(c,eid), dict(annotation_id=a['id'], **witness(c,eid)), 'TABLE_GENERATOR_COOWNER')
        tables.extend(generators.values())
    return tables, relations, unknown, property_evidence


def validate_schema(schema):
    tables = schema['tables']; byname = {t['name']: t for t in tables}
    require(tables and len(byname) == len(tables), 'empty/duplicate logical object')
    for t in tables:
        cols = [x['name'] for x in t['columns']]
        require(cols and len(cols) == len(set(cols)), 'empty/duplicate logical fields')
        require(set(t['primary_key']) <= set(cols), 'primary key missing source field')
    for r in schema['relationships']:
        require(r['source'] in byname and r['target'] in byname, 'DCP missing object endpoint')
        require(r['source_columns'] and len(r['source_columns']) == len(r['target_columns']), 'DCP ordered endpoint arity')
        require(set(r['source_columns']) <= {x['name'] for x in byname[r['source']]['columns']} and set(r['target_columns']) <= {x['name'] for x in byname[r['target']]['columns']}, 'DCP endpoint field absent')


def derive(c, work):
    aa = annotations(c); unknown = []; mappings = []; access = []; transitions = []
    sql_routes = {'jpetstore': 'src/main/resources/database/jpetstore-hsqldb-schema.sql',
                  'daytrader': 'daytrader-ee7-ejb/src/main/resources/META-INF/daytrader.sql',
                  'spring-petclinic': 'src/main/resources/db/h2/schema.sql'}
    if c.subject in sql_routes:
        text, proof = asset(work,c,sql_routes[c.subject]); tables, relations, transitions = sql_schema(text, proof)
        if c.subject == 'jpetstore': mappings = jpetstore_owners(c,work,tables)
        else:
            jpa_owners(c,tables,aa)
            inherited,logical=sql_jpa_links(c,tables,aa);mappings.extend(inherited);relations.extend(logical)
        condition = 'SOURCE_SQL_TYPED_ENDPOINTS_AND_EXPLICIT_JAVA_OWNERS_V1'
        boundary = {'jpetstore':'Exact supplied HSQL source schema with seven pinned MyBatis mappers (eight assets including SQL); no bundled method DB',
                    'daytrader':'Exact EJB daytrader.sql boundary, including keygenejb; alternate deployment schemas excluded. JPA/JDBC access remains source evidence; SQL declares no FKs.',
                    'spring-petclinic':'Default H2 source schema selected by pinned application.properties; MySQL/Postgres alternatives retained separately, never unioned; original monolith only'}[c.subject]
        # Logical JPA associations are retained separately when selected SQL is
        # the closed physical endpoint boundary; they do not become invented FKs.
        for eid,kinds in aa.items():
            for k in ('OneToOne','OneToMany','ManyToOne','ManyToMany'):
                if k in kinds: mappings.append(dict(kind='JPA_LOGICAL_ASSOCIATION_SOURCE', native_id=eid, annotation=k, witness=witness(c,eid), physical_FK_inference=False))
    else:
        tables, relations, unknown, access = java_logical(c, aa, c.subject == 'acemair')
        condition = 'MORPHIA_SOURCE_DOCUMENT_FIELDS_WITH_UNKNOWN_KEYS_V1' if c.subject == 'acemair' else 'JPA_2_1_SOURCE_LOGICAL_OBJECTS_V1'
        boundary = ('Six explicit Morphia @Entity declarations only for document schema. All 69 Java files and WXS remain in code/documents; WXS persistence semantics UNKNOWN because ObjectGrid is unavailable. No cross-store merge.' if c.subject=='acemair' else
                    'Pinned PBW persistence.xml with JPA declarations, embedded key order, transient/static exclusion and explicit generator object. Unquoted logical SQL identifiers canonicalized uppercase, original spellings retained. No deployed DB claim.')
        if c.subject=='acemair': unknown.append(dict(kind='WXS_PERSISTENCE_SCHEMA_UNKNOWN', dependency='ObjectGrid 8.6.0.2 and unknown transitive closure', subject_files_preserved=69))
    schema = dict(condition=condition, subject=c.subject, feature_ready=True, tables=tables, relationships=relations, transitions=transitions,
                  ownership_policy='Exact direct table/entity/association/generator declarations; MyBatis mapper accesses and signature-proven domain coowners. Multiple owners retained; no data-access owner guesses for other code.',
                  source_boundary=boundary, mapping_evidence=mappings, access_evidence=access, unknowns=unknown,
                  deployment='UNKNOWN_NOT_EXECUTED', physical_constraints='SOURCE_DECLARATIONS_ONLY', labels='NOT_SUPPLIED',
                  assets=[r for r in read(work/'supplementary-receipts.json') if r['subject']==c.subject],
                  framework_origins=sorted({a['annotation_type'].get('target',{}).get('origin','UNKNOWN') for a in c.bundle['annotation_facts'] if a['annotation_type'].get('descriptor','').startswith(('javax.persistence.','jakarta.persistence.','org.mongodb.morphia.'))}))
    validate_schema(schema)
    write(work/'checks'/f'{c.subject}-dcp.json',schema)
    return schema


def terminals(schema, axis):
    tids={t['name']:'object:'+sha((schema['subject']+'\0'+t['name']).encode()) for t in schema['tables']}
    cids={(t['name'],col['name']):'field:'+sha((schema['subject']+'\0'+t['name']+'\0'+col['name']).encode()) for t in schema['tables'] for col in t['columns']}
    data={tids[t['name']]:dict(name=t['name'], columns=[dict(col,id=cids[t['name'],col['name']]) for col in t['columns']],
                              primary_key=[cids[t['name'],n] for n in t['primary_key']], primary_key_state=t['primary_key_state'], source_kind=t['source_kind']) for t in schema['tables']}
    relations=[dict(r,id='relationship:'+sha(canonical([schema['subject'],i,r])), source_table=tids[r['source']],target_table=tids[r['target']],
                    source_columns=[cids[r['source'],n] for n in r['source_columns']],target_columns=[cids[r['target'],n] for n in r['target_columns']]) for i,r in enumerate(schema['relationships'])]
    owners=[]
    for uid in axis:
        owned=[tids[t['name']] for t in schema['tables'] if any(o['unit_id']==uid for o in t['owner_records'])]
        owners.append(dict(id=uid,table_ids=owned,state='KNOWN_DIRECT_SOURCE_MAPPING' if owned else 'KNOWN_NO_DIRECT_MAPPING_IN_SELECTED_BOUNDARY',other_ownership='UNKNOWN'))
    return data,list(data),relations,owners


def verify_schema(schema,c,work):
    """Independent source-witness and membership oracle; no writer values as truth."""
    validate_schema(schema)
    require(schema['subject']==c.subject,'schema subject')
    byname={t['name']:t for t in schema['tables']}
    sql=[t for t in schema['tables'] if t['source_kind']=='EXPLICIT_SQL_TABLE']
    if sql:
        proof=sql[0]['source'];text,_=asset(work,c,proof['path']);expected=create_tables(text)
        require([(t['name'],[x['name'] for x in t['columns']]) for t in sql]==[(t['name'],t['columns']) for t in expected],'independent source SQL object/column populations')
        clean=re.sub(r'--[^\r\n]*','',text)
        for t in expected:
            alterations=re.findall(r'ALTER\s+TABLE\s+'+re.escape(t['name'])+r'\s+ADD\s+(?:CONSTRAINT\s+\w+\s+)?PRIMARY\s+KEY\s*\(([^)]+)\)',clean,re.I)
            require(len(alterations)<=1,'ambiguous PK transition')
            pk=[n.strip() for n in alterations[0].split(',')] if alterations else t['primary_key']
            require(byname[t['name']]['primary_key']==pk,'independent ordered primary keys')
        expected_rels=[(t['name'],f[0],f[1],f[2]) for t in expected for f in t['foreign_keys']]
        for m in re.finditer(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+(?:CONSTRAINT\s+\w+\s+)?FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+(\w+)\s*\(([^)]+)\)',clean,re.I):
            expected_rels.append((m[1],[n.strip() for n in m[2].split(',')],m[3],[n.strip() for n in m[4].split(',')]))
        require([(r['source'],r['source_columns'],r['target'],r['target_columns']) for r in schema['relationships'] if r['kind']=='SOURCE_DECLARED_PHYSICAL_FOREIGN_KEY']==expected_rels,'independent SQL ordered endpoints')
        if c.subject=='daytrader':
            aa=annotations(c);fd={f['entity_id']:f for f in c.bundle['fields']}
            table_by_type={eid:value(a.get('Table'),'name') for eid,a in aa.items() if 'Entity' in a}
            candidates={eid:a for eid,a in aa.items() if 'JoinColumn' in a and {'OneToOne','ManyToOne'} & set(a)}
            observed={r['witness']['native_id']:r for r in schema['relationships'] if r['kind']=='FRAMEWORK_DERIVED_LOGICAL_REFERENCE'}
            require(set(candidates)==set(observed),'independent JPA owning-relation inventory')
            for eid,a in candidates.items():
                r=observed[eid];source=table_by_type[c.entities[eid]['owner_id']];target=table_by_type[fd[eid]['declared_type']['target']['stable_id']]
                require((r['source'],r['target'])==(source,target),'independent JPA target type')
                require([x.casefold() for x in r['source_columns']]==[value(a['JoinColumn'],'name').casefold()] and r['target_columns']==byname[target]['primary_key'],'independent direct JPA column endpoints')
    else:
        aa=annotations(c)
        admitted={eid for eid,a in aa.items() if 'Entity' in a}
        require({t['native_entity_id'] for t in schema['tables'] if 'native_entity_id' in t}==admitted,'independent entity inventory')
        for t in schema['tables']:
            if 'native_entity_id' not in t:continue
            tid=t['native_entity_id']; morphia=c.subject=='acemair'
            native_members={e['id']:e for e in c.entities.values() if e.get('owner_id')==tid and e['kind']=='FIELD'}
            eligible=set()
            for eid,e in native_members.items():
                text=e['exact_source_slice'];anns=aa.get(eid,{})
                if re.search(r'\b(static|transient)\b',re.sub(r'/\*.*?\*/','',text,flags=re.S)) or 'Transient' in anns:continue
                if 'EmbeddedId' in anns:
                    fd=next(f for f in c.bundle['fields'] if f['entity_id']==eid);target=fd['declared_type']['target']['stable_id']
                    eligible.update(f['id'] for f in c.entities.values() if f.get('owner_id')==target and f['kind']=='FIELD' and not re.search(r'\bstatic\b',f['exact_source_slice']))
                else:eligible.add(eid)
            observed={col['native_member_id'] for col in t['columns']}|{w['native_id'] for col in t['columns'] for w in col.get('additional_witnesses',[])}
            require(eligible==observed,'independent persistent member inventory')
            for col in t['columns']:
                eid=col['native_member_id'];require(eid in c.entities,'field witness absent')
                require(col['witness']['source_sha256']==c.files[c.entities[eid]['file_id']]['original_hash'],'field source hash')
                a=aa.get(eid,{})
                explicit=value(a.get('Property'),'value') if morphia else value(a.get('Column'),'name') or value(a.get('JoinColumn'),'name')
                expected_name=explicit or c.entities[eid]['name']
                require(col['name']==(expected_name if morphia else expected_name.upper()),'independent persisted field name')
            if morphia:
                ids=[e['name'] for eid,e in native_members.items() if 'Id' in aa.get(eid,{})]
                require(t['primary_key']==ids and (bool(ids)==(t['primary_key_state']=='KNOWN_EXPLICIT_ID')),'explicit Morphia keys versus unknown')
            else:
                expected_key=[]
                for eid,e in sorted(native_members.items(),key=lambda pair:span_pair(pair[1]['span'])):
                    a=aa.get(eid,{})
                    if 'Id' in a:expected_key.append((value(a.get('Column'),'name') or e['name']).upper())
                    if 'EmbeddedId' in a:
                        fd=next(f for f in c.bundle['fields'] if f['entity_id']==eid);target=fd['declared_type']['target']['stable_id']
                        embedded=sorted([f for f in c.entities.values() if f.get('owner_id')==target and f['kind']=='FIELD' and not re.search(r'\bstatic\b',f['exact_source_slice'])],key=lambda f:span_pair(f['span']))
                        expected_key.extend((value(aa.get(f['id'],{}).get('Column'),'name') or f['name']).upper() for f in embedded)
                require(t['primary_key']==expected_key,'independent embedded/Id ordered key')
    for t in schema['tables']:
        for owner in t['owner_records']:require(owner['unit_id'] in c.entities and c.entities[owner['unit_id']]['kind']=='TYPE','owner is not canonical TYPE')
    return dict(status='PASS_SOURCE_WITNESSES',objects=len(schema['tables']),relationships=len(schema['relationships']))


def verify_terminals(root,c):
    """Decode published IDs to source names; never use the writer ID constructor."""
    schema=read(root/'schema.json');data=read(root/'data.json');order=read(root/'table-order.json');owners=read(root/'file-ownership.json');rels=read(root/'relationships.json')
    names={tid:t['name'] for tid,t in data.items()};cols={col['id']:(t['name'],col['name']) for t in data.values() for col in t['columns']}
    require(len(cols)==sum(len(t['columns']) for t in data.values()),'published duplicate DCP field identity')
    observed=[dict(name=names[tid],columns=[col['name'] for col in data[tid]['columns']],primary_key=[cols[x][1] for x in data[tid]['primary_key']],
                   primary_key_state=data[tid]['primary_key_state'],owners=sorted(o['id'] for o in owners if tid in o['table_ids'])) for tid in order]
    wanted=[dict(name=t['name'],columns=[col['name'] for col in t['columns']],primary_key=t['primary_key'],primary_key_state=t['primary_key_state'],
                 owners=sorted({o['unit_id'] for o in t['owner_records']})) for t in schema['tables']]
    require(observed==wanted,'published DCP object/column/key/owner differs from source-verified schema')
    actual=[(names[r['source_table']],[cols[x][1] for x in r['source_columns']],names[r['target_table']],[cols[x][1] for x in r['target_columns']],r['kind']) for r in rels]
    expected=[(r['source'],r['source_columns'],r['target'],r['target_columns'],r['kind']) for r in schema['relationships']]
    require(actual==expected,'published DCP ordered directed endpoints differ from source-verified schema')
    return dict(status='PASS_PUBLISHED_SOURCE_TERMINALS',objects=len(order),relationships=len(rels),coowned_objects=sum(len(t['owners'])>1 for t in observed),
                unknown_keys=sum(t['primary_key_state']=='UNKNOWN' for t in observed))
