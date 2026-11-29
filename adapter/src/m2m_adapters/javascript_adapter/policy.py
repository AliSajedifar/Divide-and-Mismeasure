"""Adopted JavaScript study constants and neutral source operations."""
import hashlib
import json
import os
from pathlib import Path

METHODS = ('rldec', 'mo2om', 'msextractor', 'hierdec', 'magnet', 'data-centric', 'monoembed')
SUBJECTS = ('vue', 'mern', 'idurar', 'decent', 'obojobo')
PROFILE = 'JS_PHYSICAL_SOURCE_DECLARED_STATIC_V1'
TREATMENTS = {m: 'JS_' + m.upper().replace('-', '_') + '_ADAPTED_V1' for m in METHODS}
TOKENS = frozenset('break case catch class const continue debugger default delete do else export extends finally for function if import in instanceof let new return super switch this throw try typeof var void while with yield await async of true false null undefined'.split())
STOPWORD_SHA256 = '3aff0320ac7e3f29079f62a289e82948b843791ccec51471460909c61d8a299a'
from ..resources import DATA as REPO, PACKAGE

def check(condition, message):
    if not condition:
        raise ValueError(message)

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode() + b'\n'

def sha(value):
    return hashlib.sha256(value).hexdigest()

def identity(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        before=os.fstat(stream.fileno())
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
        after=os.fstat(stream.fileno())
    final=Path(path).stat()
    check((before.st_size,before.st_mtime_ns,before.st_ino)==(after.st_size,after.st_mtime_ns,after.st_ino)==(final.st_size,final.st_mtime_ns,final.st_ino),'dependency changed during byte authentication')
    return {'bytes': final.st_size, 'sha256': h.hexdigest()}

def read(path):
    return json.loads(Path(path).read_bytes())

def span_bytes(source, span):
    start, end = span['start_utf8_byte'], span['end_utf8_byte']
    check(0 <= start <= end <= len(source), 'source span bounds')
    source[:start].decode('utf-8'); source[:end].decode('utf-8')
    return source[start:end]

def document(source, record):
    segments = record.get('source_segments')
    if segments is None:
        return span_bytes(source, record['span']), []
    chunks = [span_bytes(source, s.get('source_span', s)) for s in segments if s.get('kind', 'SOURCE') == 'SOURCE']
    # A separator is explicit Adapter text, never assigned an original-source span.
    return b'\n'.join(chunks), [{'after_segment': i, 'utf8': '\n'} for i in range(max(0, len(chunks) - 1))]
