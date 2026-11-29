"""C0-only source-declared DCP evidence; no SQL or target-code execution."""
from __future__ import annotations

import ast
import re
import subprocess

from ..go_adapter.dcp_interpret import parse_changes, parse_create, split_sql
from ..go_adapter.dcp_sqlcheck import create_tables
from .common import binding, read, require, sha, write


def sql_projection(text, witness):
    """Reuse two independent static SQL readers and retain typed key endpoints."""
    clean = re.sub(r'--[^\n]*', '', text)
    tables = []
    transitions = []
    changes = []
    for ordinal, statement in enumerate(split_sql(clean, ';')):
        statement = statement.strip()
        if not statement:
            continue
        table = parse_create(statement)
        if table:
            tables.append(table)
            transitions.append({'ordinal': ordinal, 'kind': 'CREATE_TABLE', 'table': table['name'], 'statement_sha256': sha(statement.encode()), 'provenance': witness})
        elif re.match(r'ALTER\s+TABLE', statement, re.I):
            changes.extend(parse_changes(statement))
            transitions.append({'ordinal': ordinal, 'kind': 'ALTER_TABLE', 'statement': statement, 'provenance': witness})
        elif re.match(r'CREATE\s+(?:UNIQUE\s+)?INDEX', statement, re.I):
            transitions.append({'ordinal': ordinal, 'kind': 'INDEX', 'statement': statement, 'provenance': witness})
        elif re.match(r'DROP\s+TABLE', statement, re.I):
            transitions.append({'ordinal': ordinal, 'kind': 'DROP_RECORDED_NOT_EXECUTED', 'statement': statement, 'provenance': witness})
        else:
            raise ValueError('Unqualified SQL statement: '+statement[:80])
    expected = create_tables(text)
    actual = [{'name': t['name'], 'columns': [c['name'] for c in t['columns']], 'primary_key': t['primary_key'],
               'foreign_keys': [(f['columns'], f['ref_table'], f['ref_columns']) for f in t['foreign_keys']]} for t in tables]
    require(actual == expected, 'independent CREATE TABLE/ordered-key mismatch')
    require(tables and len({t['name'] for t in tables}) == len(tables), 'empty/duplicate source schema')
    by_name = {t['name']: t for t in tables}
    # ALTER endpoint grammar is adopted only for an explicit supported FK clause.
    for transition in transitions:
        if transition['kind'] != 'ALTER_TABLE':
            continue
        sql = transition['statement']
        unique = re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+(?:CONSTRAINT\s+\w+\s+)?UNIQUE\s*\(([^)]+)\)', sql, re.I)
        if unique:
            require(unique[1] in by_name, 'UNIQUE source table missing')
            cols = [c.strip() for c in unique[2].split(',')]
            require(set(cols) <= {c['name'] for c in by_name[unique[1]]['columns']}, 'UNIQUE columns missing')
            by_name[unique[1]]['other_constraints'].append(sql)
            continue
        m = re.fullmatch(r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+(?:CONSTRAINT\s+\w+\s+)?FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+(\w+)\s*\(([^)]+)\)', sql, re.I)
        require(m is not None, 'unsupported ALTER schema transition')
        require(m[1] in by_name, 'ALTER source table missing')
        by_name[m[1]]['foreign_keys'].append({'columns': [x.strip() for x in m[2].split(',')], 'ref_table': m[3], 'ref_columns': [x.strip() for x in m[4].split(',')], 'clause': sql})
    relationships = []
    for t in tables:
        cols = [c['name'] for c in t['columns']]
        require(len(cols) == len(set(cols)) and set(t['primary_key']) <= set(cols), 'column/PK identity')
        for fk in t['foreign_keys']:
            target = by_name.get(fk['ref_table'])
            require(target is not None and fk['ref_columns'] is not None, 'missing explicit FK target')
            require(set(fk['columns']) <= set(cols) and set(fk['ref_columns']) <= {c['name'] for c in target['columns']}, 'FK endpoint column missing')
            require(len(fk['columns']) == len(fk['ref_columns']), 'FK endpoint arity')
            relationships.append({'kind': 'EXPLICIT_SQL_FOREIGN_KEY', 'source': t['name'], 'source_paths': fk['columns'],
                                  'target': fk['ref_table'], 'target_paths': fk['ref_columns'], 'endpoint_status': 'KNOWN_LOCAL',
                                  'provenance': witness, 'physical_constraint': 'SOURCE_DECLARED_NOT_DEPLOYED'})
    return {'producer': 'ADAPTER_PETCLINIC_C0_EXPLICIT_SQL_V1', 'tables': tables, 'relationships': relationships,
            'transitions': transitions, 'source': witness, 'independent_create_check': 'PASS',
            'deployment': 'UNKNOWN_NOT_EXECUTED', 'inferred_defaults': [], 'logical_references': [], 'schema_complete_for_source_literal': True}


