"""Independent source/axis/field decisions. Never import the writer projection."""
from __future__ import annotations

import math
import ast
from collections import Counter, defaultdict

import numpy as np

from ..core.relations import RLDEC_STRUCTURAL_KINDS
from ..core.stopwords import english_stopwords
from ..core.text import default_excluded_tokens
from ..javascript_adapter.expected_boundaries import numeric_tokens
from ..javascript_adapter.policy import TOKENS
from ..python_adapter.bindings import KEYWORDS_314
from .common import canonical, require, sha, span_pair


def reconstruct(c):
    """Rebuild from authenticated native values, with independent scalar math."""
    lang = c.language
    carrier_files = {fid for fid, f in c.files.items() if c.roles[f['path']]['file_role'] == 'CARRIER_FILE' and fid in c.chunks}
    excluded = defaultdict(list)
    if lang == 'go':
        for record in c.bundle['records']:
            r = record['data']
            if record['family'] == 'occurrence' and r['kind'] == 'COMMENT':
                fid = r['file']['id']; rule = c.roles[c.files[fid]['path']]['content_boundary'].lower()
                if any(t in rule for t in ('comments as source text only', 'no semantic feature export')):
                    excluded[fid].append(span_pair(r['span']))
    if lang == 'python':
        for e in c.entities.values():
            if c.files[e['file_id']]['path'].endswith('/models.py') and e['kind'] == 'TYPE' and e['name'] in ('BaseEntity', 'NamedEntity', 'Person'):
                excluded[e['file_id']].append(span_pair(e['span']))
        for fid, f in c.files.items():
            if f['path'].endswith('/models.py'):
                source = c.chunks[fid][0]['bytes']
                lines = source.splitlines(keepends=True)
                tree = ast.parse(source.decode('utf-8'))
                for statement in tree.body:
                    if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id == 'vet_specialties' for target in statement.targets):
                        low = sum(map(len, lines[:statement.lineno-1]))+statement.col_offset
                        high = sum(map(len, lines[:statement.end_lineno-1]))+statement.end_col_offset
                        excluded[fid].append((low, high))

    def source_parts(fid, ranges=None):
        result = []
        if ranges is None:
            ranges = [(0, max(p['end'] for p in c.chunks[fid]))]
        for low, high in ranges:
            for chunk in c.chunks[fid]:
                start, stop = max(low, chunk['start']), min(high, chunk['end'])
                if start >= stop:
                    continue
                points = sorted({start, stop} | {v for hole in excluded[fid] for v in hole if start < v < stop})
                kept = []
                for a, b in zip(points, points[1:]):
                    if not any(x <= a and b <= y for x, y in excluded[fid]):
                        if kept and kept[-1][1] == a:
                            kept[-1] = (kept[-1][0], b)
                        else:
                            kept.append((a, b))
                for a, b in kept:
                    raw = chunk['bytes'][a-chunk['start']:b-chunk['start']]
                    result.append((a, b, raw))
        return result

    if lang in ('java', 'python'):
        kind = 'TYPE' if lang == 'java' else 'MODULE'
        admitted = [r for r in c.entities.values() if r['kind'] == kind and r['file_id'] in carrier_files and r.get('inclusion_state', 'INCLUDED') == 'INCLUDED' and r.get('availability', 'AVAILABLE') == 'AVAILABLE']
    else:
        admitted = [{'id': fid, 'file_id': fid} for fid in carrier_files]
    admitted.sort(key=lambda r: (c.files[r['file_id']]['path'].encode(), span_pair(r['span']) if r.get('span') else (0, 0), r['id'].encode()))
    axis = [r['id'] for r in admitted]; pos = {uid: i for i, uid in enumerate(axis)}
    file_unit = {r['file_id']: r['id'] for r in admitted}
    entities = dict(c.entities)
    parents = {uid: e.get('owner_id') for uid, e in entities.items()}
    if lang == 'python':
        entities.update({p['id']: p for b in c.bundle['build_units'] for p in b.get('provider_symbols', [])})
    if lang == 'java':
        for extension in c.bundle['extensions']:
            if extension['namespace'] == 'org.mono2micro.java.staticsemantics':
                for row in extension['payload']['declarations']:
                    parents[row['id']] = row.get('base_entity_id') or row.get('owner_id')

    def owner(uid):
        if lang != 'java':
            if lang == 'python' and uid in entities and entities[uid].get('span'):
                r = entities[uid]; start, stop = span_pair(r['span'])
                if any(low <= start and stop <= high for low, high in excluded[r['file_id']]):
                    return None
            return file_unit.get(entities[uid]['file_id']) if uid in entities else file_unit.get(uid)
        walked = set()
        while uid not in pos and uid:
            require(uid not in walked, 'independent owner cycle')
            walked.add(uid); uid = parents.get(uid)
        return uid

    docs = []
    for r in admitted:
        parts = source_parts(r['file_id'], [span_pair(r['span'])] if r.get('span') else None)
        docs.append({'id': r['id'], 'content': b'\n'.join(p[2] for p in parts).decode(),
                     'segments': [{'start': a, 'end': b, 'sha256': sha(raw)} for a, b, raw in parts]})
    ops = []
    for e in c.entities.values():
        if e['file_id'] not in carrier_files or not e.get('span'):
            continue
        if lang == 'go':
            allowed = e['kind'] in {'METHOD', 'FUNCTION', 'CLOSURE'} and e.get('origin') == 'AUTHORED'
        else:
            allowed = e['kind'] == 'EXECUTABLE' and e.get('origin') != 'LANGUAGE_IMPLICIT' and e.get('availability', 'AVAILABLE') == 'AVAILABLE'
        a, b = span_pair(e['span'])
        if allowed and not any(low <= a and b <= high for low, high in excluded[e['file_id']]):
            ops.append(e)
    ops.sort(key=lambda e: (c.files[e['file_id']]['path'].encode(), e.get('context_id', '').encode(), span_pair(e['span']), e['id'].encode()))
    op_axis = [e['id'] for e in ops]; opos = {uid: i for i, uid in enumerate(op_axis)}
    opdocs = []
    for e in ops:
        parts = source_parts(e['file_id'], [span_pair(s) for s in e.get('source_segments', [e['span']])])
        opdocs.append({'id': e['id'], 'content': b'\n'.join(p[2] for p in parts).decode(),
                       'segments': [{'start': a, 'end': b, 'sha256': sha(raw)} for a, b, raw in parts]})
    call_edges, structural_edges, operation_edges = [], [], []

    def add(a, b, call, operation=False):
        source, target = owner(a), owner(b)
        if source in pos and target in pos:
            structural_edges.append((source, target))
            if call:
                call_edges.append((source, target))
        if operation and a in opos and b in opos:
            operation_edges.append((a, b))

    if lang == 'java':
        for site in c.bundle['invocation_sites']:
            resolved = site['declared_target']; target = resolved.get('target', {})
            if resolved['status'] == 'RESOLVED_LOCAL' and target.get('reference_kind') == 'LOCAL':
                if site['kind'] == 'METHOD_CALL':
                    add(site['caller_id'], target['stable_id'], True, True)
                elif site['kind'] == 'CONSTRUCTOR_CALL' and site['caller_id'] in opos and target['stable_id'] in opos:
                    operation_edges.append((site['caller_id'], target['stable_id']))
        for extension in c.bundle['extensions']:
            if extension['namespace'].endswith('staticsemantics'):
                for r in extension['payload']['structural_relations']:
                    if r['kind'] in RLDEC_STRUCTURAL_KINDS and r['resolution_status'] == 'RESOLVED_LOCAL':
                        add(r['source_declaration_id'], r['resolved_target'], False)
    elif lang == 'python':
        used = set()
        for r in c.bundle['relations']:
            q, s = r['question'], r['site']
            if r['status'] != 'RESOLVED_LOCAL' or r['completeness'] != 'COMPLETE_WITHIN_CONTEXT' or r['unknown_remainder']:
                continue
            if r['type_purpose'] != 'RUNTIME' or r['guard'] not in {'UNCONDITIONAL', 'CONDITIONAL', 'RUNTIME_BRANCH'}:
                continue
            if q not in {'CALLABLE_DECLARATION', 'IMPORT_TARGET', 'BASE_DECLARATION'}:
                continue
            start, stop = span_pair(s['span'])
            if any(low < stop and start < high for low, high in excluded[s['file_id']]):
                continue
            if q == 'IMPORT_TARGET' and (not r['route_complete'] or r['route'] not in {'PROVIDER', 'DIRECT_SUBMODULE'}):
                continue
            target = r['target']['id']; signature = (q, s['id'], file_unit.get(s['file_id']), owner(target))
            if signature not in used:
                used.add(signature); add(s['evaluation_owner_id'], target, q == 'CALLABLE_DECLARATION', q == 'CALLABLE_DECLARATION')
    elif lang == 'js':
        witnesses = defaultdict(list)
        for s in c.bundle['invocation_sites']:
            if s['kind'] not in {'CALL', 'NEW', 'TAGGED_TEMPLATE'}:
                continue
            r = s['declared_target']; target = r.get('target', {}).get('stable_id'); e = c.entities.get(target, {})
            valid = r['status'] == 'RESOLVED_LOCAL' and r.get('candidate_completeness') == 'COMPLETE' and r.get('target', {}).get('reference_kind') == 'LOCAL' and e.get('kind') in ({'CLASS', 'EXECUTABLE'} if s['kind'] == 'NEW' else {'EXECUTABLE'})
            witnesses[(s['file_id'], s['kind'], span_pair(s['span']))].append((s, target, valid))
            if valid and s['caller_id'] in opos and target in opos:
                operation_edges.append((s['caller_id'], target))
        for rows in witnesses.values():
            if not all(v for _, _, v in rows):
                continue
            destinations = [c.entities[target] for _, target, _ in rows]
            if len({(t['file_id'], t['kind'], span_pair(t['span']) if t.get('span') else None) for t in destinations}) == 1:
                s, target, _ = rows[0]; add(s['caller_id'], target, True)
    else:
        pairs = set()
        for row in c.bundle['records']:
            d = row['data']; k = d.get('kind')
            if row['family'] == 'relation':
                pair = (d['source']['id'], d['target']['id'])
                if pair not in pairs:
                    pairs.add(pair); add(*pair, False)
            elif row['family'] == 'occurrence' and k in {'CALL', 'TYPE_USE'}:
                if k == 'CALL':
                    ref = d['binding'].get('target', {})
                    valid = d['binding']['status'] == 'BOUND' and (d['dispatch']['kind'], d['dispatch']['status']) in {('DIRECT', 'STATIC_DECLARATION'), ('INTERFACE', 'UNKNOWN')}
                else:
                    ref = d.get('target', {}); valid = d['type_status'] == 'KNOWN'
                if valid and ref.get('scope') == 'LOCAL':
                    source = d.get('owner', {}).get('id')
                    if source not in c.entities:
                        source = d['file']['id']
                    add(source, ref['id'], k == 'CALL', k == 'CALL')
    C = np.zeros((len(axis), len(axis)), dtype=np.float64); R = C.copy()
    for source, target in call_edges:
        C[pos[source], pos[target]] += 1
    for source, target in structural_edges:
        R[pos[source], pos[target]] += 1
    A = np.zeros((len(op_axis), len(op_axis)), dtype=np.float64)
    for source, target in operation_edges:
        if source != target:
            A[opos[source], opos[target]] = A[opos[target], opos[source]] = 1
    counts = {uid: Counter() for uid in axis}
    if lang == 'java':
        mask = default_excluded_tokens()
        for f in c.bundle['lexical_facts']:
            uid = owner(f.get('target_id') or f.get('owner_id'))
            if uid in counts:
                counts[uid].update(numeric_tokens(f['raw_text'], excluded_tokens=mask))
    elif lang == 'go':
        for record in c.bundle['records']:
            d = record['data']
            if record['family'] != 'occurrence' or d['file']['id'] not in file_unit:
                continue
            fid = d['file']['id']; k = d['kind']
            if k != 'COMMENT' and not (k == 'IDENTIFIER' and d['role'] not in {'PACKAGE', 'LABEL'} and d['source_text'] != '_'):
                continue
            start, stop = span_pair(d['span'])
            if any(low < stop and start < high for low, high in excluded[fid]):
                continue
            counts[file_unit[fid]].update(numeric_tokens(d['source_text'], excluded_tokens=()))
    else:
        mask = english_stopwords() | (TOKENS if lang == 'js' else {k.lower() for k in KEYWORDS_314})
        for d in docs:
            counts[d['id']].update(numeric_tokens(d['content'], excluded_tokens=mask))
    terms = sorted({word for row in counts.values() for word in row}, key=lambda s: s.encode())
    df = [sum(word in counts[uid] for uid in axis) for word in terms]
    idf = [math.log((len(axis)+1)/(n+1))+1 for n in df]
    values = []
    for uid in axis:
        row = [counts[uid].get(word, 0)*weight for word, weight in zip(terms, idf)]
        norm = math.sqrt(sum(v*v for v in row))
        values.append([v/norm if norm else 0. for v in row])
    T = np.array(values, dtype=np.float64).reshape(len(axis), len(terms))
    keep = [i for i, n in enumerate(df) if n <= len(axis)//2]
    S = np.array([[sum(T[a, k]*T[b, k] for k in keep) for b in range(len(axis))] for a in range(len(axis))], dtype=np.float64)
    mapping = {eid: owner(eid) for eid, e in c.entities.items() if e.get('file_id')}
    return dict(axis=axis, docs=docs, op_axis=op_axis, opdocs=opdocs, C=C, R=R, A=A, T=T, S=S, counts=counts,
                terms=terms, df=df, idf=idf, mapping=mapping, op_edges=operation_edges, excluded=excluded)
