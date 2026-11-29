"""Prepare a selected direct adapter input and its independently read operation evidence."""
import argparse
from pathlib import Path
import yaml
from adapter.build import adapt
from common.io import read_json, write_json
from evaluation import contracts
from evaluation.dependencies import validate_prepared
from evaluation.final_io import Bindings
from evaluation.final_vendor.contracts import stable
from evaluation.prepare import prepare_subject
from evaluation.reporting import read_jsonl


def prepare(locator, language, project, config, output):
    selected = [s for s in read_json(locator)['subjects'] if (s['language'],s['project']) == (language,project)]
    contracts.require(len(selected) == 1, 'EXPECTED_ONE_SELECTED_SUBJECT')
    tool_config = yaml.safe_load(config.read_text(encoding='utf-8'))
    contracts.require(tool_config.get('numeric_threads') == 1, 'EXPECTED_SINGLE_NUMERICAL_THREAD')
    native = selected[0]
    result = adapt(native, tool_config, output)
    contracts.require(result['status'] == 'success', result.get('reason', 'ADAPTER_FAILED'))
    data = read_json(output/'input.json')
    manifest = read_json(output/'manifest.json')
    subject = dict(native_selection=native, input_path=str(output/'input.json'), manifest_path=str(output/'manifest.json'),
                   scratch_path=result['scratch_path'], manifest_record=manifest,
                   **{key:data[key] for key in ('language','project','entity_unit','input_id','population_id','artifact_set_id')})
    record = prepare_subject(subject, output/'operations')
    view = validate_prepared(record,subject)
    rows = read_jsonl(Path(record['view_path']).with_name('operations.jsonl'))
    facts = {}
    for op in rows:
        oid, owner, sig = op['operation_id'], op['owner_entity_id'], op['signature']
        contracts.require(oid not in facts,'DUPLICATE_OPERATION_ID')
        fact = dict(id=oid,owner_id=owner,name=op['simple_name'],inventory_known=view['inventories'][owner]['state']=='complete')
        if sig is None:
            fact.update(signature_known=False,signature_evidence=dict(parameters=None,returns=None))
        else:
            fact.update(signature_known=True,input_atoms=sig['inputs'],output_atoms=sig['outputs'])
        facts[oid] = fact
    calls = data['calls']
    graph = dict(available=calls['state']!='unavailable',complete=calls['scan_complete'] and calls['state']!='partial',
                 valid=calls['state']!='invalid', count_mode='CALLSITE_TARGET_ENTITY',
                 positive_pairs=[list(e) for e in contracts.graph(data)])
    source = dict(repository=data['repository'], revision=data['revision'], producer=data['producer'])
    evidence = dict(schema='baseline-final-evidence-v1', unit=data['entity_unit'], population_ids=[e['id'] for e in data['entities']],
                    **{k:data[k] for k in ('input_id','population_id','artifact_set_id')}, operations=facts, graph=graph,
                    inventories=view['inventories'], operation_fingerprint=stable(facts),graph_fingerprint=stable(graph),
                    source_identity=source,source_snapshot_id=stable(source),view=Bindings().ref(record['view_path']))
    evidence['evidence_id'] = stable(evidence)
    write_json(output/'evidence.json',evidence)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('subjects','config','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--language',choices=['python','java','javascript','go'],required=True)
    parser.add_argument('--project',required=True)
    args = parser.parse_args()
    prepare(args.subjects,args.language,args.project,args.config,args.output.resolve())
