"""Writer-only C0 populations, permitted text and loss-aware static channels."""
from __future__ import annotations

from collections import Counter, defaultdict
import ast

import numpy as np

from ..core.relations import RLDEC_STRUCTURAL_KINDS
from ..core.stopwords import english_stopwords
from ..core.text import default_excluded_tokens, build_tfidf, rldec_similarity, tokenize
from ..javascript_adapter.policy import TOKENS
from ..python_adapter.bindings import KEYWORDS_314
from .common import canonical, require, segment_records, sha, slice_segments, span_pair


def subtract(parts, holes):
    result = parts
    for a, b in sorted(holes):
        new = []
        for c in result:
            if a >= c['end'] or b <= c['start']:
                new.append(c)
                continue
            for start, end in ((c['start'], min(a, c['end'])), (max(b, c['start']), c['end'])):
                if start < end:
                    new.append({'start': start, 'end': end, 'bytes': c['bytes'][start-c['start']:end-c['start']]})
        result = new
    return result


def mixed_holes(c):
    """Bound exposure restrictions, separate from Parser's source-view exclusions."""
    result = defaultdict(list)
    if c.language == 'go':
        for r in c.bundle['records']:
            d = r['data']
            if r['family'] == 'occurrence' and d['kind'] == 'COMMENT':
                fid = d['file']['id']
                boundary = c.roles[c.files[fid]['path']].get('content_boundary', '').lower()
                if 'comments as source text only' in boundary or 'no semantic feature export' in boundary:
                    result[fid].append(span_pair(d['span']))
    if c.language == 'python':
        names = {'BaseEntity', 'NamedEntity', 'Person'}
        for e in c.entities.values():
            f = c.files[e['file_id']]
            if f['path'].endswith('/models.py') and e.get('kind') == 'TYPE' and e.get('name') in names:
                require(e['name'] in c.roles[f['path']]['content_boundaries_if_needed'], 'mixed context role not bound')
                result[e['file_id']].append(span_pair(e['span']))
        # 049 does not export this assignment as a provider. Locate only the
        # explicitly scope-named context assignment in the already-admitted bytes.
        # This is an Adapter text mask, not a change to the producer source view.
        for fid, f in c.files.items():
            if f['path'].endswith('/models.py'):
                raw = c.chunks[fid][0]['bytes']
                starts = [0]
                for line in raw.splitlines(keepends=True):
                    starts.append(starts[-1]+len(line))
                for node in ast.parse(raw.decode('utf-8')).body:
                    if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'vet_specialties' for t in node.targets):
                        require('vet_specialties' in c.roles[f['path']]['content_boundaries_if_needed'], 'association context not authorized')
                        result[fid].append((starts[node.lineno-1]+node.col_offset, starts[node.end_lineno-1]+node.end_col_offset))
    return result


