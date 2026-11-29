"""Handwritten synthetic contracts/native records; no excerpt placeholders."""
import base64
import os
from pathlib import Path
import yaml
from common.io import ROOT
import hashlib
from common.io import digest


def helper_config():
    path = Path(os.environ.get('BASELINE_TEST_CONFIG', ROOT / 'config.yaml'))
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def source(file_id, path, text, language):
    raw = text.encode('utf-8')
    row = dict(id=file_id, path=path, encoding='UTF-8', parse_status='PARSED', role='TEST', origin='AUTHORED')
    if language == 'python':
        row.update(bytes_base64=base64.b64encode(raw).decode(), byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    elif language == 'go':
        row.update(content_base64=base64.b64encode(raw).decode(), byte_length=len(raw), sha256=hashlib.sha256(raw).hexdigest(), semantic_inclusion='SELECTED', parse_status='OK')
    else:
        row.update(original_content_base64=base64.b64encode(raw).decode(), original_byte_length=len(raw), original_hash=hashlib.sha256(raw).hexdigest(), canonical_utf8_text=text, canonical_utf8_length=len(raw), parse_status='PARSED_FULL', inclusion_state='INCLUDED', source_set_role='PRODUCTION')
    return row


def normalized():
    entities = [dict(id=str(i), native_id=str(i), file_id=str(i), kind='FILE', path=path, lexical=dict(state='observed_nonempty' if counts else 'observed_empty', tokens=counts, reason_codes=[])) for i, (path, counts) in enumerate([('root.py', {'alpha': 2, 'beta': 1}), ('a/common/one.py', {'alpha': 1}), ('b/common/two.py', {}), ('b/common/three.py', {'alpha': 1})])]
    data = dict(schema_version='mono2micro-baseline-input-v1', input_id=None, artifact_set_id='synthetic', language='python', project='synthetic', population_policy='native-selected-population-v1', entity_unit='MODULE', entities=entities, calls=dict(state='available', scan_complete=True, edges=[dict(source_id='0', target_id='1', site_count=3), dict(source_id='1', target_id='0', site_count=1), dict(source_id='1', target_id='2', site_count=9), dict(source_id='3', target_id='3', site_count=2)]))
    data['population_id'] = digest(dict(policy=data['population_policy'], entity_unit=data['entity_unit'], entity_ids=[e['id'] for e in entities]))
    data['input_id'] = digest({k:v for k,v in data.items() if k!='input_id'})
    return data
