"""RC1 physical-file projection with deferred extension headers and context union."""
import hashlib
from collections import Counter, defaultdict
from pathlib import Path
from adapter.coordinates import AuthoredMappingLoss, Coordinates, captured, coalesce, map_token
from adapter.lexical import Helper, aggregate, terms
from adapter.reduce import Calls, entity, file_index
from adapter.stream import Store
from common.io import read_json, write_json


def read(store, config, subject):
    files, native = file_index(store), store.index('entities')
    inventory = read_json(subject['frozen_inventory'])
    required = {e['path']: e for e in inventory['entries'] if e['disposition'] == 'REQUIRED_NATIVE_SOURCE' and e['semantic_input'] is True}
    if len(required) != sum(e['disposition'] == 'REQUIRED_NATIVE_SOURCE' and e['semantic_input'] is True for e in inventory['entries']):
        raise ValueError('Duplicate frozen source path')
    by_path = {}
    for file in files.values():
        if file['path'] in by_path:
            raise ValueError('Conflicting native physical paths')
        by_path[file['path']] = file
    if set(required) - set(by_path):
        raise ValueError('Missing required selected physical-file mapping')
    units = {by_path[path]['id']: entity(by_path[path], by_path[path], 'FILE') for path in required}
    headers = defaultdict(dict)
    for row in store.rows('extension_headers'):
        headers[row['extension']][row['key']] = row['value']
    def leaves(family, kind):
        result = {}
        for row in store.rows(family):
            header = headers[row['extension']]
            if header.get('payload_kind') != kind:
                continue
            data = row['data']
            if kind == 'SOURCE_SEMANTICS' and data.get('file_id') != header.get('source_file_id'):
                raise ValueError('Extension/file ownership disagreement')
            if data['id'] in result and result[data['id']] != data:
                raise ValueError('Conflicting JS native identity')
            result[data['id']] = data
        return result
    contexts = leaves('contexts', 'CONTEXT_CATALOG')
    profiles = leaves('syntax_profiles', 'CONTEXT_CATALOG')
    memberships = leaves('memberships', 'CONTEXT_CATALOG')
    regions = leaves('regions', 'SOURCE_SEMANTICS')
    parse_units = leaves('parse_units', 'SOURCE_SEMANTICS')
    member_keys = set()
    for member in memberships.values():
        if member['inclusion_state'] == 'INCLUDED':
            for region_id in member['region_ids']:
                member_keys.add((member['file_id'], member['context_id'], region_id))
    maps_by_ordinal = defaultdict(dict)
    map_text_root = store.root / 'map_text'
    map_text_root.mkdir(exist_ok=True)
    for row in store.rows('map_headers'):
        if headers[row['extension']].get('payload_kind') != 'SOURCE_SEMANTICS':
            continue
        mapping = maps_by_ordinal[row['mapping']]
        mapping['_extension'] = row['extension']
        if row['key'] == 'virtual_text':
            write_json(map_text_root / (str(row['mapping']) + '.json'), row['value'])
            mapping['_text_path'] = str(map_text_root / (str(row['mapping']) + '.json'))
        else:
            mapping[row['key']] = row['value']
    for row in store.rows('map_segments'):
        if row['mapping'] in maps_by_ordinal:
            maps_by_ordinal[row['mapping']].setdefault('segments', []).append(row['data'])
    maps = {}
    for mapping in maps_by_ordinal.values():
        if mapping['file_id'] != headers[mapping['_extension']]['source_file_id']:
            raise ValueError('Source map file ownership disagreement')
        if mapping['id'] in maps:
            raise ValueError('Duplicate source map ID')
        maps[mapping['id']] = mapping
    units_by_file, regions_by_file = defaultdict(list), defaultdict(list)
    for unit in parse_units.values():
        units_by_file[unit['file_id']].append(unit)
    for region in regions.values():
        regions_by_file[region['file_id']].append(region)
    semantics = {h['source_file_id']: h for h in headers.values() if h.get('payload_kind') == 'SOURCE_SEMANTICS'}

    def qualify(file_id, context_id, region_id):
        context, region = contexts[context_id], regions[region_id]
        if context.get('syntax_profile_id') not in profiles:
            raise ValueError('Missing context syntax profile')
        return region['file_id'] == file_id and region['admission'] == 'INCLUDED' and context_id in region['context_ids'] and (file_id, context_id, region_id) in member_keys

    traces = []
    calls = Calls(traces)
    site_store = Store(store.root / 'per_file_sites')
    # Rewrite small sites to per-file scratch after their late references are known.
    for site in store.rows('invocation_sites'):
        if site['kind'] not in ('CALL', 'NEW'):
            calls.exclusions['noncall_site'] += 1
            continue
        calls.carriers += 1
        declared = site['declared_target']
        calls.observe_native(declared.get('status'), declared.get('target', {}).get('reference_kind'), declared.get('candidate_completeness'))
        if declared.get('status')=='RESOLVED_LOCAL' and declared.get('target',{}).get('reference_kind')!='LOCAL':
            calls.error(ValueError('Contradictory JS claimed-local target'))
            continue
        if declared.get('status') != 'RESOLVED_LOCAL' or declared.get('candidate_completeness') != 'COMPLETE' or declared.get('target', {}).get('reference_kind') != 'LOCAL' or declared.get('_candidate_count', 0):
            calls.unqualified(declared.get('status'), declared.get('target', {}).get('reference_kind'), declared.get('candidate_completeness'), declared.get('_candidate_count', 0))
            continue
        try:
            caller, target = native[site['caller_id']], native[declared['target']['stable_id']]
            if caller['file_id'] != site['file_id'] or caller['context_id'] != site['context_id']:
                raise ValueError('JS site/caller physical/context disagreement')
            if target['kind'] not in ('CLASS', 'EXECUTABLE'):
                calls.exclude('noncallable_target')
                continue
            if not qualify(site['file_id'], site['context_id'], site['region_id']) or not qualify(target['file_id'], target['context_id'], target['region_id']):
                calls.exclude('outside_admitted_context')
                continue
            if site['file_id'] not in units or target['file_id'] not in units:
                calls.exclude('outside_population')
                continue
            site_store.add(hashlib.sha256(site['file_id'].encode()).hexdigest(), {'site': site, 'target_file_id': target['file_id'], 'native_target_context': target['context_id'], 'native_target_region': target['region_id']})
        except (KeyError, ValueError, TypeError) as exc:
            calls.error(exc)
    helper, helper_error = None, None
    try:
        helper = Helper('javascript', config)
    except (OSError, ValueError) as exc:
        helper_error = str(exc)
    finished_edges, union_sites = [], 0
    try:
        for file in store.rows('source_files'):
            file_id = file['id']
            if file_id not in units:
                continue
            raw, coords = None, None
            source_error = None
            try:
                raw = captured(file, 'javascript')
                if hashlib.sha256(raw).hexdigest() != required[file['path']]['sha256']:
                    raise ValueError('Frozen selected source hash disagreement')
                coords = Coordinates(file['canonical_utf8_text'], raw, file['encoding'])
            except (KeyError, ValueError) as exc:
                source_error = str(exc)
            physical_targets = defaultdict(set)
            for row in site_store.rows(hashlib.sha256(file_id.encode()).hexdigest()):
                site = row['site']
                try:
                    parts = site.get('source_segments') or [site['span']]
                    if any(s['file_id'] != file_id for s in parts):
                        raise ValueError('Call source segment file mismatch')
                    if site.get('source_map_id'):
                        call_map = maps[site['source_map_id']]
                        if call_map['file_id'] != file_id or call_map['context_id'] != site['context_id']:
                            raise ValueError('Call source map context/file disagreement')
                        authored = [s['source_span'] for s in call_map['segments'] if s['kind'] == 'SOURCE']
                        if not all(any(s['start_original_byte'] <= p['start_original_byte'] and p['end_original_byte'] <= s['end_original_byte'] for s in authored) for p in parts):
                            raise ValueError('Call source segment outside authored map')
                    key = (file_id, site['kind'], coalesce([(s['start_original_byte'], s['end_original_byte']) for s in parts]))
                    for a, b in key[2]:
                        if a < 0 or b > file['original_byte_length']:
                            raise ValueError('Call source span outside captured file')
                    physical_targets[key].add(row['target_file_id'])
                    calls.add(file_id, row['target_file_id'], key, {'native_locator': 'invocation_sites', 'carrier_id': site['id'], 'site': site, 'native_target_context': row['native_target_context'], 'native_target_region': row['native_target_region'], 'physical_key': key}, site['context_id'])
                except (KeyError, ValueError, TypeError) as exc:
                    calls.error(exc)
            union_sites += sum(len(v) > 1 for v in physical_targets.values())
            if not calls.failures:
                finished_edges.extend(calls.finish()['edges'])
            calls.sites.clear()
            counts, observations, reasons, seen = Counter(), [], [], set()
            mapping_losses = Counter()
            file_units = units_by_file[file_id]
            admitted = [r for r in regions_by_file[file_id] if r['admission'] == 'INCLUDED' and r['language'] in ('JAVASCRIPT', 'JSX')]
            covered_regions = {r for u in file_units for r in u['region_ids']}
            missing = [r['id'] for r in admitted if r['id'] not in covered_regions]
            if missing:
                observations.append('unavailable')
                reasons.append('admitted_region_without_parse_unit:' + str(len(missing)))
            if not file_units and not admitted:
                # Region evidence, never NOT_ATTEMPTED alone, proves no admitted JS.
                if file_id in semantics and regions_by_file[file_id] and all(r['admission'] == 'DEFERRED' for r in regions_by_file[file_id]):
                    observations.append('complete')
                else:
                    observations.append('unavailable')
                    reasons.append('no_admitted_code_evidence')
            for unit in file_units:
                try:
                    if source_error:
                        raise ValueError(source_error)
                    if helper is None:
                        raise ValueError('helper_unavailable: ' + helper_error)
                    if not unit['region_ids'] or not all(qualify(file_id, unit['context_id'], r) for r in unit['region_ids']):
                        raise ValueError('parse_unit_context_not_admitted')
                    if unit['parse_status'] not in ('PARSED_FULL', 'PARSED_PARTIAL'):
                        raise ValueError('native_parse_unit_' + unit['parse_status'])
                    if unit.get('source_map_id'):
                        mapping = maps[unit['source_map_id']]
                        if mapping['file_id'] != file_id or mapping['context_id'] != unit['context_id'] or set(mapping['region_ids']) != set(unit['region_ids']):
                            raise ValueError('parse_unit_source_map_disagreement')
                        text = read_json(mapping['_text_path'])
                        segments = mapping['segments']
                        if hashlib.sha256(text.encode('utf-8')).hexdigest() != mapping['virtual_text_sha256'] or len(text.encode('utf-16-le')) // 2 != mapping['virtual_utf16_length']:
                            raise ValueError('virtual_text_binding_mismatch')
                    else:
                        if len(unit['region_ids']) != 1:
                            raise ValueError('composite_unit_without_source_map')
                        region = regions[unit['region_ids'][0]]
                        if region.get('region_form') != 'CONTIGUOUS':
                            raise ValueError('noncontiguous_region_without_map')
                        span = region['content_span']
                        text = coords.slice_utf8(span['start_utf8_byte'], span['end_utf8_byte'])
                        segments = [{'kind': 'SOURCE', 'virtual_start_utf16': 0, 'virtual_end_utf16': len(text.encode('utf-16-le')) // 2, 'source_span': span}]
                    response = helper.request(file_id=file_id, text=text, syntax_profile=profiles[unit['syntax_profile_id']])
                    unit_state = 'partial' if (unit['parse_status'] == 'PARSED_PARTIAL' or file.get('parse_status') == 'PARSED_PARTIAL') and response['state'] == 'complete' else response['state']
                    reasons.extend(response['diagnostics'])
                    for token in response['identifiers']:
                        try:
                            physical = map_token(token['start'], token['end'], segments, coords)
                        except AuthoredMappingLoss as exc:
                            mapping_losses[str(exc)] += 1
                            reasons.append('authored_mapping_loss:' + str(exc))
                            if unit_state != 'unavailable':
                                unit_state = 'partial'
                            continue
                        if physical is None:
                            continue
                        if physical in seen:
                            continue
                        seen.add(physical)
                        counts.update(terms(token['decoded_name'], 'javascript'))
                        if not any(t.get('kind') == 'lexical' for t in traces):
                            traces.append({'kind': 'lexical', 'unit_id': file_id, 'path': file['path'], 'parse_unit_id': unit['id'], 'context_id': unit['context_id'], 'coordinate_domain': 'decoded_utf16', 'token': token, 'original_byte_span': physical, 'source_slice': raw[max(0, physical[0]-20):physical[1]+50].decode(file['encoding'], errors='replace'), 'source_segments': segments[:3], 'route': 'Babel admitted native region/map; SOURCE-only physical dedup'})
                    observations.append(unit_state)
                    if unit.get('source_map_id') and not any(t.get('kind') == 'context_segment' for t in traces):
                        traces.append({'kind': 'context_segment', 'unit_id': file_id, 'path': file['path'], 'parse_unit': unit, 'source_map_id': unit['source_map_id'], 'segments': segments[:3], 'container_coverage': semantics.get(file_id, {}).get('container_coverage')})
                except (KeyError, ValueError, OSError) as exc:
                    observations.append('unavailable')
                    reasons.append(str(exc))
            units[file_id]['lexical'] = aggregate(observations, counts, reasons)
            if mapping_losses:
                units[file_id]['lexical']['mapping_loss_counts'] = dict(sorted(mapping_losses.items()))
            units[file_id]['limitations'] = {'container_coverage': semantics.get(file_id, {}).get('container_coverage'), 'deferred_regions': sum(r['admission'] == 'DEFERRED' for r in regions_by_file[file_id]), 'context_union': True}
            if not file_units and not any(t.get('kind') == 'zero_program_container' for t in traces):
                traces.append({'kind': 'zero_program_container', 'unit_id': file_id, 'path': file['path'], 'regions': regions_by_file[file_id], 'lexical_state': units[file_id]['lexical']['state'], 'reason_codes': units[file_id]['lexical']['reason_codes']})
    finally:
        if helper:
            helper.close()
    channel = calls.finish()
    if not calls.failures:
        channel['edges'] = sorted(finished_edges, key=lambda e: (e['source_id'], e['target_id']))
        channel['counts']['accepted_directed_pairs'] = len(finished_edges)
        channel['counts']['accepted_distinct_pair_sites'] = sum(e['site_count'] for e in finished_edges)
    channel['context_union_different_target_sites'] = union_sites
    extra_scratch = site_store.bytes + sum(p.stat().st_size for p in map_text_root.iterdir())
    return list(units.values()), channel, traces, {'entity_unit': 'FILE', 'lexical_helper': helper.handshake if helper else {'error': helper_error}, 'frozen_required_files': len(required), 'extra_scratch_bytes': extra_scratch}
