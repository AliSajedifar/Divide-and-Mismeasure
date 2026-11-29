"""Explicit complete-TYPE document successor for preserved MonoEmbed packages.

Existing document bytes and order are retained. Unnamed declarations use their
canonical ID only as opaque row metadata; encoder content is the source slice.
This is a named input condition, not a retrofit of historical embeddings.
"""
from __future__ import annotations

import hashlib
from typing import Any


def complete_type_documents(
    previous: list[dict[str, str]],
    previous_axis: list[dict[str, Any]],
    entities: list[dict[str, Any]],
    source_files: list[dict[str, Any]],
    expected_added_ids: set[str],
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Verify against captured source bytes, then append only exact missing IDs."""
    selected = [e for e in entities if e['kind'] == 'TYPE' and e['inclusion_state'] == 'INCLUDED']
    types = {e['id']: e for e in selected}
    if len(types) != len(selected):
        raise ValueError('Duplicate canonical TYPE identity in source evidence')
    sources = {s['id']: s for s in source_files}
    old_ids = [row['canonical_id'] for row in previous_axis]
    if len(old_ids) != len(set(old_ids)) or len(old_ids) != len(previous):
        raise ValueError('Predecessor document axis is not bijective')
    if set(types) - set(old_ids) != expected_added_ids or set(old_ids) - set(types):
        raise ValueError('Unexpected changed source population')
    documents = [dict(row) for row in previous]
    axis = [dict(row) for row in previous_axis]
    proof = []
    for identity in old_ids + sorted(expected_added_ids):
        entity = types[identity]
        source = sources[entity['file_id']]
        span = entity['span']
        payload = source['canonical_utf8_text'].encode('utf-8')
        content = payload[span['start_utf8_byte']:span['end_utf8_byte']].decode('utf-8')
        if content != entity['exact_source_slice'] or not content.strip():
            raise ValueError('Declaration slice does not match independent source bytes')
        if identity in expected_added_ids:
            if entity.get('qualified_name'):
                raise ValueError('Recovery target unexpectedly has a qualified name')
            ordinal = len(documents)
            documents.append(dict(serviceName='NO_NAME_FOUND_0', fullName=identity, content=content))
            axis.append(dict(ordinal=ordinal, canonical_id=identity, native_alias=identity,
                             path=source['path'], start_utf8_byte=span['start_utf8_byte'],
                             semantic_key=entity['semantic_key'], collision_affected=False, isolated=False))
        else:
            ordinal = old_ids.index(identity)
            if previous[ordinal] != dict(serviceName='NO_NAME_FOUND_0', fullName=entity['qualified_name'], content=content):
                raise ValueError('Predecessor document differs from canonical source')
        containing = [other for other in old_ids if types[other]['file_id'] == entity['file_id']
                      and types[other]['span']['start_utf8_byte'] <= span['start_utf8_byte']
                      and types[other]['span']['end_utf8_byte'] >= span['end_utf8_byte']
                      and other != identity]
        proof.append(dict(canonical_id=identity, ordinal=ordinal, source_file_id=entity['file_id'],
                          source_path=source['path'], source_span=span, source_owner_id=entity.get('owner_id'),
                          qualified_source_name=entity.get('qualified_name'),
                          content_sha256=hashlib.sha256(content.encode('utf-8')).hexdigest(),
                          content_utf8_bytes=len(content.encode('utf-8')),
                          status='ADDED' if identity in expected_added_ids else 'UNCHANGED',
                          containing_predecessor_document_ids=containing))
    keys = [(r['serviceName'], r['fullName']) for r in documents]
    if len(keys) != len(set(keys)):
        raise ValueError('Opaque row key collides with predecessor identity')
    return documents, axis, proof
