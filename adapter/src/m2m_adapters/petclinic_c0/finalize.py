"""Repair affected staged slots and independently seal the explicit selection."""
import datetime
import traceback
from pathlib import Path

from ..resources import implementation_file
from . import consumers, dcp, evidence, expected, intake, package, policy, projection
from .cli import implementation, status
from .common import binding, canonical, read, require, sha, write


def finalize(work, reader_python, methods_root):
    work = work.resolve(); inputs = work/'Inputs'
    index = read(work/'C0_PREPARED_INDEX.json')
    impl = implementation(); exposure = policy.contract()
    snap = work/'implementation-snapshots'/impl['identity']
    for name, spec in impl['files'].items():
        require(binding(implementation_file(name)) == spec, 'implementation changed before source capture')
        target = snap/name; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes((implementation_file(name)).read_bytes())
    write(work/'final-implementation.json', impl)
    final = []
    for lang in ('java', 'js', 'python', 'go'):
        print('Final independent checks '+lang, flush=True)
        c = intake.context(lang, inputs, work, reader_python)
        e = expected.reconstruct(c)
        p = projection.project(c)
        schema = dcp.inspect(c, work)
        evidence.record(c, e, work)
        write(work/'checks'/(lang+'-population-final.json'), p['observation'])
        index['language_observations'][lang] = {'intake': c.receipt, 'population': p['observation'], 'dcp': schema['status']}
        for old in [r for r in index['slots'] if r['language'] == lang]:
            method = old['method']; native = old['parser']
            for member, spec in native['members'].items():
                require(binding(inputs/native['parser_root']/member) == spec, 'Parser dependency changed before selection')
            needs_emit = lang == 'python' and method != 'data-centric' or (lang == 'go' and method == 'mo2om')
            if method == 'data-centric' and not schema.get('feature_ready'):
                row = status(inputs, lang, method, 'BLOCKED_MANDATORY_CONSUMER_OR_SCHEMA', schema['required'], native,
                             {'owner': schema['owner'], 'evidence': '_evidence/petclinic-c0/checks/'+lang+'-dcp.json'})
                final.append(row); continue
            if method == 'mo2om' and lang == 'java':
                final.append(old); continue
            out = inputs/lang/method/'petclinic-c0'/('package-r2' if lang == 'python' else 'package')
            if needs_emit:
                require(not out.exists(), 'fresh immutable replacement required: '+str(out))
                package.emit(out, method, c, p, schema, exposure, impl, native)
            else:
                require(old['state'].startswith('READY'), 'unresolved operational slot: '+lang+'/'+method)
                out = inputs/old['package']
            bound_impl = read(out/'implementation-binding.json')
            for member, spec in bound_impl['files'].items():
                require(binding(work/'implementation-snapshots'/bound_impl['identity']/member) == spec, 'missing exact historical writer code')
            receipt = package.verify(out, method, c, e, exposure, bound_impl, native)
            receipt['current_verifier'] = impl['identity']
            if needs_emit:
                receipt['input_only_consumer'] = consumers.check(out, method, lang, e, methods_root, work)
                write(out/'verification-receipt.json', receipt)
            else:
                receipt['input_only_consumer'] = read(out/'verification-receipt.json')['input_only_consumer']
                receipt['retained_input_loading_receipt'] = binding(out/'verification-receipt.json')
            supplemental = work/'checks'/('final-'+lang+'-'+method+'.json')
            write(supplemental, receipt)
            details = {'package': out.relative_to(inputs).as_posix(), 'manifest': binding(out/'manifest.json'), 'verification': binding(out/'verification-receipt.json'),
                       'supplemental_verification': {'path': '_evidence/petclinic-c0/checks/'+supplemental.name, **binding(supplemental)},
                       'unit_count': receipt['unit_count'], 'shapes': receipt['shapes'], 'consumer_status': 'PASS_INPUT_ONLY',
                       'documents': read(out/'input-contract.json')['documents'], 'limits': old.get('limits', []),
                       'native_mapping': '_evidence/petclinic-c0/checks/'+lang+'-complete-native-view-map.json'}
            if lang == 'python':
                details['predecessor_preserved'] = old.get('package')
                details['change'] = 'Scope-named context classes/association assignment withheld from method text and structural endpoint admission; raw producer bytes unchanged'
            row = status(inputs, lang, method, 'READY_ADAPTED_INPUT_WITH_LIMITS', [], native, details)
            final.append(row)
            print(lang+'/'+method+' verified '+str(receipt['unit_count']), flush=True)
    index['slots'] = final
    index['ready'] = sum(r['state'].startswith('READY') for r in final)
    index['blocked'] = 28-index['ready']
    index['final_verifier_implementation'] = impl['identity']
    index['gate'] = 'PETCLINIC_C0_28_ADAPTED_INPUTS_DELIVERED_WITH_EXPLICIT_LIMITS' if index['ready'] == 28 else 'PETCLINIC_C0_ADAPTER_DELIVERY_PARTIAL_WITH_EXACT_DEPENDENCIES'
    index['prepared_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    index['selection_rule'] = 'Use this index, never Core selector, historical roots, run-2/B or newest mtime; evaluator correspondence is forbidden to algorithms'
    require(len(final) == len({(r['language'], r['method']) for r in final}) == 28, 'final slot cardinality')
    write(work/'C0_FINAL_SELECTION.json', index)
    print('Final prepared selection: '+str(index['ready'])+'/28 ready, '+str(index['blocked'])+' exact blockers', flush=True)
    return 0
