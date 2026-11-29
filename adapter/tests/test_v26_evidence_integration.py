"""Focused immutable-overlay and finite Core receiving controls."""
import copy
import hashlib
import json
from pathlib import Path
import pytest
from test_python048_successor import namespace_bundle
from m2m_adapters.python_adapter.raw import Raw
from m2m_adapters.python_adapter.projection import Projection
from m2m_adapters.python_adapter.versions import members, binding_version, witness_ids
from m2m_adapters.javascript_adapter.evidence_overlay import apply_change, index_changes

FIXTURES = Path(__file__).parent / 'fixtures'

def python_bundle():
    b = namespace_bundle()
    b['analysis']['implementation'] = 'm2m-python-parser-0.4.10-bounded-call-provenance'
    b['analysis']['interpretation']['call_member_policy'] = 'SOURCE_MEMBER_CANDIDATES_C3_OPEN_RECEIVERS_NO_EXACT_DISPATCH_V1'
    b['analysis']['interpretation']['source_view'] = {'files': [], 'authorities': []}
    return b

def test_finite_0410_core_route_and_uncertainty():
    b = python_bundle(); raw = Raw(b, 'lms'); p = Projection(raw)
    assert raw.version == '0410' and len(p.units) == 3 and len(p.operations) == 2
    assert p.ledger[-1]['unknown_remainder'] and p.ledger[-1]['completeness'] == 'PARTIAL'
    assert len(p.ledger[-1]['candidates']) == 1
    assert raw.refs['namespace']['kind'] == 'NAMESPACE'
    assert raw.entities['tb']['kind'] == 'TYPE'
    assert all(u['id'] != 'namespace' for u in p.units + p.operations)
    assert members('0410')['reader/m2m_python_parser/common.py'] != members('048')['reader/m2m_python_parser/common.py']
    assert binding_version({'format': 'python0410-exact-raw-v1'}) == '0410'
    with pytest.raises(ValueError, match='witness publication'): witness_ids(raw)
    b['analysis']['implementation'] += '-unknown'
    with pytest.raises(ValueError, match='unsupported Python producer'): Raw(b, 'lms')

@pytest.mark.parametrize('key,value', [('files', ['excluded.py']), ('authorities', ['C0-mask'])])
def test_core_route_rejects_bounded_source_view(key, value):
    b = python_bundle(); b['analysis']['interpretation']['source_view'][key] = value
    with pytest.raises(ValueError, match='cannot expose bounded source views'): Raw(b, 'lms')

def test_parameter_is_not_a_callable_target():
    b = python_bundle(); b['entities'][4]['kind'] = 'PARAMETER'
    with pytest.raises(ValueError, match='wrong-kind'): Raw(b, 'lms')

@pytest.fixture
def real_js():
    p = FIXTURES/'js-decent/real-record.json'
    return json.loads(p.read_bytes())

def apply(x):
    return apply_change(x['raw_record'], x['raw_json'], x['change']['pointer'], x['change'],
                        base_sha256=x['manifest_binding']['base_artifact']['sha256'], manifest=x['manifest_binding'])

def test_real_direct_target_preserves_runtime_and_original(real_js):
    before = copy.deepcopy(real_js)
    got = apply(real_js)
    assert got == real_js['after_record'] and real_js == before
    assert got['runtime_dispatch']['status'] == 'UNKNOWN'
    assert got['id'] == real_js['raw_record']['id']
    assert got['declared_target']['candidate_completeness'] == 'COMPLETE'
    assert index_changes([real_js['change']]) == {got['id']: real_js['change']}

@pytest.mark.parametrize('fault,match', [('base','detached'),('before','before'),('row','raw row'),('context','context'),('candidate','target/candidate'),('runtime','runtime')])
def test_overlay_fails_closed(real_js, fault, match):
    x = copy.deepcopy(real_js)
    if fault == 'base':
        with pytest.raises(ValueError, match=match):
            apply_change(x['raw_record'],x['raw_json'],x['change']['pointer'],x['change'],base_sha256='wrong',manifest=x['manifest_binding'])
        return
    if fault == 'before': x['change']['before']['status'] = 'UNSUPPORTED'
    if fault == 'row': x['change']['raw_row_sha256'] = '0'*64
    if fault == 'candidate': x['change']['candidate_ids'].append('other')
    if fault == 'runtime': x['change']['runtime_dispatch']['status'] = 'RESOLVED'
    if fault == 'context':
        target = x['change']['after']['target']['stable_id']
        next(p['record'] for p in x['change']['proof'] if p['record'].get('id') == target)['context_id'] = 'wrong'
    with pytest.raises(ValueError, match=match): apply(x)

def test_duplicate_evidence_rejected(real_js):
    with pytest.raises(ValueError, match='duplicate'): index_changes([real_js['change'],real_js['change']])
