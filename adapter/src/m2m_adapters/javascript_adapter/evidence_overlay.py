"""Guarded supplemental target questions; immutable native records stay historical.

The caller authenticates the manifest, selected stream and exact original raw JSON.
This module never resolves a target or trusts an extension mirror as a second site.
"""
from copy import deepcopy
import hashlib
import json


def require(ok, message):
    if not ok:
        raise ValueError(message)


def index_changes(changes):
    result = {}
    for change in changes:
        key = change['site_id']
        require(key not in result, 'duplicate supplemental site')
        require(change['rule_id'] == 'DIRECT_FUNCTION_EXPRESSION_CALLEE_V1', 'unsupported supplemental rule')
        require(change['support'] == 'PROVEN' and not change['missing_preconditions'], 'unproved supplemental target')
        result[key] = change
    return result


def apply_change(record, raw_json, pointer, change, *, base_sha256, manifest):
    require(base_sha256 == manifest['base_artifact']['sha256'], 'detached supplemental base')
    require(manifest['schema'] == 'js-native-call-evidence-repair-v1', 'unsupported supplemental schema')
    require(json.loads(raw_json) == record, 'raw JSON and native record differ')
    require(hashlib.sha256(raw_json.encode('utf-8')).hexdigest() == change['raw_row_sha256'], 'stale raw row hash')
    require(record['id'] == change['site_id'] and pointer == change['pointer'], 'wrong native site or pointer')
    require(record['declared_target'] == change['before'], 'wrong complete before question')
    require(record['runtime_dispatch'] == change['runtime_dispatch'], 'changed runtime question')
    after = change['after']
    require(after['status'] == 'RESOLVED_LOCAL' and after['candidate_completeness'] == 'COMPLETE', 'incomplete supplied declaration')
    require(after['target']['reference_kind'] == 'LOCAL' and not after['candidates'], 'ambiguous supplied declaration')
    target_id = after['target']['stable_id']
    require(change['candidate_ids'] == [target_id], 'target/candidate mismatch')
    proof = [p['record'] for p in change['proof'] if p['record'].get('id') == target_id]
    require(len(proof) == 1, 'missing or duplicated exact target proof')
    target = proof[0]
    require(target['kind'] == 'EXECUTABLE', 'nonexecutable direct callee')
    for key in ('file_id', 'context_id', 'region_id'):
        require(target[key] == record[key], 'wrong target ' + key)
    require(target['enclosing_scope_id'] == record['enclosing_scope_id'], 'wrong lexical scope')
    proof_entities = {p['record']['id']: p['record'] for p in change['proof'] if 'id' in p['record']}
    for identity in (target['owner_id'], record['caller_id'], record['enclosing_scope_id']):
        require(identity in proof_entities, 'missing owner/caller/scope proof')
        require(all(proof_entities[identity].get(k) == record[k] for k in ('file_id', 'context_id', 'region_id')), 'wrong owner/caller/scope environment')
    details = [p['record'] for p in change['proof'] if p['family'] == 'executables' and p['record'].get('entity_id') == target_id]
    require(len(details) == 1 and details[0]['owner_id'] == target['owner_id'], 'wrong lexical owner')
    require(change['evidence']['id'] in after['evidence_refs'], 'detached revised evidence')
    revised = deepcopy(record)
    revised['declared_target'] = deepcopy(after)
    return revised


class OverlayNative:
    """Use existing independent projections over a checked derivative of native rows."""
    def __init__(self, native, changes, manifest):
        self.native = native
        self.changes = index_changes(changes)
        self.manifest = manifest
        require(native.binding['canonical']['sha256'] == manifest['base_artifact']['sha256'], 'wrong projection base')
        self.binding = {**native.binding, 'supplemental_evidence': {
            'artifact_id': manifest['artifact_id'], 'base_artifact': manifest['base_artifact'],
            'selected_stream': manifest['selected_stream'], 'native_ids_preserved': True,
            'historical_mirrors': 'UNCHANGED_NOT_REINTERPRETED',
        }}
        seen=set()
        self.revised={}
        for key, change in self.changes.items():
            rows = native.db.execute('SELECT pointer,data FROM records WHERE family=? AND id=?', ('invocation_sites',key)).fetchall()
            require(len(rows)==1, 'missing or duplicate original native site')
            pointer,raw=rows[0]
            revised=apply_change(json.loads(raw),raw,pointer,change,base_sha256=native.binding['canonical']['sha256'],manifest=manifest)
            for proof in change['proof']:
                matches=native.db.execute('SELECT data FROM records WHERE pointer=?',(proof['pointer'],)).fetchall()
                require(len(matches)==1, 'detached proof pointer')
                original=matches[0][0]
                require(hashlib.sha256(original.encode()).hexdigest()==proof['row_sha256'] and json.loads(original)==proof['record'], 'stale native proof')
            self.revised[key]={'_pointer':pointer,**revised}
            seen.add(key)
        require(seen==set(self.changes), 'unconsumed supplemental change')

    def __getattr__(self,key):
        return getattr(self.native,key)

    def rows(self,family):
        for row in self.native.rows(family):
            yield self.revised.get(row.get('id'),row) if family=='invocation_sites' else row

    def table(self,family,key='id'):
        return {r[key]:r for r in self.rows(family)}
