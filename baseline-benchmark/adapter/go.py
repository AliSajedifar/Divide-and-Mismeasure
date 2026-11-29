from collections import Counter, defaultdict
from adapter.coordinates import captured
from adapter.lexical import aggregate, terms
from adapter.reduce import Calls, entity, file_index


def read(store, config, subject):
    files = file_index(store, 'file')
    declarations = store.index('declaration')
    units = {f['id']: entity(f, f, 'FILE') for f in files.values() if f.get('semantic_inclusion') == 'SELECTED' and f['path'].endswith('.go')}
    imports, seen, tokens = defaultdict(list), defaultdict(set), defaultdict(Counter)
    traces = []
    calls = Calls(traces)
    for row in store.rows('occurrence'):
        d = row['data']
        if d['kind'] == 'IMPORT':
            imports[d['file']['id']].append((d['span']['start'], d['span']['end']))
    token_examples = {}
    for row in store.rows('occurrence'):
        d = row['data']
        if d['kind'] == 'IDENTIFIER':
            file_id = d['file']['id']
            if file_id not in units:
                continue
            span = d['span']
            key = span['start'], span['end']
            if span['file']['id'] != file_id:
                raise ValueError('Conflicting Go identifier physical file')
            if d.get('role') == 'PACKAGE' or any(a <= key[0] and key[1] <= b for a, b in imports[file_id]):
                continue
            if key not in seen[file_id]:
                seen[file_id].add(key)
                tokens[file_id].update(terms(d['source_text'], 'go'))
                token_examples.setdefault(file_id, {'spelling': d['source_text'], 'start': key[0], 'end': key[1], 'occurrence_id': row['id'], 'role': d.get('role')})
        elif d['kind'] == 'CALL':
            calls.carriers += 1
            binding = d.get('binding', {})
            calls.observe_native(binding.get('status'), binding.get('target', {}).get('scope'))
            if binding.get('status') != 'BOUND' or binding.get('target', {}).get('scope') != 'LOCAL':
                calls.unqualified(binding.get('status'), binding.get('target', {}).get('scope'))
                continue
            try:
                target = declarations[binding['target']['id']]['data']
                source_file, target_file = d['file']['id'], target['file']['id']
                if d['span']['file']['id'] != source_file:
                    raise ValueError('Go call span file disagreement')
                if target_file not in files or source_file not in files:
                    raise ValueError('Missing Go physical source mapping')
                calls.add(source_file if source_file in units else None, target_file if target_file in units else None, (source_file, d['span']['start'], d['span']['end']), {'native_locator': 'records[family=occurrence]', 'carrier_id': row['id'], 'site': {'span': d['span'], 'owner': d.get('owner')}, 'native_target': binding['target'], 'target_declaration_file': target['file'], 'target_semantic_owner': target.get('owner'), 'dispatch': d.get('dispatch')})
            except (KeyError, ValueError, TypeError) as exc:
                calls.error(exc)
    for row in store.rows('file'):
        if row['id'] not in units:
            continue
        d, file_id = row['data'], row['id']
        state = 'complete' if d.get('parse_status') == 'OK' else 'partial' if seen[file_id] else 'unavailable'
        reason = [] if state == 'complete' else ['native_parse_' + str(d.get('parse_status'))]
        try:
            raw = captured(d, 'go')
            example = token_examples.get(file_id)
            if example and raw[example['start']:example['end']].decode('utf-8') != example['spelling']:
                raise ValueError('Go token coordinate/spelling disagreement')
            if example and not any(t.get('kind') == 'lexical' for t in traces):
                traces.append({'kind': 'lexical', 'unit_id': file_id, 'path': d['path'], 'coordinate_domain': 'original_bytes', 'token': example, 'source_slice': raw[max(0, example['start']-30):example['end']+50].decode('utf-8', errors='replace'), 'route': 'native IDENTIFIER; PACKAGE and contained IMPORT aliases excluded'})
        except (KeyError, ValueError) as exc:
            reason.append(str(exc))
            state = 'unavailable'
        units[file_id]['lexical'] = aggregate([state], tokens[file_id], reason)
    return list(units.values()), calls.finish(), traces, {'entity_unit': 'FILE', 'lexical_route': 'native IDENTIFIER occurrences', 'identifier_occurrences_in_population': sum(map(len, seen.values()))}
