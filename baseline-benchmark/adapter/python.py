import base64
from collections import Counter
from adapter.coordinates import captured
from adapter.lexical import Helper, aggregate, count_identifiers
from adapter.reduce import Calls, entity, file_index, owner_unit
from common.contracts import ContractError


def read(store, config, subject):
    files, native = file_index(store), store.index('entities')
    units = {}
    by_file = {}
    traces = []
    for row in native.values():
        if row['kind'] != 'MODULE':
            continue
        file = files[row['file_id']]
        if file['parse_status'] != 'PARSED' or file['role'] == 'RESOLUTION_ONLY':
            continue
        if file['id'] in by_file:
            raise ContractError('Multiple Python MODULEs for one physical source')
        units[row['id']] = entity(row, file, 'MODULE')
        by_file[file['id']] = row['id']
    # All ownership used for U must agree with its physical source.
    for unit in units.values():
        owner_unit(unit['id'], native, units, unit['file_id'])
    calls = Calls(traces)
    for row in store.rows('relations'):
        if row.get('kind') != 'INVOKES_DECLARED' or row.get('question') != 'CALLABLE_DECLARATION':
            continue
        calls.carriers += 1
        calls.observe_native(row.get('status'), row.get('target', {}).get('locality'), row.get('completeness'))
        if row.get('status')=='RESOLVED_LOCAL' and row.get('target',{}).get('locality')!='LOCAL':
            calls.error(ValueError('Contradictory Python claimed-local target'))
            continue
        if row.get('status') != 'RESOLVED_LOCAL' or row.get('completeness') != 'COMPLETE_WITHIN_CONTEXT' or row.get('unknown_remainder') is not False or row.get('_candidate_count', 0):
            calls.unqualified(row.get('status'), row.get('target', {}).get('locality'), row.get('completeness'), row.get('_candidate_count', 0))
            continue
        try:
            target, site = row['target'], row['site']
            if target.get('locality') != 'LOCAL' or target.get('address_kind') != 'ENTITY' or site['kind'] != 'CALL':
                calls.exclude('nonlocal_or_noncall')
                continue
            target_entity = native[target['id']]
            if target_entity['kind'] not in ('EXECUTABLE', 'TYPE'):
                calls.exclude('noncallable_target')
                continue
            source = owner_unit(site['owner_id'], native, units, site['file_id'])
            if source != by_file.get(site['file_id']):
                raise ContractError('Python call owner differs from physical module')
            target_unit = owner_unit(target['id'], native, units, target_entity['file_id'])
            calls.add(source, target_unit, (site['file_id'], *site['span']), {'native_locator': 'relations', 'carrier_id': row['id'], 'site': site, 'native_target': target, 'target_kind': target_entity['kind'], 'target_owner_id': target_entity.get('owner_id')}, row.get('context_id'))
        except (KeyError, ValueError, TypeError) as exc:
            calls.error(exc)
    helper = None
    helper_error = None
    try:
        helper = Helper('python', config)
    except (OSError, ValueError) as exc:
        helper_error = str(exc)
    try:
        for file in store.rows('source_files'):
            if file['id'] not in by_file:
                continue
            unit = units[by_file[file['id']]]
            try:
                if helper is None:
                    raise ValueError('helper_unavailable: ' + helper_error)
                raw = captured(file, 'python')
                response = helper.request(file_id=file['id'], bytes_base64=base64.b64encode(raw).decode('ascii'))
                identifiers = response['identifiers']
                for token in identifiers:
                    if raw[token['start']:token['end']].decode('utf-8') != token['spelling']:
                        raise ValueError('Python token coordinate/spelling disagreement')
                unit['lexical'] = aggregate([response['state']], count_identifiers(identifiers, 'python'), response['diagnostics'])
                if identifiers and not any(t.get('kind') == 'lexical' for t in traces):
                    token = identifiers[0]
                    traces.append({'kind': 'lexical', 'unit_id': unit['id'], 'file_id': file['id'], 'path': file['path'], 'native_role': file['role'], 'coordinate_domain': 'original_bytes', 'token': token, 'source_slice': raw[max(0, token['start']-30):token['end']+50].decode('utf-8', errors='replace'), 'route': 'captured bytes; AST import exclusion; tokenize NAME including interpolated expressions'})
            except (KeyError, ValueError, OSError) as exc:
                unit['lexical'] = aggregate([], Counter(), [str(exc)])
    finally:
        if helper:
            helper.close()
    return list(units.values()), calls.finish(), traces, {'entity_unit': 'MODULE', 'lexical_helper': helper.handshake if helper else {'error': helper_error}, 'admitted_files_without_module': sorted(f['path'] for f in files.values() if f.get('parse_status') == 'PARSED' and f.get('role') != 'RESOLUTION_ONLY' and f['id'] not in by_file)}
