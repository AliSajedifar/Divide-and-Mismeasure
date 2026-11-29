"""Real immutable artifacts and independent readback; no model-facing metadata text."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from ..core.serialization import read_adjacency_npz, read_parquet_matrix, write_adjacency_npz, write_csv, write_jsonl, write_npy, write_ordered_json, write_parquet
from .common import CONDITION, binding, canonical, read, require, sha, write


SUBJECTS = {'java': 'petclinic-cross-language-public/java/c0', 'js': 'petclinic-js-c0-source-view-v1', 'python': 'petclinic-python', 'go': 'petclinic-go'}


def role_names(language, method):
    prefix = 'file' if language == 'go' else 'class'
    if method == 'rldec':
        return {prefix+'_interactions.parquet': 'R', prefix+'_tfidf.parquet': 'T',
                ('file_semantic_similarity.parquet' if language == 'go' else 'class_word_count.parquet'): 'S'}
    if method == 'msextractor':
        return {prefix+'_calls.parquet': 'C', prefix+'_tfidf.parquet': 'T'}
    if method == 'mo2om':
        return {('module_calls.parquet' if language == 'python' else 'file_calls.parquet'): 'C'}
    return {}


def members(root):
    return {p.relative_to(root).as_posix(): binding(p) for p in sorted(root.rglob('*')) if p.is_file() and p.name not in ('manifest.json', 'verification-receipt.json')}


def emit(root, method, c, p, schema, exposure, implementation, native_binding):
    root.mkdir(parents=True, exist_ok=False)
    op = method == 'magnet'
    units = p['nodes'] if op else p['units']
    docs = p['op_documents'] if op else p['documents']
    axis = [u['entity_id'] if op else u['id'] for u in units]
    docname = 'operation-documents.jsonl' if op else ('unit-documents.jsonl' if c.language == 'go' and method in ('mo2om', 'monoembed') else 'source-documents.jsonl')
    write_jsonl(root / 'unit-map.jsonl', units)
    write_jsonl(root / 'native-to-unit.jsonl', p['mapping'])
    write_jsonl(root / docname, docs)
    write_jsonl(root / 'evidence-dispositions.jsonl', p['ledger'])
    write_jsonl(root / 'relation-contributions.jsonl', p['contributions'])
    write_jsonl(root / 'operation-occurrences.jsonl', p['op_edges'])
    write_jsonl(root / 'lexical-contributors.jsonl', p['token_sources'])
    write(root / 'observation.json', p['observation'])
    write(root / 'exposure-contract.json', exposure)
    write(root / 'native-input-binding.json', native_binding)
    write(root / 'implementation-binding.json', implementation)
    contract = {'format': 'PETCLINIC_C0_ADAPTED_INPUT_V1', 'method': method, 'language': c.language,
                'condition': CONDITION, 'treatment': exposure['methods'][method]['treatment'],
                'native_subject_id': SUBJECTS[c.language], 'destination_alias': 'petclinic-c0',
                'unit_kind': 'EXECUTABLE' if op else exposure['unit_policy'][c.language], 'documents': docname,
                'axis': 'unit-map.jsonl', 'dtype': 'float64', 'input_only': True,
                'comparison': 'UNQUALIFIED', 'mandatory': exposure['methods'][method]['mandatory'],
                'roles': {docname: 'FEATURE_EXACT_SEGMENT_TEXT', 'unit-map.jsonl': 'IDENTITY_NOT_TEXT',
                          'native-to-unit.jsonl': 'PROVENANCE_NOT_FEATURE', 'evidence-dispositions.jsonl': 'RAW_STRENGTH_AND_LOSS_NOT_TEXT',
                          'relation-contributions.jsonl': 'NUMERICAL_CONTRIBUTION_PROVENANCE', 'operation-occurrences.jsonl': 'ORIGINAL_DIRECTION_MULTIPLICITY',
                          'lexical-contributors.jsonl': 'TEXT_PROVENANCE_NOT_ADDITIONAL_TOKENS'},
                'consumer_owned': ['model features', 'clustering/selector', 'metrics', 'experiment authorization'],
                'RLDec_pause': 'REMAINS_PAUSED', 'original_native_readiness': 'NOT_ESTABLISHED_BY_ADAPTED_INPUT'}
    if method in ('rldec', 'msextractor', 'hierdec'):
        write(root / 'vocabulary-manifest.json', p['vocabulary'])
    for name, key in role_names(c.language, method).items():
        cols = p['vocabulary']['terms'] if key == 'T' else axis
        write_parquet(root / name, p[key], axis, cols)
        contract['roles'][name] = {'R': 'DIRECTED_RAW_COMBINED_COUNTS', 'C': 'DIRECTED_RAW_CALL_COUNTS', 'T': 'RAW_TF_SMOOTHED_IDF_ROW_L2_TERM_VECTORS', 'S': 'FILTERED_TFIDF_DOT_SIMILARITY_NOT_WORD_COUNTS'}[key]
    if method == 'hierdec':
        write_npy(root / 'structural/class_calls.npy', p['C'])
        write_npy(root / 'semantic/class_tfidf.npy', p['T'])
        for kind in ('structural', 'semantic'):
            write(root / kind / 'class_names.json', axis)
        write(root / 'hierdec-input.json', {'granularity': {'java': 'TYPE', 'python': 'MODULE', 'go': 'FILE', 'js': 'PHYSICAL_SOURCE'}[c.language], 'atoms': axis,
                                           'structural': 'structural/class_calls.npy', 'semantic': 'semantic/class_tfidf.npy', 'dynamic_modality': 'NOT_SUPPLIED_STATIC_ADAPTATION'})
    elif method == 'magnet':
        fields = ['ordinal', 'alias', 'entity_id', 'unit_id', 'file_id', 'owner_id', 'native_kind', 'context_id']
        write_csv(root / 'nodes.csv', [{k: n[k] for k in fields} for n in p['nodes']], fields)
        write_adjacency_npz(root / 'adjacency.npz', p['A'])
        write(root / 'adapted-runner-contract.json', {'condition': 'PETCLINIC_C0_STATIC_ADJACENCY_DOCUMENT_ABLATION_V1', 'adjacency': 'adjacency.npz', 'documents': docname,
                                                    'features': None, 'learned_features_status': 'NOT_SUPPLIED', 'native_selector_status': 'NOT_RUN_NOT_READY',
                                                    'graph': 'binary symmetric zero diagonal; direction/multiplicity/self occurrences retained separately',
                                                    'signatures': 'No fabricated complete signature sets; native details remain in Parser copy', 'isolate_policy': 'RETAIN'})
    elif method == 'monoembed':
        if c.language != 'go':
            # Real manifest-driven locator; native IDs stay separate from encoder content.
            docpath = 'analysis/'+SUBJECTS[c.language]+'/typeData.json'
            write_ordered_json(root / docpath, [{'serviceName': 'NO_NAME_FOUND_0', 'fullName': d['id'], 'content': d['content']} for d in docs])
            contract['documents'] = docpath
            contract['roles'][docpath] = 'FEATURE_EXACT_SEGMENT_TEXT_WITH_ID_METADATA'
    elif method == 'data-centric':
        require(schema and schema['feature_ready'], 'DCP feature contract missing')
        tables = schema['tables']; table_ids = {t['name']: 'table:'+sha(t['name'].encode()) for t in tables}
        column_ids = {(t['name'], col['name']): 'column:'+sha((t['name']+'\0'+col['name']).encode()) for t in tables for col in t['columns']}
        data = {t['name']: {'columns': [col['name'] for col in t['columns']], 'primaryKey': t['primary_key'],
                          'foreignKeys': list(dict.fromkeys(col for fk in t['foreign_keys'] for col in fk['columns']))} for t in tables}
        write_ordered_json(root / 'data.json', data)
        write(root / 'schema.json', schema)
        contract['ownership_condition'] = schema['adapted_ownership_contract']
        contract['all_unseeded'] = True
        if c.language == 'js':
            write(root / 'table-order.json', [t['name'] for t in tables])
            write(root / 'relationships.json', schema['relationships'])
            write(root / 'source-view-manifest.json', [{'alias': d['alias'], 'file_id': d['file_id'], 'path': d['path'], 'schema_objects': [], 'ownership_state': 'KNOWN_NO_DIRECT_CREATOR_IN_CARRIER'} for d in docs])
            # Current DCP reader's existing field vocabulary. Only admitted authored contributions get this terminal.
            write_jsonl(root / 'invocation-dispositions.jsonl', [{'id': r['id'], 'disposition': 'STATIC_DECLARATION_SUPPORTED',
                                                               'file_id': c.entities[r['source_native_id']]['file_id'],
                                                               'target_file_id': c.entities[r['target_native_id']]['file_id']} for r in p['contributions'] if r['call_channel']])
        else:
            write(root / 'table-order.json', [{'table_id': table_ids[t['name']], 'name': t['name']} for t in tables])
            write(root / 'file-ownership.json', [{'unit_id': d['unit_id'], 'table_ids': [], 'state': 'KNOWN_NO_DIRECT_CREATOR_IN_CARRIER'} for d in docs])
            write(root / 'relationships.json', {'relationships': [{'relationship_id': 'fk:'+sha(canonical(r)), 'source_table_id': table_ids[r['source']],
                                                                  'target_table_id': table_ids[r['target']], 'source_column_ids': [column_ids[(r['source'], col)] for col in r['source_paths']],
                                                                  'target_column_ids': [column_ids[(r['target'], col)] for col in r['target_paths']],
                                                                  'local_columns': r['source_paths'], 'target_columns': r['target_paths'], 'kind': r['kind'], 'provenance': r['provenance']} for r in schema['relationships']]})
            write_parquet(root / 'file_calls.parquet', p['C'], axis, axis)
            write(root / 'source-structure-reference.json', {'members': {'file_calls.parquet': {'path': 'file_calls.parquet', **binding(root / 'file_calls.parquet')}}, 'layer': 'C'})
        write(root / 'dcp-evidence-inventory.json', {'source': schema['source'], 'table_count': len(tables), 'relationship_count': len(schema['relationships']),
                                                  'objects_without_admitted_creator_owners': [t['name'] for t in tables], 'other_ownership': 'UNKNOWN',
                                                  'labels': 'NOT_SUPPLIED', 'relationship_semantics': 'EXPLICIT_SQL_FOREIGN_KEY_TYPED_ENDPOINTS'})
    write(root / 'input-contract.json', contract)
    write(root / 'manifest.json', {'format': 'PETCLINIC_C0_PACKAGE_MANIFEST_V1', 'method': method, 'language': c.language,
                                   'exposure_sha256': sha(canonical(exposure)), 'implementation': implementation['identity'], 'members': members(root)})


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def verify(root, method, c, expected, exposure, implementation, native_binding):
    manifest = read(root / 'manifest.json')
    require(manifest['members'] == members(root), 'complete artifact membership/digests')
    require(manifest['implementation'] == implementation['identity'] and read(root / 'implementation-binding.json') == implementation, 'implementation identity')
    require(read(root / 'exposure-contract.json') == exposure and manifest['exposure_sha256'] == sha(canonical(exposure)), 'changed exposure condition')
    require(read(root / 'native-input-binding.json') == native_binding, 'native dependency identity')
    contract = read(root / 'input-contract.json')
    require(contract['condition'] == CONDITION and contract['method'] == method and contract['language'] == c.language, 'method/exposure contract')
    op = method == 'magnet'; units = lines(root / 'unit-map.jsonl')
    axis = [r['entity_id'] if op else r['id'] for r in units]
    wanted = expected['op_axis'] if op else expected['axis']
    require(axis == wanted and len(axis) == len(set(axis)) and axis, 'independent native population/axis')
    docname = 'operation-documents.jsonl' if op else ('unit-documents.jsonl' if c.language == 'go' and method in ('mo2om', 'monoembed') else 'source-documents.jsonl')
    normative = {'unit-map.jsonl', 'native-to-unit.jsonl', docname, 'evidence-dispositions.jsonl', 'relation-contributions.jsonl',
                 'operation-occurrences.jsonl', 'lexical-contributors.jsonl', 'observation.json', 'exposure-contract.json',
                 'native-input-binding.json', 'implementation-binding.json', 'input-contract.json'} | set(role_names(c.language, method))
    if method in ('rldec', 'msextractor', 'hierdec'):
        normative.add('vocabulary-manifest.json')
    if method == 'hierdec':
        normative.update({'structural/class_calls.npy', 'semantic/class_tfidf.npy', 'structural/class_names.json', 'semantic/class_names.json', 'hierdec-input.json'})
    if method == 'magnet':
        normative.update({'nodes.csv', 'adjacency.npz', 'adapted-runner-contract.json'})
    if method == 'monoembed' and c.language != 'go':
        normative.add('analysis/'+SUBJECTS[c.language]+'/typeData.json')
    if method == 'data-centric':
        normative.update({'data.json', 'schema.json', 'table-order.json', 'relationships.json', 'dcp-evidence-inventory.json'})
        normative.update({'source-view-manifest.json', 'invocation-dispositions.jsonl'} if c.language == 'js' else {'file-ownership.json', 'file_calls.parquet', 'source-structure-reference.json'})
    require(set(manifest['members']) == normative, 'unknown/missing normative package members')
    rawdocs = lines(root / docname)
    wanted_docs = expected['opdocs'] if op else expected['docs']
    require(len(rawdocs) == len(wanted_docs), 'missing/duplicate document')
    for actual, wanted_doc in zip(rawdocs, wanted_docs):
        require(actual.get('entity_id', actual.get('id')) == wanted_doc['id'], 'document native ID')
        require(actual['content'] == wanted_doc['content'] and actual['segments'] == wanted_doc['segments'], 'independent original-segment/document mismatch')
        require(actual['content_sha256'] == sha(actual['content'].encode()), 'document digest')
    for unit, doc in zip(units, wanted_docs):
        require(unit['segments'] == doc['segments'], 'unit segment provenance')
    mappings = lines(root / 'native-to-unit.jsonl')
    require(len(mappings) == len(expected['mapping']), 'native mapping cardinality')
    require({r['native_id']: r['unit_id'] for r in mappings} == expected['mapping'], 'independent native-to-unit mapping')
    require(len({r['native_id'] for r in mappings}) == len(mappings), 'duplicate native provenance')
    for row in mappings:
        native = c.entities[row['native_id']]
        require(row['file_id'] == native['file_id'] and row['native_span'] == native.get('span') and row['native_owner_id'] == native.get('owner_id'), 'tampered native provenance')
    # Rebind every disposition pointer to actual raw evidence, never its sealed checksum alone.
    ledger = lines(root / 'evidence-dispositions.jsonl')
    require(len({r['id'] for r in ledger}) == len(ledger), 'duplicate disposition')
    expected_count = (len(c.bundle['invocation_sites']) + sum(len(x['payload']['structural_relations']) for x in c.bundle['extensions'] if x['namespace'].endswith('staticsemantics')) if c.language == 'java'
                      else len(c.bundle['invocation_sites']) if c.language == 'js'
                      else len(c.bundle['relations']) if c.language == 'python'
                      else sum(r['family'] == 'relation' or (r['family'] == 'occurrence' and r['data']['kind'] in ('CALL', 'TYPE_USE')) for r in c.bundle['records']))
    require(len(ledger) == expected_count, 'missing native disposition')
    for row in ledger:
        value = c.bundle
        for part in row['pointer'].strip('/').split('/'):
            value = value[int(part)] if isinstance(value, list) else value[part]
        require(value['id'] == row['id'], 'provenance pointer/id mismatch')
        if c.language in ('java', 'js'):
            wanted_status = value.get('declared_target', value.get('resolution_status'))
        elif c.language == 'python':
            wanted_status = {k: value.get(k) for k in ('status', 'completeness', 'unknown_remainder', 'candidates', 'cause', 'guard', 'type_purpose', 'route', 'route_complete')}
        else:
            d = value['data']
            wanted_status = d if value['family'] == 'relation' else d.get('binding', {'type_status': d.get('type_status'), 'target': d.get('target', {})})
        require(row['native_status'] == wanted_status, 'native uncertainty/status was changed')
    roles = role_names(c.language, method)
    shapes = {}
    for filename, key in roles.items():
        matrix, rows, cols = read_parquet_matrix(root / filename)
        require(rows == expected['axis'] and cols == (expected['terms'] if key == 'T' else expected['axis']), 'Parquet exact axes/index')
        require(matrix.dtype == np.float64 and matrix.shape == expected[key].shape, 'matrix dtype/shape')
        require(np.array_equal(matrix, expected[key]) if key in ('C', 'R') else np.allclose(matrix, expected[key], atol=1e-14, rtol=1e-12), 'independent matrix cell mismatch: '+filename)
        shapes[filename] = {'shape': list(matrix.shape), 'dtype': 'float64', 'role': key}
    if method in ('rldec', 'msextractor', 'hierdec'):
        v = read(root / 'vocabulary-manifest.json')
        require(v['terms'] == expected['terms'] and v['df'] == expected['df'], 'independent vocabulary/df')
        require(v['raw_counts'] == {k: dict(v) for k, v in expected['counts'].items()}, 'independent lexical counts')
    if method == 'hierdec':
        for name, key in [('structural/class_calls.npy', 'C'), ('semantic/class_tfidf.npy', 'T')]:
            a = np.load(root / name, allow_pickle=False)
            require(a.dtype == np.float64 and a.shape == expected[key].shape and np.allclose(a, expected[key], atol=1e-14, rtol=1e-12), 'independent HierDec values')
            require(read(root / name.split('/')[0] / 'class_names.json') == expected['axis'], 'HierDec row order')
            shapes[name] = {'shape': list(a.shape), 'dtype': 'float64', 'role': key}
    if method == 'magnet':
        a = read_adjacency_npz(root / 'adjacency.npz')
        require(np.array_equal(a, expected['A']), 'independent MAGNET graph')
        with (root / 'nodes.csv').open(encoding='utf-8', newline='') as stream:
            node_rows = list(csv.DictReader(stream))
        require([r['entity_id'] for r in node_rows] == expected['op_axis'], 'MAGNET CSV axis')
        for row in node_rows:
            require(row['owner_id'] == (c.entities[row['entity_id']].get('owner_id') or ''), 'MAGNET parent ownership')
        shapes['adjacency.npz'] = {'shape': list(a.shape), 'dtype': 'float64', 'role': 'BINARY_SYMMETRIC_ZERO_DIAGONAL'}
    if method == 'monoembed' and c.language != 'go':
        require(read(root / contract['documents']) == [{'serviceName': 'NO_NAME_FOUND_0', 'fullName': d['id'], 'content': d['content']} for d in expected['docs']], 'MonoEmbed model text or key mismatch')
    if method == 'data-centric':
        from ..go_adapter.dcp_sqlcheck import create_tables
        schema = read(root / 'schema.json'); evidence = schema['source']
        # Independently recover the literal directly from admitted chunks and its original coordinates.
        chunks = c.chunks[evidence['file_id']]
        raw = next(p['bytes'][evidence['start']-p['start']:evidence['end']-p['start']] for p in chunks if p['start'] <= evidence['start'] and evidence['end'] <= p['end'])
        require(sha(raw) == evidence['sha256'], 'DCP literal provenance')
        tables = create_tables(raw.decode())
        data = read(root / 'data.json')
        require(set(data) == {t['name'] for t in tables}, 'DCP table universe')
        for t in tables:
            require(data[t['name']] == {'columns': t['columns'], 'primaryKey': t['primary_key'], 'foreignKeys': list(dict.fromkeys(col for fk in t['foreign_keys'] for col in fk[0]))}, 'DCP carrier fields/keys')
        require(c.roles[c.files[evidence['file_id']]['path']]['file_role'] == 'RESOLUTION_CONTEXT', 'DCP creator role')
        owners = read(root / ('source-view-manifest.json' if c.language == 'js' else 'file-ownership.json'))
        require(len(owners) == len(expected['axis']) and all(not r.get('schema_objects', r.get('table_ids')) for r in owners), 'DCP context-to-carrier ownership leakage')
        wanted_rel = [(t['name'], cols, target, remote) for t in tables for cols, target, remote in t['foreign_keys']]
        require([(r['source'], r['source_paths'], r['target'], r['target_paths']) for r in schema['relationships']] == wanted_rel, 'DCP typed FK endpoints')
        published = read(root / 'relationships.json')
        if c.language == 'js':
            require(published == schema['relationships'], 'published DCP endpoint drift')
        else:
            rows = published['relationships']
            require(len(rows) == len(wanted_rel), 'published DCP FK cardinality')
            for row, (source, columns, target, remote) in zip(rows, wanted_rel):
                require(row['source_table_id'] == 'table:'+sha(source.encode()) and row['target_table_id'] == 'table:'+sha(target.encode()), 'DCP typed table IDs')
                require(row['local_columns'] == columns and row['target_columns'] == remote, 'DCP ordered endpoints')
                require(row['target_column_ids'] == ['column:'+sha((target+'\0'+col).encode()) for col in remote], 'DCP target column IDs')
    return {'status': 'PASS_INDEPENDENT_ADAPTED_INPUT', 'language': c.language, 'method': method,
            'unit_count': len(axis), 'document_count': len(rawdocs), 'shapes': shapes,
            'manifest': binding(root / 'manifest.json'), 'exposure_sha256': sha(canonical(exposure)),
            'implementation_id': implementation['identity'], 'native_binding_sha256': sha(canonical(native_binding)),
            'source': 'Fresh expected.py reads authenticated native facts; writer decisions/caches are not an oracle',
            'recall': 'NOT_ESTABLISHED', 'comparison': 'NOT_QUALIFIED'}
