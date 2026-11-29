"""Small fixed-answer and resealed-corruption controls for the new C0 boundary."""
import copy
from types import SimpleNamespace

import numpy as np
import pytest

from m2m_adapters.core.serialization import read_parquet_matrix, write_jsonl, write_parquet
from m2m_adapters.petclinic_c0 import expected, package, policy, projection
from m2m_adapters.petclinic_c0.common import binding, copy_file, keyed, read, sha, slice_segments, write
from m2m_adapters.petclinic_c0.dcp import sql_projection
from m2m_adapters.petclinic_c0.intake import decode_js_file, validate_common


def fixture():
    files = {name: {'id': name, 'path': name+'.java'} for name in ('a', 'b', 'context')}
    text = b'class Real { void actual() {} }'
    entities = {}
    for f in files:
        for kind, suffix in [('TYPE', 'type'), ('EXECUTABLE', 'method')]:
            uid = f+suffix
            entities[uid] = {'id': uid, 'file_id': f, 'kind': kind, 'origin': 'HANDWRITTEN', 'inclusion_state': 'INCLUDED',
                             'span': [0, len(text)], 'owner_id': None if kind == 'TYPE' else f+'type'}
    sites = []
    for i, (kind, target) in enumerate([('METHOD_CALL', 'bmethod'), ('METHOD_REFERENCE', 'bmethod'), ('CONSTRUCTOR_CALL', 'bmethod'), ('METHOD_CALL', 'contextmethod')]):
        sites.append({'id': 's'+str(i), 'kind': kind, 'file_id': 'a', 'caller_id': 'amethod', 'span': [0, 5],
                      'declared_target': {'status': 'RESOLVED_LOCAL', 'target': {'reference_kind': 'LOCAL', 'stable_id': target}}})
    b = {'entities': list(entities.values()), 'source_files': list(files.values()), 'executables': [{'entity_id': uid} for uid, e in entities.items() if e['kind'] == 'EXECUTABLE'],
         'invocation_sites': sites, 'relations': [], 'extensions': [], 'comment_facts': [], 'annotation_facts': [],
         'lexical_facts': [{'id': 'lex-a', 'target_id': 'amethod', 'file_id': 'a', 'raw_text': 'OnlyAlpha', 'span': [0, 5]},
                           {'id': 'lex-b', 'target_id': 'bmethod', 'file_id': 'b', 'raw_text': 'OnlyBeta', 'span': [0, 5]}]}
    return SimpleNamespace(language='java', files=files, entities=entities, bundle=b,
                           roles={f['path']: {'file_role': 'RESOLUTION_CONTEXT' if fid == 'context' else 'CARRIER_FILE'} for fid, f in files.items()},
                           chunks={fid: [{'start': 0, 'end': len(text), 'bytes': text}] for fid in files})


def emitted(tmp_path, method='rldec'):
    c = fixture(); p = projection.project(c); e = expected.reconstruct(c)
    root = tmp_path/'package'; condition = policy.contract(); impl = {'identity': 'fixture-v1'}; native = {'sha256': 'fixture'}
    package.emit(root, method, c, p, None, condition, impl, native)
    package.verify(root, method, c, e, condition, impl, native)
    return root, c, e, condition, impl, native


def seal(root):
    m = read(root/'manifest.json'); m['members'] = package.members(root); write(root/'manifest.json', m)


def test_calls_references_context_and_isolates_are_not_conflated():
    c = fixture(); p = projection.project(c); e = expected.reconstruct(c)
    assert [u['id'] for u in p['units']] == ['atype', 'btype']
    assert p['C'].tolist() == [[0, 1], [0, 0]]
    assert len(p['op_edges']) == 2  # Real call and constructor; no method-reference execution.
    assert p['A'].tolist() == [[0, 1], [1, 0]]
    assert np.array_equal(p['C'], e['C']) and np.allclose(p['T'], e['T'])
    assert 'contexttype' not in [u['id'] for u in p['units']]


