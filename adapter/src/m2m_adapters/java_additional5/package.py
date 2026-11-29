"""Real Java method carriers, independent scalar verification and sealed packages."""
from __future__ import annotations

import collections
import json

import numpy as np

from ..core.serialization import (read_adjacency_npz, read_parquet_matrix, write_adjacency_npz,
                                  write_csv, write_jsonl, write_npy, write_ordered_json, write_parquet)
from ..petclinic_c0.common import binding, read, require, sha, write
from ..petclinic_c0 import projection, expected

COHORT = 'JAVA_ADDITIONAL5_LATEST_AVAILABLE_NATIVE'
CONDITION = 'JAVA_ADDITIONAL5_LOSS_AWARE_SOURCE_INPUT_V1'
METHODS = ('rldec', 'mo2om', 'msextractor', 'hierdec', 'magnet', 'data-centric', 'monoembed')
MATRICES = {'rldec': {'class_interactions.parquet': 'R', 'class_tfidf.parquet': 'T', 'class_word_count.parquet': 'S'},
            'msextractor': {'class_calls.parquet': 'C', 'class_tfidf.parquet': 'T'},
            'mo2om': {'class_calls.parquet': 'C'}}


def prepare(c):
    # These existing Java implementations have independent decisions and math.
    # Every native file is admitted here; no C0 source masks/roles are imported.
    p = projection.project(c)
    e = expected.reconstruct(c)
    p['observation']['comparison'] = 'UNQUALIFIED_ADDITIONAL5_EXPLICIT_ADAPTATION'
    tparams = {d['id'] for d in c.declarations.values() if d['kind'] == 'TYPE_PARAMETER'}
    p['observation']['type_parameter_rule'] = 'EXPLICIT_R3_OWNER_PROJECTION_V1: retain typed endpoint in provenance; project through actual declaring owner to enclosing TYPE; erasure unused'
    p['observation']['type_parameter_occurrences'] = [r['id'] for r in p['ledger'] if r['target_native_id'] in tparams]
    p['observation']['implicit_executables_excluded'] = [x['id'] for x in c.entities.values() if x['kind'] == 'EXECUTABLE' and x.get('origin') == 'LANGUAGE_IMPLICIT']
    p['observation']['implicit_rule'] = 'Existing authored-executable document contract: bodyless LANGUAGE_IMPLICIT constructors have no MAGNET document/node; originals/ownership/allocation evidence retained in Parser and native mapping'
    pairs = collections.Counter((r['source'], r['target']) for r in p['op_edges'])
    undirected = {tuple(sorted((a, b))) for a, b in pairs if a != b}
    p['observation']['graph_collapses'] = dict(self_occurrences=sum(v for (a, b), v in pairs.items() if a == b),
        repeated_directed_occurrences=sum(v-1 for v in pairs.values()),
        reciprocal_directed_pairs=sum(1 for a, b in pairs if a != b and (b, a) in pairs)//2,
        retained_undirected_edges=len(undirected))
    for unit in p['units']: unit['file_role'] = 'ADMITTED_ORIGINAL_JAVA_SOURCE'
    for doc in p['documents']: doc['file_role'] = 'ADMITTED_ORIGINAL_JAVA_SOURCE'
    for row in p['mapping']: row['role'] = 'ADMITTED_ORIGINAL_JAVA_SOURCE'
    return p, e


def members(root):
    return {p.relative_to(root).as_posix(): binding(p) for p in sorted(root.rglob('*')) if p.is_file() and p.name != 'manifest.json'}


def lines(path):
    return [json.loads(x) for x in path.read_text('utf-8').splitlines() if x.strip()]


