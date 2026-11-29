"""Small deterministic JSONL/CSV/report support."""
import json
import math
from pathlib import Path


def write_jsonl(path,rows):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf-8',newline='\n') as f:
        for r in rows:f.write(json.dumps(r,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':'))+'\n')


def read_jsonl(path):
    with open(path,encoding='utf-8-sig') as f:return [json.loads(l) for l in f if l.strip()]


