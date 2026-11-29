"""Evidence-gated empty JSON/JSONC rows; identifier-occurrences-v1 is unchanged."""
import hashlib
from pathlib import PurePosixPath
from evaluation.final_evidence import json_data_only
from evaluation.readers.support import source_bytes


def observed_data_lexical(entity, native, closure, source_sha256):
    """Require an exact admitted physical source and authenticated F01 closure.

    A missing operation inventory is never used as lexical evidence. JSON grammar,
    complete captured bytes and an empty native region list establish that no
    executable identifiers await the ordinary lexical helper.
    """
    def check(ok, reason):
        if not ok:
            raise ValueError(reason)
    check(entity['id'] == entity['file_id'] == native['id'] == closure['entity_id'], 'DATA_ID_MISMATCH')
    check(entity['path'] == native['path'] == closure['path'], 'DATA_PATH_MISMATCH')
    check(PurePosixPath(native['path']).suffix.lower() in ('.json', '.jsonc'), 'NOT_ADMITTED_DATA_EXTENSION')
    check(native.get('inclusion_state') == 'INCLUDED' and native.get('ownership') == 'FIRST_PARTY', 'DATA_NOT_ADMITTED')
    check(native.get('acquisition_status') == 'ACQUIRED' and native.get('decode_status') == 'DECODED', 'DATA_NOT_OBSERVED')
    check(native.get('region_ids') == [], 'UNPROCESSED_NATIVE_REGIONS')
    check(closure.get('classification') == 'KNOWN_EMPTY_NAMED_OPERATION_INVENTORY', 'UNAUTHENTICATED_DATA_CLOSURE')
    raw = source_bytes(native, 'javascript')
    sha = hashlib.sha256(raw).hexdigest()
    check(sha == source_sha256 == closure['source_sha256'], 'DATA_SNAPSHOT_MISMATCH')
    check(len(raw) == native['original_byte_length'] == closure['byte_length'], 'DATA_LENGTH_MISMATCH')
    proof = json_data_only(raw)
    return dict(state='observed_empty', tokens={}, reason_codes=['OBSERVED_BOUND_JSON_DATA_NO_IDENTIFIER_OCCURRENCES'],
                units_total=1, units_usable=1,
                evidence=dict(source_sha256=sha, byte_length=len(raw), data_kind=proof['data_kind'],
                              comment_count=proof['comment_count'], native_region_ids=[],
                              policy='identifier-occurrences-v1', reader='bound-data-lexical-v1'))