def emit(root, method, c, p, implementation, schema=None):
    root.mkdir(parents=True, exist_ok=False)
    operation = method == 'magnet'; docs = p['op_documents'] if operation else p['documents']
    units = p['nodes'] if operation else p['units']; axis = [u['entity_id'] if operation else u['id'] for u in units]
    docname = 'operation-documents.jsonl' if operation else 'source-documents.jsonl'
    for name, rows in [('unit-map.jsonl', units), (docname, docs), ('native-to-unit.jsonl', p['mapping']),
                       ('evidence-dispositions.jsonl', p['ledger']), ('relation-contributions.jsonl', p['contributions']),
                       ('operation-occurrences.jsonl', p['op_edges']), ('lexical-contributors.jsonl', p['token_sources'])]:
        write_jsonl(root/name, rows)
    write(root/'observation.json', p['observation'])
    write(root/'implementation-binding.json', implementation)
    write(root/'native-input-binding.json', dict(c.selected, receiving=c.receipt, canonical_relative_to_inputs=c.selected['parser_destination_relative']+'/run-1/canonical-bundle.json'))
    contract = dict(format='JAVA_ADDITIONAL5_METHOD_INPUT_V1', cohort=COHORT, condition=CONDITION, method=method, language='java',
                    native_subject_id=c.subject, documents=docname, axis=axis, dtype='float64', input_only=True,
                    identity='Canonical native TYPE/EXECUTABLE IDs are opaque row metadata, never source spelling or encoder tokens',
                    source_rule='Exact original declaration spans; enclosing/nested text overlap retained; all 268 original files remain in Parser custody',
                    r3_type_parameter_rule=p['observation']['type_parameter_rule'],
                    native_mode=c.selected['native_mode'], original_native_equivalence='NOT_CLAIMED',
                    model_execution='NOT_RUN', RLDec_pause='REMAINS_PAUSED', other_cohort_rendering_pauses='UNCHANGED',
                    consumer='java_additional5_inputs.py functions; no fallback parser, downloads, training, embeddings or selector',
                    downstream=['Model assets/features', 'method-owner authorization', 'clustering and selectors', 'metrics'], roles={})
    if method in ('rldec', 'msextractor', 'hierdec'):
        write(root/'vocabulary-manifest.json', p['vocabulary'])
    for name, key in MATRICES.get(method, {}).items():
        write_parquet(root/name, p[key], axis, p['vocabulary']['terms'] if key == 'T' else axis)
        contract['roles'][name] = {'R': 'DIRECTED_RAW_LOCAL_METHOD_CALL_PLUS_SELECTED_STRUCTURAL_COUNTS', 'C': 'DIRECTED_RAW_RESOLVED_LOCAL_METHOD_CALL_COUNTS',
                                   'T': 'RAW_TF_SMOOTHED_IDF_ROW_L2_TERM_VECTORS', 'S': 'FILTERED_TFIDF_DOT_SIMILARITY_NOT_WORD_COUNTS'}[key]
    if method == 'hierdec':
        for path, key in [('structural/class_calls.npy', 'C'), ('semantic/class_tfidf.npy', 'T')]: write_npy(root/path, p[key])
        for directory in ('structural', 'semantic'): write(root/directory/'class_names.json', axis)
        write(root/'hierdec-input.json', dict(atoms=axis, structural='structural/class_calls.npy', semantic='semantic/class_tfidf.npy', dynamic_modality='NOT_SUPPLIED'))
    if method == 'mo2om':
        write_ordered_json(root/'classes.json', {d['id']: {'source': d['content']} for d in docs})
        contract.update(frontend='JAVA_ADDITIONAL5_CANONICAL_TYPED_CALL_ADAPTATION_V1',
                        structural_recipe='ADMITTED_TYPED_METHOD_CALL_C_V1',
                        adaptation='Explicit adoption of the existing canonical-ID typed frontend recipe for this cohort. It changes the native heuristic source frontend; no unchanged-native or format-only claim.')
    if method == 'monoembed':
        locator = 'analysis/'+c.subject+'/typeData.json'
        write_ordered_json(root/locator, [{'serviceName': 'NO_NAME_FOUND_0', 'fullName': d['id'], 'content': d['content']} for d in docs])
        contract.update(documents=locator, serviceName='Native reader placeholder, not a label; no ground truth supplied')
    if method == 'magnet':
        fields = ['ordinal', 'alias', 'entity_id', 'unit_id', 'file_id', 'owner_id', 'native_kind', 'context_id']
        write_csv(root/'nodes.csv', [{k: n[k] for k in fields} for n in p['nodes']], fields)
        write_adjacency_npz(root/'adjacency.npz', p['A'])
        write(root/'adapted-runner-contract.json', dict(graph='BINARY_SYMMETRIC_ZERO_DIAGONAL', documents=docname,
              features=None, learned_features_status='NOT_SUPPLIED', selector_status='NOT_RUN_NOT_READY',
              limits=['Real embedding/feature assets required', 'All selector terms need method-owner implementation/assets', 'No arbitrary operations for owners without eligible voters'],
              implicit_rule=p['observation']['implicit_rule']))
    if method == 'data-centric':
        from .dcp import terminals
        require(schema and schema['feature_ready'], 'DCP mandatory evidence incomplete')
        data, order, relations, owners = terminals(schema, axis)
        for name, value in [('schema.json', schema), ('data.json', data), ('table-order.json', order), ('relationships.json', relations), ('file-ownership.json', owners)]: write(root/name, value)
        calls = [{'source': r['source_unit_id'], 'target': r['target_unit_id'], 'count': r['weight'], 'id': r['id']} for r in p['contributions'] if r['call_channel']]
        write(root/'source-structure-reference.json', dict(axis=axis, layer='C', contributions=calls))
        contract.update(schema_condition=schema['condition'], ownership_policy=schema['ownership_policy'],
                        label_transfer='UNANIMOUS_ONLY; coowner conflicts remain TABLE_LABEL_CONFLICT; no labels calculated',
                        relationship_policy='Typed ordered endpoints, explicit logical versus source-declared physical distinction; unknowns retained in schema.json')
    write(root/'input-contract.json', contract)
    write(root/'manifest.json', dict(format='JAVA_ADDITIONAL5_SEALED_INPUT_V1', cohort=COHORT, subject=c.subject, method=method, members=members(root)))


