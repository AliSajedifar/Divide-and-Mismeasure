"""Deterministic identities and baseline-owned publication."""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def read_json(path):
    with open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    with open(temporary, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(value, f, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        f.write('\n')
    os.replace(temporary, path)


def code_identity():
    # Explicit checked-in allowlist: never recursively hash artifacts/environments.
    paths = read_json(ROOT / 'runtime_files.json')['files']
    return digest({p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths})


def new_directory(path):
    path = Path(path)
    if path.exists():
        raise FileExistsError(f'Output already exists; choose a new --output: {path}')
    path.mkdir(parents=True)
    return path
