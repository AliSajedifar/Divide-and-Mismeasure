from collections import Counter, defaultdict
from adapter.coordinates import Coordinates, captured
from adapter.lexical import Helper, aggregate, terms
from adapter.reduce import Calls, entity, file_index, owner_unit


def innermost(token_start, token_end, type_rows):
    containing = [t for t in type_rows if t['span']['start_utf8_byte'] <= token_start and token_end <= t['span']['end_utf8_byte']]
    if not containing:
        return None
    containing.sort(key=lambda t: (t['span']['end_utf8_byte'] - t['span']['start_utf8_byte'], t['id']))
    if len(containing) > 1 and containing[0]['span'] == containing[1]['span']:
        raise ValueError('Ambiguous coincident native TYPE spans')
    return containing[0]['id']


def read(store, config, subject):
    files, native = file_index(store), store.index('entities')
    roots, builds, sites = store.index('source_roots'), store.index('build_units'), store.index('invocation_sites')
    units, by_file, traces = {}, defaultdict(list), []
    for row in native.values():
        if row['kind'] != 'TYPE' or row.get('inclusion_state') != 'INCLUDED' or not row.get('span'):
            continue
        file = files[row['file_id']]
        if file.get('inclusion_state') != 'INCLUDED' or file.get('source_set_role') != 'PRODUCTION':
            continue
        if row['span']['file_id'] != file['id']:
            raise ValueError('Conflicting Java TYPE physical file')
        units[row['id']] = entity(row, file, 'TYPE')
        by_file[file['id']].append(row)
    for unit in units.values():
        ancestor = native[unit['id']].get('owner_id')
        seen = {unit['id']}
        while ancestor:
            if ancestor in seen:
                raise ValueError('Cyclic Java TYPE ownership')
            seen.add(ancestor)
            parent = native[ancestor]
            if parent.get('file_id') not in (None, unit['file_id']):
                raise ValueError('Conflicting Java TYPE owner file')
            ancestor = parent.get('owner_id')
    calls = Calls(traces)
    for row in store.rows('relations'):
        if row['kind'] != 'INVOKES_DECLARED':
            continue
        calls.carriers += 1
        declared = row.get('declared_target', {})
        calls.observe_native(declared.get('status'), declared.get('target', {}).get('reference_kind'), declared.get('candidate_completeness'))
        if declared.get('status')=='RESOLVED_LOCAL' and declared.get('target',{}).get('reference_kind')!='LOCAL':
            calls.error(ValueError('Contradictory Java claimed-local reference'))
            continue
        if declared.get('status') != 'RESOLVED_LOCAL' or declared.get('target', {}).get('reference_kind') != 'LOCAL' or declared.get('_candidate_count', 0):
            calls.unqualified(declared.get('status'), declared.get('target', {}).get('reference_kind'), declared.get('candidate_completeness'), declared.get('_candidate_count', 0))
            continue
        try:
            site = sites[row['site_id']]
            if site['kind'] not in ('METHOD_CALL', 'CONSTRUCTOR_CALL'):
                calls.exclude('noncall_site')
                continue
            target = declared['target']['stable_id']
            if row['target_reference']['stable_id'] != target or row['target_reference']['reference_kind'] != 'LOCAL' or site['declared_target']['target']['stable_id'] != target or site['declared_target']['status'] != 'RESOLVED_LOCAL' or site['caller_id'] != row['source_id']:
                raise ValueError('Java site/relation target or caller disagreement')
            if native[target]['kind'] != 'EXECUTABLE' or native[row['source_id']]['kind'] != 'EXECUTABLE':
                raise ValueError('Java invocation endpoint is not executable')
            source_unit = owner_unit(row['source_id'], native, units, site['file_id'])
            target_unit = owner_unit(target, native, units, native[target]['file_id'])
            calls.add(source_unit, target_unit, (site['file_id'], site['span']['start_original_byte'], site['span']['end_original_byte'], site['kind']), {'native_locator': 'relations[kind=INVOKES_DECLARED]', 'carrier_id': row['id'], 'site': site, 'native_target': declared['target'], 'source_executable': row['source_id'], 'target_owner': native[target].get('owner_id')})
        except (KeyError, ValueError, TypeError) as exc:
            calls.error(exc)
    helper, helper_error = None, None
    try:
        helper = Helper('java', config)
    except (OSError, ValueError) as exc:
        helper_error = str(exc)
    try:
        for file in store.rows('source_files'):
            if file['id'] not in by_file:
                continue
            counts = defaultdict(Counter)
            try:
                if helper is None:
                    raise ValueError('helper_unavailable: ' + helper_error)
                raw = captured(file, 'java')
                coords = Coordinates(file['canonical_utf8_text'], raw, file['encoding'])
                build = builds[roots[file['source_root_id']]['build_unit_id']]
                response = helper.request(file_id=file['id'], text=coords.text, syntax_profile={'compiler_level': str(build['compiler_level']), 'compiler_options': build.get('compiler_options', {})})
                seen = set()
                for token in response['identifiers']:
                    key = token['start'], token['end']
                    if key in seen:
                        continue
                    seen.add(key)
                    a, b = coords.u16_to_utf8[key[0]], coords.u16_to_utf8[key[1]]
                    unit_id = innermost(a, b, by_file[file['id']])
                    if unit_id:
                        counts[unit_id].update(terms(token['decoded_name'], 'java'))
                        if not any(t.get('kind') == 'lexical' for t in traces):
                            traces.append({'kind': 'lexical', 'unit_id': unit_id, 'path': file['path'], 'coordinate_domain': 'decoded_utf16', 'token': token, 'canonical_utf8_span': [a, b], 'original_byte_span': [coords.u16_to_original[key[0]], coords.u16_to_original[key[1]]], 'source_slice': coords.text[max(0, coords.u16_to_cp[key[0]]-20):coords.u16_to_cp[key[1]]+50], 'route': 'JDT SimpleName; innermost native TYPE; imports/package/Javadoc excluded'})
                for row in by_file[file['id']]:
                    units[row['id']]['lexical'] = aggregate([response['state']], counts[row['id']], response['diagnostics'])
            except (KeyError, ValueError, OSError) as exc:
                for row in by_file[file['id']]:
                    units[row['id']]['lexical'] = aggregate([], Counter(), [str(exc)])
    finally:
        if helper:
            helper.close()
    return list(units.values()), calls.finish(), traces, {'entity_unit': 'TYPE', 'lexical_helper': helper.handshake if helper else {'error': helper_error}, 'production_sources_without_type': sorted(f['path'] for f in files.values() if f.get('inclusion_state') == 'INCLUDED' and f.get('source_set_role') == 'PRODUCTION' and f['id'] not in by_file)}
