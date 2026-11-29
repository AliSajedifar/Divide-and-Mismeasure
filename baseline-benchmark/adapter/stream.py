"""One hashed canonical event pass; only selected leaf records reach scratch.

No native array/extension is materialized. Extension and source-map ordinals
make child-before-header order safe. Scratch is replayed, never the native file.
"""
import hashlib
import json
from collections import Counter
from pathlib import Path


class HashReader:
    def __init__(self, file):
        self.file, self.sha, self.bytes = file, hashlib.sha256(), 0

    def read(self, size=-1):
        value = self.file.read(size)
        self.sha.update(value)
        self.bytes += len(value)
        return value


def skip_value(events, event):
    if event not in ('start_map', 'start_array'):
        return
    depth = 1
    while depth:
        _, ev, _ = next(events)
        depth += (ev in ('start_map', 'start_array')) - (ev in ('end_map', 'end_array'))


DROP = {'candidates', 'diagnostic_ids', 'evidence_refs', 'native_evidence_reference', 'semantic_key', 'key', 'extension_refs'}


def value(events, event, scalar):
    if event == 'start_map':
        result = {}
        while True:
            _, ev, key = next(events)
            if ev == 'end_map':
                return result
            if ev != 'map_key':
                raise ValueError('Malformed map event')
            _, ev, item = next(events)
            if key == 'candidates' and ev == 'start_array':
                count = 0
                while True:
                    _, candidate_event, _ = next(events)
                    if candidate_event == 'end_array':
                        break
                    count += 1
                    skip_value(events, candidate_event)
                result['_candidate_count'] = count
            elif key in DROP:
                skip_value(events, ev)
            else:
                result[key] = value(events, ev, item)
    if event == 'start_array':
        result = []
        while True:
            _, ev, item = next(events)
            if ev == 'end_array':
                return result
            result.append(value(events, ev, item))
    return scalar


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.counts = Counter()
        self.bytes = 0

    def add(self, family, data):
        encoded = json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n'
        # Opening a single append handle per record deliberately bounds handles.
        with open(self.root / (family + '.jsonl'), 'a', encoding='utf-8', newline='\n') as f:
            f.write(encoded)
        self.bytes += len(encoded.encode('utf-8'))
        self.counts[family] += 1

    def rows(self, family):
        path = self.root / (family + '.jsonl')
        if path.exists():
            with open(path, encoding='utf-8') as f:
                for line in f:
                    yield json.loads(line)

    def index(self, family):
        result = {}
        for row in self.rows(family):
            if row['id'] in result:
                raise ValueError(f'Duplicate native identity in {family}: {row["id"]}')
            result[row['id']] = row
        return result


def ingest(path, store, language):
    import ijson
    root_items = {'entities', 'source_files', 'relations', 'repository_snapshots', 'source_roots', 'build_units', 'executables', 'java_types', 'invocation_sites'}
    if language == 'javascript':
        root_items = {'entities', 'source_files', 'invocation_sites', 'repository_snapshots'}
    ext_leaves = {'contexts', 'syntax_profiles', 'memberships', 'regions', 'parse_units'}
    extension, mapping = -1, -1
    with open(path, 'rb') as native:
        reader = HashReader(native)
        events = iter(ijson.parse(reader, use_float=True))
        for prefix, event, item in events:
            if prefix == 'extensions.item' and event == 'start_map':
                extension += 1
            if prefix == 'extensions.item.payload.source_maps.item' and event == 'start_map':
                mapping += 1
            if prefix in ('analysis',) and event == 'start_map':
                store.add(prefix, value(events, event, item))
            elif prefix in ('contract_version', 'identity_version') and event == 'string':
                store.add('header', {prefix: item})
            elif prefix.count('.') == 1 and prefix.endswith('.item') and prefix.split('.')[0] in root_items and event == 'start_map':
                store.add(prefix.split('.')[0], value(events, event, item))
            elif prefix == 'records.item' and event == 'start_map' and language == 'go':
                row = value(events, event, item)
                if row['family'] in ('file', 'declaration', 'occurrence'):
                    store.add(row['family'], row)
            elif language == 'javascript' and prefix.startswith('extensions.item.payload.'):
                tail = prefix[len('extensions.item.payload.'):]
                if tail in {x + '.item' for x in ext_leaves} and event == 'start_map':
                    store.add(tail.split('.')[0], {'extension': extension, 'data': value(events, event, item)})
                elif tail == 'source_maps.item.segments.item' and event == 'start_map':
                    store.add('map_segments', {'extension': extension, 'mapping': mapping, 'data': value(events, event, item)})
                elif tail.startswith('source_maps.item.') and tail.count('.') == 2 and event not in ('map_key', 'end_map', 'end_array'):
                    key = tail.split('.')[-1]
                    if key != 'segments':
                        store.add('map_headers', {'extension': extension, 'mapping': mapping, 'key': key, 'value': value(events, event, item)})
                elif '.' not in tail and event in ('string', 'number', 'boolean', 'null'):
                    store.add('extension_headers', {'extension': extension, 'key': tail, 'value': item})
        # ijson must consume through EOF, including trailing invalid data checks.
    return {'canonical_pass_count': 1, 'read_bytes': reader.bytes, 'sha256': reader.sha.hexdigest(), 'scratch_bytes': store.bytes, 'selected_record_counts': dict(store.counts), 'ijson_backend': ijson.backend}