@pytest.mark.parametrize('change', ['cell', 'row-index', 'document-segment', 'native-provenance', 'native-status', 'missing-disposition', 'extra-feature', 'exposure'])
def test_resealed_wrong_semantics_fail(tmp_path, change):
    root, c, e, condition, impl, native = emitted(tmp_path)
    if change in ('cell', 'row-index'):
        p = root/'class_interactions.parquet'; matrix, rows, cols = read_parquet_matrix(p)
        if change == 'cell':
            matrix[0, 1] -= 1; matrix[1, 0] += 1
        else:
            rows.reverse()
        write_parquet(p, matrix, rows, cols)
    elif change == 'document-segment':
        rows = package.lines(root/'source-documents.jsonl'); rows[0]['segments'][0]['start'] += 1; write_jsonl(root/'source-documents.jsonl', rows)
    elif change == 'native-provenance':
        rows = package.lines(root/'native-to-unit.jsonl'); rows[0]['file_id'] = 'b'; write_jsonl(root/'native-to-unit.jsonl', rows)
    elif change in ('native-status', 'missing-disposition'):
        rows = package.lines(root/'evidence-dispositions.jsonl')
        if change == 'missing-disposition': rows.pop()
        else: rows[0]['native_status']['status'] = 'RECOVERED_PARTIAL'
        write_jsonl(root/'evidence-dispositions.jsonl', rows)
    elif change == 'extra-feature':
        write(root/'unapproved.json', {'feature': 'must-not-be-consumed'})
    else:
        modified = copy.deepcopy(condition); modified['default'] = 'ALLOW'; write(root/'exposure-contract.json', modified)
    seal(root)
    with pytest.raises(ValueError):
        package.verify(root, 'rldec', c, e, condition, impl, native)


def test_wrong_target_role_and_duplicate_native_identity_rejected():
    c = fixture(); validate_common(c.bundle, 'java')
    c.bundle['invocation_sites'][0]['declared_target']['target']['stable_id'] = 'not-a-native-target'
    with pytest.raises(ValueError, match='target join'):
        validate_common(c.bundle, 'java')
    with pytest.raises(ValueError, match='duplicate identity'):
        keyed([{'id': 'same'}, {'id': 'same'}])


def test_original_offsets_not_compact_offsets_or_synthetic_closure():
    chunks = [{'start': 10, 'end': 14, 'bytes': b'left'}, {'start': 90, 'end': 95, 'bytes': b'right'}]
    parts = slice_segments(chunks, [11, 94])
    assert [(p['start'], p['end'], p['bytes']) for p in parts] == [(11, 14, b'eft'), (90, 94, b'righ')]
    assert b''.join(p['bytes'] for p in parts) == b'eftrigh'
    assert b'}' not in b''.join(p['bytes'] for p in parts)
    assert slice_segments(chunks, [14, 90]) == []


def test_seven_subtree_holes_preserve_adjacent_original_bytes():
    raw = b''.join(bytes([65+i])*5 for i in range(16))
    holes = [(i*10+3, i*10+6) for i in range(7)]
    remaining = projection.subtract([{'start': 0, 'end': len(raw), 'bytes': raw}], holes)
    assert sum(len(p['bytes']) for p in remaining) == len(raw)-21
    assert all(not (p['start'] < b and a < p['end']) for p in remaining for a, b in holes)
    assert all(p['bytes'] == raw[p['start']:p['end']] for p in remaining)


def test_js_view_acquired_binds_chunks_offsets_and_closure_policy():
    import base64
    chunks = []
    offset = 0
    for start, raw in [(10, b'first'), (50, b'last')]:
        chunks.append(dict(original_start=start, original_end=start+len(raw), byte_length=len(raw), sha256=sha(raw),
                           content_base64=base64.b64encode(raw).decode(), admitted_start_utf16=offset, admitted_end_utf16=offset+len(raw)))
        offset += len(raw)
    prepared = dict(original_sha256='trusted-selector-original', original_byte_length=100, mode='JS_RANGES',
                    closure='FUNCTION_BODY_PREFIX_V1', admitted_sha256=sha(b'firstlast'), chunks=chunks, view_sha256='view-one')
    file = dict(original_hash='trusted-selector-original', original_byte_length=100, acquisition_status='VIEW_ACQUIRED', source_view=copy.deepcopy(prepared))
    assert b''.join(p['bytes'] for p in decode_js_file(file, prepared)) == b'firstlast'
    changed = copy.deepcopy(file); changed['source_view']['closure'] = 'NONE'
    with pytest.raises(ValueError, match='per-view'):
        decode_js_file(changed, prepared)
    wrong = copy.deepcopy(prepared); wrong['chunks'][1]['admitted_start_utf16'] = 50; file['source_view'] = wrong
    with pytest.raises(ValueError, match='UTF16'):
        decode_js_file(file, wrong)


