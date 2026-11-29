"""Authenticated read-only selected-field cache and consumed native invariants.

No canonical reread and no generic all-link closure. Windows read handles deny
write/delete sharing for the subject session, including publication.
"""
import collections
import ctypes
import json
import os
import sqlite3
import time
from pathlib import Path

from .policy import canonical, check, identity, read, sha, span_bytes

def hold_readonly(path):
    if os.name != 'nt':
        f = Path(path).open('rb')
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_SH)
        return f
    import msvcrt
    api = ctypes.WinDLL('kernel32', use_last_error=True).CreateFileW
    api.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    api.restype = ctypes.c_void_p
    handle = api(str(Path(path).resolve()), 0x80000000, 1, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), 'Cannot establish immutable read session', str(path))
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), 'rb')

def unique(rows, key='id'):
    result = {}
    for r in rows:
        value = r[key]
        check(value not in result, 'duplicate consumed definition before dictionary: ' + value)
        result[value] = r
    return result

class Native:
    def __init__(self, intake, subject, evidence_out):
        self.intake = Path(intake).resolve(); self.short = subject; self.handles = []; self.started = time.monotonic()
        self.readset = read(self.intake / 'INPUT_AND_READSET.json')
        self.hold(self.intake / 'INPUT_AND_READSET.json'); self.hold(self.intake / 'LOCAL_INDEX_RESTART_BINDINGS.json')
        self.input = next(s for s in self.readset['subjects'] if s['short_name'] == subject)
        self.subject = self.input['subject_id']; self.seal = next(s for s in read(self.intake / 'LOCAL_INDEX_RESTART_BINDINGS.json')['subjects'] if s['subject'] == subject)
        self.out = Path(evidence_out); self.out.mkdir(parents=True, exist_ok=True)
        for item in self.input['small_metadata'].values():
            self.hold(item['path']); check(identity(item['path']) == {k: item[k] for k in ('bytes', 'sha256')}, 'native index/receipt changed')
        index = Path(self.seal['index_path']); self.hold(index)
        for suffix in ('-wal', '-journal'):
            p = Path(str(index) + suffix)
            check(not p.exists() or p.stat().st_size == 0, 'uncheckpointed cache dependency')
        check(identity(index) == {'bytes': self.seal['index_bytes'], 'sha256': self.seal['index_sha256']}, 'raw cache seal mismatch')
        self.source_meta = unique(self.seal['source_files'])
        for s in self.seal['source_files']:
            for f in s['files']:
                self.hold(f['path']); check(identity(f['path']) == {k: f[k] for k in ('bytes', 'sha256')}, 'source cache seal mismatch')
        canonical_input = Path(self.seal['canonical_path']); self.hold(canonical_input)
        check(canonical_input.stat().st_size == self.seal['canonical_bytes'], 'canonical recorded length changed')
        self.db = sqlite3.connect(index.as_uri() + '?mode=ro&immutable=1', uri=True)
        self.db.execute('PRAGMA temp_store=FILE')
        self.db.execute('PRAGMA cache_size=-32768')
        self.binding = {'subject': self.subject, 'producer': self.input['recorded'], 'canonical': {'path': str(canonical_input), 'bytes': self.seal['canonical_bytes'], 'sha256': self.seal['canonical_eof_sha256'], 'check': 'REUSED_ORIGINAL_EOF_AUTHENTICATION; no canonical body reread'}, 'cache': {k: self.seal[k] for k in ('index_path', 'index_bytes', 'index_sha256')}, 'restart_seal': identity(self.intake / 'LOCAL_INDEX_RESTART_BINDINGS.json'), 'index_receipt': self.input['small_metadata'], 'unused_sidecars': 'Thirty metadata-only bodies remain unread', 'session': 'Fresh cache/source hash authentication plus immutable read handles; no saved PASS reused across sessions'}
        self.validation = self.validate()
        self.validation['authentication_and_checks_seconds'] = time.monotonic() - self.started
        (self.out / 'consumed-native-checks.json').write_bytes(canonical(self.validation))
        (self.out / 'native-input-binding.json').write_bytes(canonical(self.binding))

    def hold(self, path):
        self.handles.append(hold_readonly(path))

    def rows(self, family):
        for p, d in self.db.execute('SELECT pointer,data FROM records WHERE family=? ORDER BY rowid', (family,)):
            yield {'_pointer': p, **json.loads(d)}

    def table(self, family, key='id'):
        return unique(self.rows(family), key)

    def source(self, fid, role='canonical_utf8'):
        record = next(f for f in self.source_meta[fid]['files'] if f['role'] == role)
        return Path(record['path']).read_bytes()

    def by_path(self, path):
        ids = [k for k, v in self.source_meta.items() if v['path'] == path]
        check(len(ids) == 1, 'nonunique source path: ' + path)
        return ids[0], self.source(ids[0])

    def validate(self):
        # Indexed global definition census is one grouped pass, not a link scan.
        duplicate = self.db.execute('SELECT id,count(*) FROM records WHERE id IS NOT NULL GROUP BY id HAVING count(*)>1 LIMIT 1').fetchone()
        check(duplicate is None, 'duplicate native definition: ' + str(duplicate))
        for family in ('executables', 'types', 'fields', 'bindings'):
            duplicate = self.db.execute("SELECT json_extract(data,'$.entity_id'),count(*) FROM records WHERE family=? GROUP BY 1 HAVING count(*)>1 LIMIT 1", (family,)).fetchone()
            check(duplicate is None, 'duplicate native detail row: ' + str(duplicate))
        files = self.table('source_files'); entities = self.table('entities'); contexts = self.table('contexts'); regions = self.table('regions')
        memberships = list(self.rows('memberships')); member = collections.defaultdict(set)
        for m in memberships:
            check(m['file_id'] in files and m['context_id'] in contexts, 'membership file/context')
            for rid in m['region_ids']:
                check(rid in regions and regions[rid]['file_id'] == m['file_id'] and m['context_id'] in regions[rid]['context_ids'], 'membership region target')
            member[m['file_id'], m['context_id']].update(m['region_ids'])
        texts = {f: self.source(f) for f in files}; original = {f: self.source(f, 'original') for f in files}
        for fid, f in files.items():
            a, b = original[fid], texts[fid]
            check(a == b or (a.startswith(b'\xef\xbb\xbf') and a[3:] == b), 'STRICT_UTF8_BOM_AWARE source decode relation')
            b.decode('utf-8'); check(sha(a) == f['original_hash'] and len(a) == f['original_byte_length'] and len(b) == f['canonical_utf8_length'], 'source length/hash')
        def anchor(span, fid):
            check(span['file_id'] == fid, 'anchor file')
            block = span_bytes(texts[fid], span)
            check(original[fid][span['start_original_byte']:span['end_original_byte']] == block, 'original/canonical span equality')
        counters = collections.Counter(); ids = {i: (e['kind'], e['file_id'], e['context_id']) for i, e in entities.items()}
        for e in entities.values():
            check(e['context_id'] in contexts and e['region_id'] in member[e['file_id'], e['context_id']], 'entity context/region membership')
            if 'span' in e:
                anchor(e['span'], e['file_id'])
            elif e.get('origin') == 'LANGUAGE_IMPLICIT':
                check(e.get('implicit_anchor_id') in ids and ids[e['implicit_anchor_id']][1:] == (e['file_id'], e['context_id']), 'implicit entity anchor')
                counters['implicit_entities_without_authored_span'] += 1
            else:
                check(bool(e.get('source_segments')), 'authored entity lacks source anchor')
                for segment in e['source_segments']:
                    if segment.get('kind', 'SOURCE') == 'SOURCE': anchor(segment.get('source_span', segment), e['file_id'])
            owner = e.get('owner_id')
            if owner:
                check(owner in ids and ids[owner][1:] == (e['file_id'], e['context_id']), 'owner file/context')
            seen = set(); at = e
            while at.get('owner_id'):
                check(at['id'] not in seen, 'owner cycle'); seen.add(at['id']); at = entities[at['owner_id']]
        for family, kind in [('executables', 'EXECUTABLE'), ('types', 'CLASS'), ('fields', 'FIELD'), ('bindings', 'BINDING')]:
            for r in self.rows(family):
                check(r['entity_id'] in ids and ids[r['entity_id']][0] == kind, 'typed detail target')
                counters[family] += 1
                for key in ('declaration_span', 'body_span', 'signature_span'):
                    if key in r: anchor(r[key], ids[r['entity_id']][1])
        refs = self.table('references'); excluded = self.table('excluded_symbols'); external = self.table('external_symbols')
        literal_targets = self.table('literals')
        for literal in literal_targets.values():
            check(literal['context_id'] in contexts and literal['region_id'] in member[literal['file_id'], literal['context_id']], 'literal target context/region')
            anchor(literal['span'], literal['file_id'])
        def resolution(r, invocation=False):
            targets = ([r['target']] if 'target' in r else []) + r.get('candidates', [])
            for t in targets:
                kind = t.get('reference_kind')
                if kind == 'LOCAL':
                    if t['stable_id'] in literal_targets:
                        check(not invocation, 'literal cannot be callable target'); counters['literal_reference_descriptors'] += 1
                    else:
                        check(t['stable_id'] in ids, 'promised local target missing: ' + t['stable_id'])
                        check(t.get('entity_kind', t.get('kind', ids[t['stable_id']][0])) == ids[t['stable_id']][0], 'typed local descriptor kind')
                elif kind == 'PROJECT_EXCLUDED': check(t['stable_id'] in excluded, 'excluded descriptor missing')
                elif kind == 'EXTERNAL': check(t['external_id'] in external, 'external descriptor missing')
                else: check(False, 'unknown typed target descriptor')
        for r in refs.values():
            check(r['owner_id'] in ids and ids[r['owner_id']][1:] == (r['file_id'], r['context_id']), 'reference owner')
            check(r['region_id'] in member[r['file_id'], r['context_id']], 'reference membership'); anchor(r['span'], r['file_id']); resolution(r['resolution'])
        for r in self.rows('declarations'):
            if 'owner_id' in r:
                check(r['owner_id'] in ids and ids[r['owner_id']][1:] == (r['file_id'], r['context_id']), 'declaration owner')
            else:
                check(r['kind'] == 'PROGRAM_DETAIL' and ids.get(r.get('base_entity_id')) == ('PROGRAM', r['file_id'], r['context_id']), 'ownerless non-program declaration')
            if 'span' in r: anchor(r['span'], r['file_id'])
            else: check(r.get('implicit') is True, 'unanchored authored declaration')
            if 'base_entity_id' in r:
                row = self.db.execute('SELECT data FROM records WHERE id=?', (r['base_entity_id'],)).fetchone()
                check(row is not None, 'declaration base definition'); base = json.loads(row[0])
                check(base.get('file_id', r['file_id']) == r['file_id'] and base.get('context_id', r['context_id']) == r['context_id'], 'declaration base context')
        for r in self.rows('invocation_sites'):
            check(r['caller_id'] in ids and ids[r['caller_id']][1:] == (r['file_id'], r['context_id']), 'invocation caller')
            check(r['region_id'] in member[r['file_id'], r['context_id']], 'invocation membership'); anchor(r['span'], r['file_id'])
            if 'callee_binding_reference_id' in r: check(r['callee_binding_reference_id'] in refs and refs[r['callee_binding_reference_id']]['context_id'] == r['context_id'], 'callee reference')
            resolution(r['declared_target'], True); resolution(r['runtime_dispatch'], True)
            if r['declared_target']['status'] == 'RESOLVED_LOCAL':
                target = r['declared_target']['target']['stable_id']; allowed = ('CLASS', 'EXECUTABLE') if r['kind'] == 'NEW' else ('EXECUTABLE',)
                check(ids[target][0] in allowed, 'declared callable target kind')
            counters['invocations'] += 1
        for r in self.rows('parse_units'):
            if 'program_entity_id' in r: check(ids.get(r['program_entity_id']) == ('PROGRAM', r['file_id'], r['context_id']), 'parse unit PROGRAM')
            counters['parse_units'] += 1
        for r in self.rows('source_maps'):
            text = r['virtual_text']; encoded = text.encode('utf-16-le'); check(len(encoded) // 2 == r['virtual_utf16_length'] and sha(text.encode()) == r['virtual_text_sha256'], 'virtual source identity')
            last = 0
            for seg in r['segments']:
                a, b = seg['virtual_start_utf16'], seg['virtual_end_utf16']; check(last <= a <= b <= len(encoded) // 2, 'virtual segment bounds/order'); encoded[:2*a].decode('utf-16-le'); encoded[:2*b].decode('utf-16-le'); last = b
                if seg['kind'] == 'SOURCE':
                    s = seg['source_span']; anchor(s, s['file_id']); check(encoded[2*a:2*b].decode('utf-16-le').encode() == span_bytes(texts[s['file_id']], s), 'virtual/authored segment bytes')
                else: check(seg['kind'] == 'SYNTHETIC' and 'source_span' not in seg, 'synthetic authored source')
                counters['segments.' + seg['kind']] += 1
        self.db.execute("CREATE TEMP TABLE cids AS SELECT id FROM records WHERE family IN ('native_candidate_universe','inventory_candidates')")
        self.db.execute('CREATE INDEX temp.cid_lookup ON cids(id)')
        self.db.execute("CREATE TEMP TABLE eids AS SELECT json_extract(data,'$.candidate_id') id,count(*) n FROM records WHERE family='coverage.events' GROUP BY 1")
        self.db.execute('CREATE INDEX temp.eid_lookup ON eids(id)')
        for sql in ['SELECT count(*) FROM eids WHERE n<>1','SELECT count(*) FROM eids e WHERE NOT EXISTS(SELECT 1 FROM cids c WHERE c.id=e.id)','SELECT count(*) FROM cids c WHERE NOT EXISTS(SELECT 1 FROM eids e WHERE e.id=c.id)']:
            check(self.db.execute(sql).fetchone()[0] == 0, 'candidate/terminal conservation')
        counters['candidate_terminal_pairs'] = self.db.execute('SELECT count(*) FROM cids').fetchone()[0]
        analysis = next(self.rows('analysis')); check(analysis['analysis_id'] == self.input['index']['analysis_id'], 'analysis binding')
        return {'status': 'PASS_CONSUMED_BOUNDARY', 'definition_id_uniqueness': 'PASS_BEFORE_DICTIONARIES', 'counts': dict(counters), 'source_files': len(files), 'entities': len(entities), 'references': len(refs), 'general_link_closure': 'NOT_REMEASURED; retained Vue result only', 'field_sufficiency': 'Full physical bytes, IDs, contexts, source spans/segments and selected typed records suffice. Identity recipe strings are not reconstructed; same-context collisions suppressed. DCP uses exact source declarations and hash-bound default evidence. No discarded field inferred from a display name.'}

    def close(self):
        self.db.close()
        for f in self.handles: f.close()
