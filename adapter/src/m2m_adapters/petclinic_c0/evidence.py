"""Complete declaration/view routing, separate from model features and scoring."""
from collections import Counter

from .common import canonical, require, segment_records, sha, span_pair, write


def record(c, e, work):
    rows = []
    file_units = {c.entities[uid]['file_id'] if uid in c.entities else uid: uid for uid in e['axis']}
    axis = {uid: i for i, uid in enumerate(e['axis'])}
    op_axis = {uid: i for i, uid in enumerate(e['op_axis'])}
    all_declarations = dict(c.entities)
    extension_rows = []
    for i, ext in enumerate(c.bundle.get('extensions', [])):
        for j, d in enumerate(ext['payload'].get('declarations', [])):
            fid = d.get('file_id') or ext['payload']['source_file_id']
            row = {**d, 'file_id': fid}
            require(row['id'] not in all_declarations, 'extension/base identity collision')
            all_declarations[row['id']] = row
            extension_rows.append((f'/extensions/{i}/payload/declarations/{j}', row))
    def unit_for(d):
        if c.language != 'java':
            if c.language == 'python' and d.get('span'):
                start, stop = span_pair(d['span'])
                if any(a <= start and stop <= b for a, b in e['excluded'].get(d['file_id'], [])):
                    return None
            return file_units.get(d['file_id'])
        key = d.get('base_entity_id') or d['id']; seen = set()
        while key not in axis and key:
            require(key not in seen, 'complete declaration owner cycle')
            seen.add(key)
            value = all_declarations.get(key, {})
            key = value.get('base_entity_id') or value.get('owner_id')
        return key
    def add(pointer, d, family):
        fid = d['file_id']; uid = unit_for(d)
        span = d.get('span', d.get('declaration_span'))
        rows.append({'pointer': pointer, 'native_id': d['id'], 'native_family': family, 'native_kind': d.get('kind'),
                     'file_id': fid, 'path': c.files[fid]['path'], 'source_role': c.roles[c.files[fid]['path']]['file_role'],
                     'source_span': span, 'owner_id': d.get('owner_id'), 'base_entity_id': d.get('base_entity_id'),
                     'unit_id': uid, 'unit_ordinal': axis.get(uid), 'operation_ordinal': op_axis.get(d.get('base_entity_id') or d['id']),
                     'detail_not_additional_occurrence': family == 'EXTENSION_DECLARATION',
                     'source_view_identity': sha(canonical(segment_records(c.chunks.get(fid, [])))),
                     'scored_entity_status': 'NOT_ESTABLISHED_BY_CARRIER_MEMBERSHIP'})
    if c.language == 'go':
        for i, r in enumerate(c.bundle['records']):
            if r['family'] == 'declaration':
                add('/records/'+str(i), c.entities[r['id']], 'DECLARATION')
    else:
        for i, d in enumerate(c.bundle['entities']):
            add('/entities/'+str(i), d, 'ENTITY')
    for pointer, d in extension_rows:
        add(pointer, d, 'EXTENSION_DECLARATION')
    if c.language == 'python':
        for i, b in enumerate(c.bundle['build_units']):
            for j, p in enumerate(b.get('provider_symbols', [])):
                add(f'/build_units/{i}/provider_symbols/{j}', p, 'PROVIDER')
    multiplicity = Counter(r['unit_id'] for r in rows if r['unit_id'] and r['native_family'] != 'EXTENSION_DECLARATION')
    files = []
    for fid, f in c.files.items():
        files.append({'native_file_id': fid, 'path': f['path'], 'operational_role': c.roles[f['path']]['file_role'],
                      'native_role': f.get('source_set_role', f.get('role')), 'original_sha256': f.get('original_hash', f.get('sha256')),
                      'native_view_id': f.get('source_view', {}).get('view_sha256'),
                      'admitted_original_segments': segment_records(c.chunks.get(fid, [])),
                      'feature_withheld_spans': e['excluded'].get(fid, []),
                      'carrier_unit': file_units.get(fid) if c.language != 'java' else None,
                      'carrier_permission': 'SEPARATE_FROM_SOURCE_VIEW', 'original_hash_policy': f.get('source_view', {}).get('original_hash_verification', 'RECOMPUTED_FROM_CAPTURED_ORIGINAL_BYTES' if fid in c.chunks else 'INVENTORY_ONLY')})
    result = {'language': c.language, 'declarations': rows, 'source_views': files,
              'counts': {'native_mapping_rows': len(rows), 'families': dict(Counter(r['native_family'] for r in rows)), 'operational_file_roles': dict(Counter(r['operational_role'] for r in files))},
              'many_to_one_declaration_counts': dict(multiplicity), 'granularity_comparison': 'UNESTABLISHED',
              'parser_exclusions': c.bundle.get('analysis', {}).get('interpretation', {}).get('source_view'),
              'implicit': [r['native_id'] for r in rows if all_declarations.get(r['native_id'], {}).get('origin') == 'LANGUAGE_IMPLICIT' or all_declarations.get(r['native_id'], {}).get('implicit')],
              'mapping_payload_read': False}
    write(work / 'checks' / (c.language+'-complete-native-view-map.json'), result)
    return result
