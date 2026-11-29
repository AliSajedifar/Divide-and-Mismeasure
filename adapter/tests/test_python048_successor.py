import copy
import pytest

from test_python046 import fixture_bundle
from m2m_adapters.python_adapter.raw import Raw
from m2m_adapters.python_adapter.projection import Projection
from m2m_adapters.python_adapter.verify import Expected
from m2m_adapters.python_adapter.versions import members, binding_version
from m2m_adapters.python_adapter.successor import eligible_comparison


def namespace_bundle():
    b = fixture_bundle()
    b['analysis'].update(implementation='m2m-python-parser-0.4.8-namespace-receipt', interpretation={'namespace_policy':'SOURCELESS_NAMESPACE_INPUT_PORTIONS_V1'})
    b['build_units'] = [{'id':'build', 'provider_symbols':[{'id':'namespace','kind':'NAMESPACE','name':'pkg','input_id':'build','portions':[{'root_id':'root'}]}]}]
    b['relations'][3]['target'] = {'id':'namespace','address_kind':'PROVIDER_SYMBOL','locality':'LOCAL'}
    return b


def test_namespace_is_import_address_never_physical_unit():
    raw = Raw(namespace_bundle(), 'lms')
    p, e = Projection(raw), Expected(raw)
    assert len(p.units) == 3 and len(p.operations) == 2
    assert p.ledger[3]['disposition'] == 'TARGET_ROLE_CONTEXT_ONLY'
    assert p.ledger == e.ledger and p.observations() == e.observations()
    assert all(r['id'] != 'namespace' for r in p.units + p.operations)
    assert p.ledger[-1]['unknown_remainder'] and p.ledger[-1]['completeness'] == 'PARTIAL'


@pytest.mark.parametrize('question', ['CALLABLE_DECLARATION','BASE_DECLARATION','MODEL_RELATION_TARGET'])
def test_namespace_wrong_reference_kind_rejected(question):
    b = namespace_bundle()
    b['relations'][3]['question'] = question
    with pytest.raises(ValueError, match='wrong-kind'):
        Raw(b, 'lms')


def test_namespace_rejected_by_legacy_and_physical_fields():
    b = namespace_bundle()
    b['analysis']['implementation'] = 'm2m-python-parser-0.4.6-semantic-review-fixes'
    with pytest.raises(ValueError, match='namespace version'):
        Raw(b, 'lms')
    b = namespace_bundle()
    b['build_units'][0]['provider_symbols'][0]['file_id'] = 'a'
    with pytest.raises(ValueError, match='physical namespace'):
        Raw(b, 'lms')


def test_exact_dispatch_keeps_old_pins():
    assert members()['reader/m2m_python_parser/common.py']['sha256'] == '9c314f7154313587ccf9fd3cbc8961dc0507511e0fd402783c5bc4110c7a0185'
    assert members('048')['reader/m2m_python_parser/common.py']['sha256'] == '35479f47ab836349a492342f94f3ff239973e7143dadb95dadd9ec056fa8016a'
    with pytest.raises(ValueError): members('047')
    with pytest.raises(ValueError): binding_version({'format':'python-exact-raw-v1'})


def test_dependency_changes_and_ambiguity_cannot_enable_reuse():
    p = {'subject':'lms','request_counts':[2,2],'mapped_request_count':2,'changed_requests':[], 'other_differences':{'source_files':[{'pointer':'/0/membership_id','old':'a','new':'b'}]}}
    assert eligible_comparison(p, 'lms')
    q=copy.deepcopy(p);q['other_differences']['source_files'][0]['pointer']='/0/role'
    with pytest.raises(ValueError): eligible_comparison(q,'lms')
    q=copy.deepcopy(p);q['changed_requests']=[{'status':'changed'}]
    with pytest.raises(ValueError): eligible_comparison(q,'lms')
    q=copy.deepcopy(p);q['other_differences']['source_files'] *= 2
    with pytest.raises(ValueError): eligible_comparison(q,'lms')


def test_048_cannot_use_historical_046_supplemental_route(tmp_path):
    from m2m_adapters.python_adapter.cli import main
    with pytest.raises(ValueError, match='only for explicit 046'):
        main(['verify-python048', '--context', str(tmp_path/'absent-context'),
              '--run-root', str(tmp_path/'absent-package'),
              '--supplemental-evidence', str(tmp_path/'absent-evidence'),
              '--supplemental-output', str(tmp_path/'must-not-be-created')])
    assert not (tmp_path/'must-not-be-created').exists()