def verify(root, method, c, e, implementation, schema_expected=None):
    """Read actual artifacts against independent raw-based reconstruction."""
    m = read(root/'manifest.json'); require(m['members'] == members(root), 'package changed/membership mismatch')
    require(read(root/'implementation-binding.json') == implementation, 'working-source identity mismatch')
    contract = read(root/'input-contract.json'); require(contract['cohort'] == COHORT and contract['condition'] == CONDITION and contract['method'] == method and contract['native_subject_id'] == c.subject, 'contract cohort/method/subject')
    op = method == 'magnet'; units = lines(root/'unit-map.jsonl'); docs = lines(root/('operation-documents.jsonl' if op else 'source-documents.jsonl'))
    axis = [u['entity_id'] if op else u['id'] for u in units]; wanted = e['op_axis'] if op else e['axis']
    require(axis == wanted == contract['axis'] and len(set(axis)) == len(axis), 'independent canonical axis')
    wanted_docs = e['opdocs'] if op else e['docs']
    require(len(docs) == len(wanted_docs), 'document count')
    for actual, original in zip(docs, wanted_docs):
        require(actual.get('entity_id', actual.get('id')) == original['id'] and actual['content'] == original['content'] and actual['segments'] == original['segments'], 'independent source document/order')
        require(actual['content_sha256'] == sha(actual['content'].encode()), 'document hash')
    mappings = lines(root/'native-to-unit.jsonl')
    require(len(mappings) == len(e['mapping']) and {r['native_id']: r['unit_id'] for r in mappings} == e['mapping'], 'native population coverage')
    ledger = lines(root/'evidence-dispositions.jsonl')
    require(len(ledger) == len(c.bundle['invocation_sites'])+sum(len(ext['payload']['structural_relations']) for ext in c.bundle['extensions'] if ext['namespace'].endswith('staticsemantics')), 'every occurrence needs disposition')
    require(len({r['id'] for r in ledger}) == len(ledger), 'duplicate occurrence disposition')
    for row in ledger:
        raw = c.bundle
        for bit in row['pointer'].strip('/').split('/'): raw = raw[int(bit)] if isinstance(raw, list) else raw[bit]
        require(raw['id'] == row['id'] and row['native_status'] == raw.get('declared_target', raw.get('resolution_status')), 'raw occurrence identity/uncertainty')
    shapes = {}
    for name, key in MATRICES.get(method, {}).items():
        a, rows, cols = read_parquet_matrix(root/name)
        require(rows == e['axis'] and cols == (e['terms'] if key == 'T' else e['axis']), 'matrix axis/metadata corruption')
        require(a.dtype == np.float64 and a.shape == e[key].shape and np.isfinite(a).all(), 'matrix dtype/shape/finiteness')
        require(np.array_equal(a, e[key]) if key in ('C', 'R') else np.allclose(a, e[key], rtol=1e-12, atol=1e-14), 'independent numeric mismatch')
        shapes[name] = dict(shape=list(a.shape), dtype=str(a.dtype), sum=float(a.sum()), role=key)
    if method in ('rldec', 'msextractor', 'hierdec'):
        v = read(root/'vocabulary-manifest.json')
        require(v['terms'] == e['terms'] and v['df'] == e['df'] and v['raw_counts'] == {k: dict(v) for k, v in e['counts'].items()}, 'lexical population/vocabulary/df')
    if method == 'hierdec':
        for name, key in [('structural/class_calls.npy', 'C'), ('semantic/class_tfidf.npy', 'T')]:
            a = np.load(root/name, allow_pickle=False)
            require(a.dtype == np.float64 and a.shape == e[key].shape and np.allclose(a, e[key], rtol=1e-12, atol=1e-14), 'independent HierDec matrix')
            require(read(root/name.split('/')[0]/'class_names.json') == axis, 'HierDec axis')
            shapes[name] = dict(shape=list(a.shape), dtype=str(a.dtype), sum=float(a.sum()), role=key)
    if method == 'magnet':
        a = read_adjacency_npz(root/'adjacency.npz'); require(np.array_equal(a, e['A']), 'independent executable graph')
        shapes['adjacency.npz'] = dict(shape=list(a.shape), dtype=str(a.dtype), sum=float(a.sum()), role='BINARY_SYMMETRIC_ZERO_DIAGONAL')
    if method == 'mo2om':
        classes = read(root/'classes.json'); require(list(classes) == axis and [v['source'] for v in classes.values()] == [d['content'] for d in e['docs']], 'canonical source frontend')
    if method == 'monoembed':
        require(read(root/contract['documents']) == [{'serviceName': 'NO_NAME_FOUND_0', 'fullName': d['id'], 'content': d['content']} for d in e['docs']], 'manifest MonoEmbed documents')
    if method == 'data-centric':
        from .dcp import verify_schema, verify_terminals
        verify_schema(read(root/'schema.json'), c, schema_expected)
        verify_terminals(root,c)
    return dict(status='PASS_INDEPENDENT_INPUT_VERIFICATION', subject=c.subject, method=method, axis_count=len(axis), shapes=shapes,
                manifest=binding(root/'manifest.json'), all_native_declarations_mapped=len(mappings), no_models=True)
