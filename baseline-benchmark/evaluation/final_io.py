"""Invocation-local hash binding and additive output helpers."""
import hashlib
import json
from pathlib import Path
from .final_vendor.contracts import require, stable

ROOT = Path(__file__).resolve().parent.parent
def reject_constant(token):
    raise ValueError("NONSTANDARD_JSON_CONSTANT: " + token)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'), parse_constant=reject_constant)

def lines(path):
    with Path(path).open(encoding='utf-8-sig') as f:
        return [json.loads(s, parse_constant=reject_constant) for s in f if s.strip()]

def save(path, data):
    path=Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=True, indent=2, allow_nan=False)+'\n', encoding='utf-8')

def jsonlines(path, data):
    path=Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w',encoding='utf-8',newline='\n') as f:
        for r in data: f.write(json.dumps(r,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n')

class Bindings:
    def __init__(self, relocations=()):
        self.files = {}
        self.relocations = []
        for old, new in relocations:
            old = Path(old)
            require(old.is_absolute() and '..' not in old.parts, 'EXPECTED_ABSOLUTE_PRODUCER_ROOT')
            self.relocations.append((old, Path(new).resolve()))
        require(len({old for old, _ in self.relocations}) == len(self.relocations), 'DUPLICATE_RELOCATION_ROOT')
        self.relocations.sort(key=lambda pair: len(pair[0].parts), reverse=True)

    def local_path(self, recorded):
        path = Path(recorded)
        for old, new in self.relocations:
            if path.is_relative_to(old):
                local = (new / path.relative_to(old)).resolve()
                require(local.is_relative_to(new), 'BOUND_PATH_OUTSIDE_RELOCATION')
                return local
        return path

    def ref(self, path):
        p=Path(path).resolve(); key=str(p)
        if key not in self.files:
            with p.open('rb') as f: h=hashlib.file_digest(f,'sha256').hexdigest()
            self.files[key]=dict(path=key,bytes=p.stat().st_size,sha256=h)
        return self.files[key]
    def verify(self, spec):
        # A previous ref is not evidence that bytes at a resume boundary remain intact.
        actual=Bindings().ref(self.local_path(spec.get('path',spec.get('location'))))
        require(actual['sha256']==spec['sha256'], 'BOUND_FILE_HASH_MISMATCH', actual['path'])
        if 'bytes' in spec: require(actual['bytes']==spec['bytes'], 'BOUND_FILE_SIZE_MISMATCH',actual['path'])
        self.files[actual['path']]=actual
        return Path(actual['path'])
    def unchanged(self):
        checked=Bindings()
        for r in list(self.files.values()): checked.verify(r)
        return dict(checked_files=len(self.files), unchanged=True)

def code_binding():
    # Manifest membership is explicit so a missing module fails binding.
    names = read(ROOT / 'evaluation/binding_files.json')
    paths = [ROOT / name for name in names] + [ROOT / 'evaluation/binding_files.json']
    b = Bindings()
    refs = [b.ref(p) for p in sorted(paths)]
    return dict(files=refs, evaluator_id=stable(refs), mutable_sibling_import=False)
