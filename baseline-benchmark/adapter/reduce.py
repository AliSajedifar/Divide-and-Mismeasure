from collections import Counter, defaultdict
from common.contracts import ContractError, logical_path
from adapter.lexical import aggregate


def entity(native, file, kind, lexical=None):
    return {'id': native['id'], 'native_id': native['id'], 'kind': kind, 'file_id': file['id'], 'path': logical_path(file['path']), 'name': native.get('name', file['path']), 'native_role': file.get('role', file.get('source_set_role')), 'native_origin': file.get('origin'), 'native_parse_status': file.get('parse_status'), 'lexical': lexical or aggregate([], Counter())}


def file_index(store, family='source_files'):
    files = {}
    for raw in store.rows(family):
        row = {'id': raw['id'], **raw['data']} if family == 'file' else raw
        thin = {k: v for k, v in row.items() if k not in ('bytes_base64', 'content_base64', 'original_content_base64', 'canonical_utf8_text')}
        if row['id'] in files:
            raise ContractError('Duplicate physical source ID')
        files[row['id']] = thin
    return files


def owner_unit(native_id, entities, units, file_id=None):
    seen = set()
    while native_id:
        if native_id in seen:
            raise ContractError('Cyclic native ownership')
        seen.add(native_id)
        row = entities[native_id]
        if file_id and row.get('file_id') not in (None, file_id):
            raise ContractError('Conflicting physical source ownership')
        if native_id in units:
            return native_id
        native_id = row.get('owner_id')
    return None


class InvalidCallMapping(ContractError):
    """Claimed-local call evidence contradicts its target/owner registry."""


class Calls:
    def __init__(self, traces):
        self.sites = defaultdict(dict)
        self.exclusions = Counter()
        self.failures = []
        self.traces = traces
        self.accepted_carriers = 0
        self.carriers = 0
        self.diagnostics = Counter()
        self.native_categories = Counter()

    def observe_native(self, status, scope, completeness=None):
        """Raw carrier buckets; independent of admission and physical-site union."""
        self.native_categories[(str(status), str(scope), str(completeness))] += 1

    def unqualified(self, status, scope, completeness=None, candidates=0):
        values = ' '.join(str(v).upper() for v in (status, scope, completeness))
        if 'BUILTIN' in values or 'PREDECLARED' in values:
            category = 'builtin_predeclared'
        elif 'OUT_OF_SCOPE' in values or 'EXCLUDED' in values:
            category = 'known_out_of_scope'
        elif 'EXTERNAL' in values:
            category = 'external'
        elif candidates or any(x in values for x in ('AMBIGUOUS', 'PARTIAL', 'INCOMPLETE')):
            category = 'ambiguous_partial'
        elif 'NOT_ATTEMPTED' in values:
            category = 'not_attempted'
        elif 'FAIL' in values or 'ERROR' in values:
            category = 'failed'
        elif 'DYNAMIC' in values:
            category = 'dynamic_unknown'
        elif 'UNRESOLVED' in values or 'UNKNOWN' in values:
            category = 'unresolved'
        else:
            category = 'other_unqualified'
        self.exclude('unqualified_declared_target', category)

    def exclude(self, reason, category='excluded'):
        self.exclusions[reason] += 1
        self.diagnostics[category] += 1

    def error(self, exc):
        if not isinstance(exc,InvalidCallMapping):
            exc=InvalidCallMapping(type(exc).__name__+': '+str(exc))
        if len(self.failures) < 10:
            self.failures.append(type(exc).__name__ + ': ' + str(exc))
        self.exclusions['malformed_call_join'] += 1
        self.diagnostics['invalid'] += 1

    def add(self, source, target, key, trace, context=None):
        if source is None or target is None:
            self.exclude('outside_population')
            return
        self.accepted_carriers += 1
        self.diagnostics['qualified_projection_observations'] += 1
        contexts = self.sites[source, target].setdefault(key, set())
        if context:
            contexts.add(context)
        if not any(t.get('kind') == 'qualified_call' for t in self.traces):
            self.traces.append(dict(kind='qualified_call', source_id=source, target_id=target, **trace))

    def finish(self):
        result = {'state': 'invalid' if self.failures else 'available', 'state_contract': 'call-channel-state-v1.1', 'scan_complete': True, 'policy': 'local-declared-call-physical-site-union-v1', 'edges': [], 'reason_codes': self.failures, 'counts': {'carrier_rows_considered': self.carriers, 'qualified_carrier_rows_in_population': self.accepted_carriers, 'accepted_directed_pairs': 0, 'accepted_distinct_pair_sites': 0}, 'exclusions': dict(sorted(self.exclusions.items())),
                  'mapping_diagnostics':dict(counted_objects='Native buckets count reader-specific call carriers before admission. Dispositions count exclusion events; qualified counts projection observations before physical-site union. No recall/precision or cross-language denominator.', counts=dict(sorted(self.diagnostics.items())), native_status_scope_counts=[dict(status=s,scope=t,completeness=c,count=n) for (s,t,c),n in sorted(self.native_categories.items())])}
        if not self.failures:
            for (source, target), sites in sorted(self.sites.items()):
                result['edges'].append({'source_id': source, 'target_id': target, 'site_count': len(sites), 'context_ids': sorted({c for cs in sites.values() for c in cs})})
            result['counts']['accepted_directed_pairs'] = len(result['edges'])
            result['counts']['accepted_distinct_pair_sites'] = sum(e['site_count'] for e in result['edges'])
        return result