def inspect(c, work):
    """Start DCP before matrix preparation and save its observation immediately."""
    lang = c.language
    if lang == 'python':
        fid = next(fid for fid, f in c.files.items() if f['path'].endswith('/models.py'))
        require(len(c.chunks[fid]) == 1, 'models view is not complete')
        raw = c.chunks[fid][0]['bytes']
        tree = ast.parse(raw.decode())  # Inert syntax only; no import or execution.
        tables = []
        foreign_keys = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == '__tablename__' for t in node.targets) and isinstance(node.value, ast.Constant):
                    tables.append({'literal': node.value.value, 'line': node.lineno, 'field': '__tablename__'})
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'ForeignKey':
                if node.args and isinstance(node.args[0], ast.Constant):
                    foreign_keys.append({'literal': node.args[0].value, 'line': node.lineno, 'state': 'EXPLICIT_TARGET_LITERAL_NOT_VALIDATED_ORM_RELATION'})
        result = {'status': 'BLOCKED_EXACT_ORM_RULES', 'owner': 'Adapter source-schema/consumer contract owner',
                  'producer': 'ADAPTER_PETCLINIC_C0_PYTHON_SYNTAX_INVENTORY_V1',
                  'source_file_id': fid, 'source_sha256': sha(raw), 'table_name_literals': tables, 'foreign_key_literals': foreign_keys,
                  'unknown_framework_candidates': len(c.bundle['framework_candidates']),
                  'dependency_metadata': read(c.root / 'RELEASE_INDEX_EN.json')['target_dependency_metadata'],
                  'required': ['Exact already-authorized SQLAlchemy implementation/version for Column key/name and mixin copying rules',
                               'Independently checked ordered inherited columns, explicit association ownership, and logical relationship versus physical FK policy',
                               'Input-only integration of a versioned source-declared contract; do not promote UNKNOWN native candidates'],
                  'reason': 'Flask-SQLAlchemy 3.1.1 is pinned; underlying SQLAlchemy release/defaults are not. Explicit syntax inventory does not prove complete physical columns or ownership.',
                  'emitted_data_json': False}
    else:
        if lang == 'java':
            lock = read(c.root / '_handoff/provenance/subject-lock.json')
            rows = [r for r in read(c.root / '_handoff/provenance/scope-lock.json')['admitted'] if r['relative_path'].endswith(('schema.sql', 'application.properties'))]
            asset_records = []
            sql = None
            for r in rows:
                command = ['git', '-C', lock['source_snapshot_root'], 'show', lock['snapshot_commit']+':'+r['relative_path']]
                payload = subprocess.check_output(command)
                require(sha(payload) == r['sha256'] and len(payload) == r['bytes'], 'pinned Java context asset')
                target = work / 'dcp-assets/java' / r['relative_path']
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
                asset_records.append({'path': str(target), 'original_path': r['relative_path'], 'snapshot_commit': lock['snapshot_commit'], **binding(target), 'recovery_command': command})
                if r['relative_path'].endswith('schema.sql'):
                    # Bound source rule admits CREATE/ALTER/INDEX lines 10-65.
                    sql = b''.join(payload.splitlines(keepends=True)[9:65]).decode('utf-8')
                    witness = {'path': r['relative_path'], 'original_sha256': r['sha256'], 'lines': [10, 65], 'snapshot_commit': lock['snapshot_commit']}
            require(sql is not None, 'selected Java schema not supplied')
            result = sql_projection(sql, witness)
            result['assets'] = asset_records
            result['explicit_annotation_owners'] = []
            for index, annotation in enumerate(c.bundle['annotation_facts']):
                if annotation['annotation_type'].get('descriptor') not in ('jakarta.persistence.Table', 'jakarta.persistence.JoinTable'):
                    continue
                for value in annotation['member_values']:
                    normalized = value['normalized_value']
                    if value['member_name'] == 'name' and value['origin'] == 'EXPLICIT' and normalized.get('literal_kind') == 'STRING':
                        result['explicit_annotation_owners'].append({'table_name': normalized['canonical_value'], 'native_target_id': annotation['target_id'],
                                                                    'file_id': annotation['file_id'], 'annotation_kind': annotation['annotation_type']['descriptor'],
                                                                    'pointer': '/annotation_facts/'+str(index), 'source_span': annotation['span'],
                                                                    'qualification': 'Direct authored ORM declaration; JoinTable is association ownership, not evidence of a new business entity'})
            result['status'] = 'SCHEMA_READY_CONSUMER_INTEGRATION_REQUIRED'
            result['required'] = ['Current data_centric_worker.contracts rejects every Java route; adopt the new typed-endpoint and direct annotation-to-table ownership contract before READY']
            result['owner'] = 'DCP input-facing method integration owner'
        else:
            path_end = '/src/db.js' if lang == 'js' else '/internal/db/db.go'
            fid = next(fid for fid, f in c.files.items() if f['path'].endswith(path_end))
            literals = []
            for chunk in c.chunks[fid]:
                # Both selected languages use complete, uninterpolated raw SQL literals.
                for match in re.finditer(rb'`([^`]*)`', chunk['bytes'], re.S):
                    if b'CREATE TABLE' in match[1].upper():
                        require(b'${' not in match[1], 'interpolated SQL is unsupported')
                        literals.append((match[1].decode('utf-8'), {'file_id': fid, 'path': c.files[fid]['path'], 'start': chunk['start']+match.start(1), 'end': chunk['start']+match.end(1), 'sha256': sha(match[1])}))
            require(len(literals) == 1, 'ambiguous or absent admitted SQL schema literal')
            result = sql_projection(*literals[0])
            result['status'] = 'READY_EXPLICIT_SCHEMA_DIRECT_CREATOR_ABLATION'
            result['owner'] = 'DCP input-facing method integration owner'
            result['required'] = []
            result['adapted_ownership_contract'] = 'DIRECT_SCHEMA_CREATOR_ONLY_V1; exact context creator preserved, zero admitted carrier owners known under this rule; other ownership unknown'
            result['downstream_limits'] = ['All schema tables have no admitted creator carrier. No label/seed is supplied or copied from names or SQL access.',
                                          'All-unseeded behavior requires method-owner review before any execution; data input readiness is not a useful decomposition claim.']
        result['feature_ready'] = lang in ('js', 'go')
        result['ownership'] = 'Schema creator is context; carrier ownership is not inferred from naming, SQL usage, or expected architecture'
    write(work / 'checks' / (lang+'-dcp.json'), result)
    return result