def project(c):
    language = c.language
    entity_lookup = dict(c.entities)
    if language == 'python':
        entity_lookup.update({p['id']: p for u in c.bundle['build_units'] for p in u.get('provider_symbols', [])})
    carriers = {fid for fid, f in c.files.items() if c.roles[f['path']]['file_role'] == 'CARRIER_FILE' and fid in c.chunks}
    holes = mixed_holes(c)
    approved = {fid: subtract(chunks, holes[fid]) for fid, chunks in c.chunks.items()}
    if language == 'java':
        selected = [e for e in c.entities.values() if e['kind'] == 'TYPE' and e['file_id'] in carriers and e['inclusion_state'] == 'INCLUDED']
    elif language == 'python':
        selected = [e for e in c.entities.values() if e['kind'] == 'MODULE' and e['file_id'] in carriers and e['availability'] == 'AVAILABLE']
    else:
        selected = [{'id': fid, 'file_id': fid, 'kind': 'FILE' if language == 'go' else 'PHYSICAL_SOURCE'} for fid in carriers]
    selected.sort(key=lambda e: (c.files[e['file_id']]['path'].encode(), span_pair(e['span']) if e.get('span') else (0, 0), e['id'].encode()))
    units = []
    documents = []
    for ordinal, e in enumerate(selected):
        fid = e['file_id']
        extent = e.get('span')
        parts = slice_segments(approved[fid], extent) if extent else approved[fid]
        row = {'ordinal': ordinal, 'id': e['id'], 'alias': e['id'], 'unit_id': e['id'], 'file_id': fid,
               'path': c.files[fid]['path'], 'kind': e['kind'], 'native_owner': e.get('owner_id'),
               'file_role': 'CARRIER_FILE', 'segments': segment_records(parts), 'native_span': extent,
               'source_view_identity': sha(canonical(segment_records(c.chunks[fid])))}
        units.append(row)
        content = b'\n'.join(p['bytes'] for p in parts).decode('utf-8')
        documents.append({**row, 'content': content, 'content_sha256': sha(content.encode()),
                          'inserted_lf_after_segment': list(range(max(0, len(parts)-1)))})
    ids = [u['id'] for u in units]
    ix = {uid: i for i, uid in enumerate(ids)}
    by_file = {u['file_id']: u['id'] for u in units}
    owners = {eid: e.get('owner_id') for eid, e in c.entities.items()}
    if language == 'java':
        for ext in c.bundle['extensions']:
            if ext['namespace'].endswith('staticsemantics'):
                for e in ext['payload']['declarations']:
                    owners[e['id']] = e.get('base_entity_id') or e.get('owner_id')

    def unit_for(eid):
        if language != 'java':
            e = entity_lookup.get(eid)
            if language == 'python' and e and e.get('span'):
                a, b = span_pair(e['span'])
                if any(low <= a and b <= high for low, high in holes[e['file_id']]):
                    return None
            return by_file.get(e['file_id']) if e else by_file.get(eid)
        visited = set()
        while eid and eid not in ix:
            require(eid not in visited, 'owner cycle')
            visited.add(eid)
            eid = owners.get(eid)
        return eid

    if language == 'go':
        operations = [e for e in c.entities.values() if e['file_id'] in carriers and e['kind'] in ('METHOD', 'FUNCTION', 'CLOSURE') and e.get('origin') == 'AUTHORED' and e.get('span')]
    else:
        operations = [e for e in c.entities.values() if e['file_id'] in carriers and e['kind'] == 'EXECUTABLE' and e.get('span') and e.get('origin') != 'LANGUAGE_IMPLICIT' and e.get('availability', 'AVAILABLE') == 'AVAILABLE']
    # Mixed context declarations and descendants remain raw but never become operations.
    operations = [e for e in operations if not any(a <= span_pair(e['span'])[0] and span_pair(e['span'])[1] <= b for a, b in holes[e['file_id']])]
    operations.sort(key=lambda e: (c.files[e['file_id']]['path'].encode(), e.get('context_id', '').encode(), span_pair(e['span']), e['id'].encode()))
    nodes, op_documents = [], []
    for i, e in enumerate(operations):
        parts = []
        for span in e.get('source_segments', [e['span']]):
            parts.extend(slice_segments(approved[e['file_id']], span))
        row = {'ordinal': i, 'alias': e['id'], 'entity_id': e['id'], 'unit_id': e['id'], 'file_id': e['file_id'],
               'owner_id': e.get('owner_id') or '', 'native_kind': e.get('native_kind', e['kind']),
               'context_id': e.get('context_id', ''), 'span': e['span'], 'segments': segment_records(parts)}
        nodes.append(row)
        content = b'\n'.join(p['bytes'] for p in parts).decode('utf-8')
        op_documents.append({**row, 'content': content, 'content_sha256': sha(content.encode()), 'inserted_lf_after_segment': list(range(max(0, len(parts)-1)))})
    opix = {e['id']: i for i, e in enumerate(operations)}
    C = np.zeros((len(ids), len(ids)), dtype=np.float64)
    R = C.copy()
    A = np.zeros((len(operations), len(operations)), dtype=np.float64)
    ledger, contributions, op_edges = [], [], []

    def record(pointer, identity, source, target, channel, native_status, strong, call=False, op=False, group=None):
        a, b = unit_for(source), unit_for(target)
        reason = 'ADMITTED' if strong and a in ix and b in ix else ('NON_STRONG_OR_UNSUPPORTED' if not strong else 'SOURCE_OR_TARGET_CONTEXT')
        row = {'pointer': pointer, 'id': identity, 'source_native_id': source, 'target_native_id': target,
               'channel': channel, 'native_status': native_status, 'disposition': reason,
               'source_unit_id': a, 'target_unit_id': b}
        ledger.append(row)
        if reason == 'ADMITTED':
            R[ix[a], ix[b]] += 1
            if call:
                C[ix[a], ix[b]] += 1
            contributions.append({**row, 'call_channel': call, 'weight': 1, 'authored_group': group})
        if op and strong and source in opix and target in opix:
            op_edges.append({'id': identity, 'source': source, 'target': target, 'pointer': pointer, 'native_status': native_status})
            if source != target:
                A[opix[source], opix[target]] = A[opix[target], opix[source]] = 1

    if language == 'java':
        for i, s in enumerate(c.bundle['invocation_sites']):
            r = s['declared_target']
            target = r.get('target', {}).get('stable_id')
            strong = r['status'] == 'RESOLVED_LOCAL' and r.get('target', {}).get('reference_kind') == 'LOCAL'
            call = s['kind'] == 'METHOD_CALL'
            if call:
                record('/invocation_sites/'+str(i), s['id'], s['caller_id'], target, s['kind'], r, strong, call=True, op=True)
            else:
                # Constructor calls are MAGNET edges only, method references never execution edges.
                record('/invocation_sites/'+str(i), s['id'], s['caller_id'], target, s['kind'], r, False)
                if s['kind'] == 'CONSTRUCTOR_CALL' and strong and s['caller_id'] in opix and target in opix:
                    a, b = s['caller_id'], target
                    op_edges.append({'id': s['id'], 'source': a, 'target': b, 'pointer': '/invocation_sites/'+str(i), 'native_status': r})
                    if a != b:
                        A[opix[a], opix[b]] = A[opix[b], opix[a]] = 1
        for i, ext in enumerate(c.bundle['extensions']):
            if ext['namespace'].endswith('staticsemantics'):
                for j, r in enumerate(ext['payload']['structural_relations']):
                    record(f'/extensions/{i}/payload/structural_relations/{j}', r['id'], r['source_declaration_id'], r.get('resolved_target'), r['kind'], r['resolution_status'], r['kind'] in RLDEC_STRUCTURAL_KINDS and r['resolution_status'] == 'RESOLVED_LOCAL')
    elif language == 'python':
        groups = set()
        for i, r in enumerate(c.bundle['relations']):
            site = r['site']; target = r.get('target', {}).get('id'); channel = r['question']
            strong = r['status'] == 'RESOLVED_LOCAL' and r['completeness'] == 'COMPLETE_WITHIN_CONTEXT' and not r['unknown_remainder'] and r['type_purpose'] == 'RUNTIME' and r['guard'] in ('UNCONDITIONAL', 'CONDITIONAL', 'RUNTIME_BRANCH')
            strong &= channel in ('CALLABLE_DECLARATION', 'BASE_DECLARATION', 'IMPORT_TARGET')
            a, b = span_pair(site['span'])
            strong &= not any(low < b and a < high for low, high in holes[site['file_id']])
            if channel == 'IMPORT_TARGET':
                strong &= r['route_complete'] and r['route'] in ('PROVIDER', 'DIRECT_SUBMODULE')
            group = (channel, site['id'], by_file.get(site['file_id']), unit_for(target))
            strong &= group not in groups
            if strong:
                groups.add(group)
            record('/relations/'+str(i), r['id'], site['evaluation_owner_id'], target, channel,
                   {k: r.get(k) for k in ('status', 'completeness', 'unknown_remainder', 'candidates', 'cause', 'guard', 'type_purpose', 'route', 'route_complete')}, strong,
                   call=channel == 'CALLABLE_DECLARATION', op=channel == 'CALLABLE_DECLARATION', group=list(group))
    elif language == 'js':
        groups = defaultdict(list)
        for i, s in enumerate(c.bundle['invocation_sites']):
            if s['kind'] not in ('CALL', 'NEW', 'TAGGED_TEMPLATE'):
                record('/invocation_sites/'+str(i), s['id'], s['caller_id'], None, s['kind'], s['declared_target'], False)
                continue
            r = s['declared_target']; target = r.get('target', {}).get('stable_id'); t = c.entities.get(target, {})
            strong = r['status'] == 'RESOLVED_LOCAL' and r.get('candidate_completeness') == 'COMPLETE' and r.get('target', {}).get('reference_kind') == 'LOCAL' and t.get('kind') in (('CLASS', 'EXECUTABLE') if s['kind'] == 'NEW' else ('EXECUTABLE',))
            target_locus = (t.get('file_id'), t.get('kind'), span_pair(t['span']) if t.get('span') else None)
            signature = (s['file_id'], s['kind'], span_pair(s['span']))
            groups[signature].append((i, s, target, target_locus, strong))
        for signature, witnesses in sorted(groups.items()):
            accepted = all(w[4] for w in witnesses) and len({w[3] for w in witnesses}) == 1
            for k, (i, s, target, _, strong) in enumerate(witnesses):
                record('/invocation_sites/'+str(i), s['id'], s['caller_id'], target, s['kind'], s['declared_target'], accepted and k == 0, call=True, op=False, group=signature)
                if strong and s['caller_id'] in opix and target in opix:
                    a, b = s['caller_id'], target
                    op_edges.append({'id': s['id'], 'source': a, 'target': b, 'pointer': '/invocation_sites/'+str(i), 'native_status': s['declared_target']})
                    if a != b:
                        A[opix[a], opix[b]] = A[opix[b], opix[a]] = 1
    else:
        seen_pairs = set()
        for i, r in enumerate(c.bundle['records']):
            d = r['data']; kind = d.get('kind')
            if r['family'] == 'occurrence' and kind in ('CALL', 'TYPE_USE'):
                ref = d.get('binding', {}).get('target', {}) if kind == 'CALL' else d.get('target', {})
                strong = ref.get('scope') == 'LOCAL'
                if kind == 'CALL':
                    strong &= d['binding']['status'] == 'BOUND' and (d['dispatch']['kind'], d['dispatch']['status']) in {('DIRECT', 'STATIC_DECLARATION'), ('INTERFACE', 'UNKNOWN')}
                else:
                    strong &= d['type_status'] == 'KNOWN'
                source = d.get('owner', {}).get('id')
                if source not in c.entities:
                    source = d['file']['id']
                record('/records/'+str(i), r['id'], source, ref.get('id'), kind, d.get('binding', {'type_status': d.get('type_status'), 'target': ref}), strong, call=kind == 'CALL', op=kind == 'CALL')
            elif r['family'] == 'relation':
                pair = (d['source']['id'], d['target']['id'])
                record('/records/'+str(i), r['id'], *pair, d['kind'], d, pair not in seen_pairs)
                seen_pairs.add(pair)
    counts = {uid: Counter() for uid in ids}
    token_sources = []
    if language == 'java':
        mask = default_excluded_tokens()
        for i, f in enumerate(c.bundle['lexical_facts']):
            uid = unit_for(f.get('target_id') or f.get('owner_id'))
            if uid in ix:
                counts[uid].update(tokenize(f['raw_text'], excluded_tokens=mask))
                token_sources.append({'unit_id': uid, 'pointer': '/lexical_facts/'+str(i), 'id': f['id'], 'span': f['span']})
    elif language == 'go':
        for i, r in enumerate(c.bundle['records']):
            d = r['data']
            if r['family'] != 'occurrence' or d['file']['id'] not in by_file:
                continue
            fid = d['file']['id']; kind = d['kind']
            eligible = kind == 'COMMENT' or (kind == 'IDENTIFIER' and d['role'] not in ('PACKAGE', 'LABEL') and d['source_text'] != '_')
            if eligible and not any(a < span_pair(d['span'])[1] and span_pair(d['span'])[0] < b for a, b in holes[fid]):
                uid = by_file[fid]
                counts[uid].update(tokenize(d['source_text'], excluded_tokens=()))
                token_sources.append({'unit_id': uid, 'pointer': '/records/'+str(i), 'id': r['id'], 'span': d['span']})
    else:
        mask = english_stopwords() | (TOKENS if language == 'js' else {k.lower() for k in KEYWORDS_314})
        for d in documents:
            counts[d['id']].update(tokenize(d['content'], excluded_tokens=mask))
            token_sources.append({'unit_id': d['id'], 'file_id': d['file_id'], 'segments': d['segments']})
    tfidf = build_tfidf(ids, {}, token_counts_by_id=counts)
    vocabulary = {'terms': list(tfidf.vocabulary), 'df': list(tfidf.document_frequencies), 'idf': list(tfidf.inverse_document_frequencies),
                  'raw_counts': {key: dict(sorted(value.items())) for key, value in counts.items()},
                  'similarity_columns': [i for i, df in enumerate(tfidf.document_frequencies) if df <= len(ids)//2],
                  'formula': 'raw TF * (ln((N+1)/(df+1))+1); row L2; S=T[:,df<=floor(N/2)] @ transpose without renormalization'}
    mapping = []
    for eid, e in c.entities.items():
        fid = e.get('file_id')
        if not fid:
            continue
        uid = unit_for(eid)
        mapping.append({'native_id': eid, 'native_kind': e.get('kind'), 'file_id': fid, 'path': c.files[fid]['path'],
                        'native_span': e.get('span'), 'native_owner_id': e.get('owner_id'), 'unit_id': uid,
                        'row': ix.get(uid), 'operation_row': opix.get(eid), 'role': c.roles[c.files[fid]['path']]['file_role'],
                        'aggregation': 'MANY_DECLARATIONS_TO_UNIT' if uid else 'CONTEXT_OR_NO_ADMITTED_OWNER',
                        'implicit': e.get('origin') == 'LANGUAGE_IMPLICIT'})
    observation = {'unit_count': len(units), 'operation_count': len(nodes), 'native_declarations': len(c.entities),
                   'call_contributions': int(C.sum()), 'rldec_contributions': int(R.sum()), 'operation_occurrences': len(op_edges),
                   'structural_shape': list(C.shape), 'tfidf_shape': list(tfidf.matrix.shape), 'adjacency_shape': list(A.shape),
                   'call_zero_rows': np.flatnonzero(C.sum(axis=1) == 0).tolist(), 'operation_isolates': np.flatnonzero(A.sum(axis=1) == 0).tolist(),
                   'native_dispositions': dict(Counter(r['disposition'] for r in ledger)), 'numeric_tokens': sum(sum(v.values()) for v in counts.values()),
                   'feature_withheld_spans': {fid: holes[fid] for fid in holes if holes[fid]},
                   'context_file_count': len(c.files)-len(carriers), 'comparison': 'NOT_QUALIFIED; file/MODULE mappings may be non-injective'}
    return dict(units=units, documents=documents, nodes=nodes, op_documents=op_documents, C=C, R=R, T=tfidf.matrix,
                S=rldec_similarity(tfidf), A=A, ledger=ledger, contributions=contributions, op_edges=op_edges,
                vocabulary=vocabulary, token_sources=token_sources, mapping=mapping, observation=observation)