def test_independent_sql_composite_endpoints_and_unknown_target():
    sql = 'CREATE TABLE parent(a INT, b INT, PRIMARY KEY(a,b)); CREATE TABLE child(x INT,y INT, FOREIGN KEY(x,y) REFERENCES parent(a,b)); ALTER TABLE child ADD CONSTRAINT unique_xy UNIQUE(x,y);'
    result = sql_projection(sql, {'fixture': True})
    assert result['tables'][0]['primary_key'] == ['a', 'b']
    assert result['relationships'][0]['source_paths'] == ['x', 'y']
    assert result['relationships'][0]['target_paths'] == ['a', 'b']
    with pytest.raises(ValueError, match='endpoint column'):
        sql_projection(sql.replace('parent(a,b)', 'parent(a,missing)'), {'fixture': True})


def test_copy_does_not_overwrite_conflict(tmp_path):
    a, b = tmp_path/'source', tmp_path/'destination'; a.write_bytes(b'new'); b.write_bytes(b'old')
    with pytest.raises(ValueError, match='conflict'):
        copy_file(a, b, [], binding(a))
    assert b.read_bytes() == b'old'


def test_zero_rows_and_formatting_positive_controls(tmp_path):
    root, c, e, condition, impl, native = emitted(tmp_path)
    assert not e['C'][1].any()
    import json
    path = root/'input-contract.json'; obj = read(path); path.write_text(json.dumps(obj, indent=4), encoding='utf-8'); seal(root)
    assert package.verify(root, 'rldec', c, e, condition, impl, native)['status'] == 'PASS_INDEPENDENT_ADAPTED_INPUT'


def test_python_mixed_context_is_raw_but_not_text_or_structural_endpoint():
    import ast
    source = b'class BaseEntity:\n    def context(self):\n        pass\n\nvet_specialties = db.Table("bridge")\n\nclass Owner:\n    def own(self):\n        self.context()\n'
    lines = source.splitlines(keepends=True)
    def extent(n):
        return [sum(map(len, lines[:n.lineno-1]))+n.col_offset, sum(map(len, lines[:n.end_lineno-1]))+n.end_col_offset]
    tree = ast.parse(source.decode()); entities = {'module': dict(id='module', kind='MODULE', native_kind='MODULE', file_id='f', span=[0, len(source)], availability='AVAILABLE')}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            entities[node.name] = dict(id=node.name, name=node.name, kind='TYPE', file_id='f', span=extent(node), owner_id='module', availability='AVAILABLE')
            for child in node.body:
                if isinstance(child, ast.FunctionDef):
                    entities[child.name] = dict(id=child.name, name=child.name, kind='EXECUTABLE', file_id='f', span=extent(child), owner_id=node.name, availability='AVAILABLE')
    site_start = source.index(b'self.context()')
    relation = dict(id='r', question='CALLABLE_DECLARATION', status='RESOLVED_LOCAL', completeness='COMPLETE_WITHIN_CONTEXT', unknown_remainder=False,
                    type_purpose='RUNTIME', guard='UNCONDITIONAL', route='', route_complete=True, candidates=[], cause='',
                    target={'id': 'context'}, site=dict(id='s', file_id='f', evaluation_owner_id='own', owner_id='own', span=[site_start, site_start+14]))
    c = SimpleNamespace(language='python', entities=entities, files={'f': dict(id='f', path='petclinic-python/app/models.py')},
                        roles={'petclinic-python/app/models.py': dict(file_role='CARRIER_FILE', content_boundaries_if_needed='BaseEntity, NamedEntity, Person and vet_specialties are resolution context')},
                        chunks={'f': [dict(start=0, end=len(source), bytes=source)]},
                        bundle={'entities': list(entities.values()), 'build_units': [], 'relations': [relation]})
    p = projection.project(c); e = expected.reconstruct(c)
    assert source == c.chunks['f'][0]['bytes']
    assert 'BaseEntity' not in p['documents'][0]['content'] and 'vet_specialties' not in p['documents'][0]['content']
    assert p['C'].sum() == 0 and p['R'].sum() == 0
    assert [n['entity_id'] for n in p['nodes']] == ['own']
    assert e['mapping']['context'] is None and e['mapping']['BaseEntity'] is None
    assert np.array_equal(p['C'], e['C']) and np.allclose(p['T'], e['T'])
