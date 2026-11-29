"""Read-only native record reuse. No parser or baseline execution imports."""
import base64
import hashlib
import json
from pathlib import Path
from common.io import read_json
from evaluation.contracts import require, MissingEvidence


def sha256(path):
    with open(path,'rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


class Cache:
    def __init__(self, subject):
        self.subject=subject; self.root=Path(subject['scratch_path']); self.consumed={}
        path=self.root/'intake_receipt.json'
        receipt=read_json(path)
        require(receipt['sha256']==subject['manifest_record']['native_sha256'], 'CACHE_NATIVE_BINDING')
        require(receipt['read_bytes']==subject['manifest_record']['native_bytes'], 'CACHE_NATIVE_SIZE')
        self.receipt=receipt
        self.consumed[str(path)]=sha256(path)

    def rows(self, family):
        path=self.root/(family+'.jsonl')
        expected=self.receipt['selected_record_counts'].get(family)
        if expected is None or not path.exists():
            raise MissingEvidence('MISSING_CACHED_FAMILY:'+family)
        h=hashlib.sha256(); count=0
        with path.open('rb') as f:
            for line in f:
                h.update(line); count+=1; yield json.loads(line)
        require(count==expected, 'CACHE_FAMILY_COUNT:'+family)
        self.consumed[str(path)]=h.hexdigest()

    def index(self, family, key='id', unwrap=False):
        out={}
        for row in self.rows(family):
            require(row[key] not in out, 'DUPLICATE_NATIVE_ID:'+family)
            out[row[key]]=row['data'] if unwrap else row
        return out


def source_bytes(file, language):
    field={'java':'original_content_base64','javascript':'original_content_base64',
           'python':'bytes_base64','go':'content_base64'}[language]
    if field not in file:
        raise MissingEvidence('CAPTURED_SOURCE_ABSENT')
    raw=base64.b64decode(file[field],validate=True)
    expected=file.get('original_hash',file.get('sha256'))
    require(hashlib.sha256(raw).hexdigest()==expected, 'CAPTURED_SOURCE_HASH')
    return raw


def slice_name(file, span, language):
    if span is None:
        return None
    raw=source_bytes(file,language)
    if isinstance(span,list): a,b=span
    elif language=='go':
        require(span['file']['id']==file['id'], 'NAME_SPAN_FILE')
        a,b=span['start'],span['end']
    else:
        require(span['file_id']==file['id'], 'NAME_SPAN_FILE')
        a,b=span['start_original_byte'],span['end_original_byte']
    require(type(a) is int and type(b) is int and 0<=a<b<=len(raw), 'NAME_SPAN_BOUNDS')
    return raw[a:b].decode(file.get('encoding','utf-8'))


def owner_in_population(row, native, universe):
    current=row; seen=set()
    while current['id'] not in universe:
        require(current['id'] not in seen, 'CYCLIC_OWNER')
        seen.add(current['id']); parent=current.get('owner_id')
        if parent is None: return None
        require(parent in native, 'MISSING_NATIVE_OWNER')
        current=native[parent]
        require(current.get('file_id') in (None,row['file_id']), 'OWNER_FILE_DISAGREEMENT')
    return current['id']


def operation(row, owner, name, kind, signature, basis, **extra):
    return dict(operation_id=row['id'], native_operation_ids=[row['id']],
                owner_entity_id=owner, file_id=row['file_id'], simple_name=name,
                name_state='known' if name else 'missing', native_kind=kind,
                origin=row.get('origin','SOURCE_AST'), scope_basis=basis,
                source_anchor=row.get('name_span',row.get('span')),
                signature=signature, native_context_ids=[row['context_id']] if row.get('context_id') else [],
                **extra)


def inventory(universe, files, predicate, basis):
    return {u:dict(state='complete' if predicate(files[e['file_id']]) else 'unknown',
                   basis=basis, eligible_operation_count=0) for u,e in universe.items()}
