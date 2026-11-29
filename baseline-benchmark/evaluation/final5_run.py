"""Finite sequential five-repeat orchestration; algorithms and metrics stay local."""
import argparse
import importlib
import os
import platform
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from common.io import ROOT, digest, write_json
from common.contracts import validate_input
from common.partition import make_partition
from run import run_requests, versions
from .final5_inputs import put, bound_read
from .final5_parents import CORE_DONORS, PET_DONORS
from .final_io import Bindings, read, lines, jsonlines
from .final_contract import dispatch, KEYS, SLOTS, CONFIG
from .f03_cache import save_score, load_score, receipt_path
from .final_main import compact_support
from .contracts import saved_partition
from .final_vendor.contracts import require, stable


def utc():return datetime.now(timezone.utc).isoformat()


def origin():
    b=Bindings()
    names=['evaluation.final_contract','evaluation.f03_cache','evaluation.final_io','evaluation.final_main','evaluation.contracts',
           'evaluation.final_vendor.source_entity','evaluation.final_vendor.publication_metrics',
           'evaluation.final_vendor.metrics.structural','evaluation.final_vendor.metrics.cohesion',
           'evaluation.final_vendor.fractional_overlap','evaluation.final_vendor.dual_views',
           'evaluation.final_vendor.report_repair','evaluation.final_vendor.contracts']
    files=[]
    for name in names:
        module=importlib.import_module(name);p=Path(module.__file__).resolve()
        require(p.is_relative_to((ROOT/'evaluation').resolve()),'NONLOCAL_EVALUATOR_MODULE',str(p))
        files.append(dict(module=name,**b.ref(p)))
    closure=[b.ref(p) for p in sorted((ROOT/'evaluation/final_vendor').rglob('*.py'))]
    return dict(evaluator_id=stable(dict(files=files,closure=closure)),dispatcher='evaluation.final_contract.dispatch',
                files=files,bound_local_kernel_closure=closure,sibling_metric_imports=[],policy={k:v for k,v in CONFIG.items() if k not in ('selection','signatures','effective_host_setting')},
                selection='EXPLICIT_PREPARED_INPUT',signature_mapping='BOUND_NATIVE_OPERATION_FACTS')


def code_runtime():
    names=['run.py','common/io.py','common/contracts.py','common/partition.py','org_parent/run.py','leiden_call/run.py',
           'tfidf_km_id/run.py','random_controls/run.py','evaluation/final5_inputs.py','evaluation/final5_parents.py',
           'evaluation/final5_run.py','requirements.lock','config.yaml','evaluation/contracts.py']
    b=Bindings();files=[b.ref(ROOT/n) for n in names]
    files.extend(b.ref(ROOT/n) for n in read(ROOT/'runtime_files.json')['files'] if n not in names)
    return dict(code_id=digest(files),files=files,python=platform.python_version(),executable=sys.executable,numeric_threads=1,
                dependencies=versions(['numpy','scipy','scikit-learn','threadpoolctl','igraph','leidenalg']))


def seed_for(repetition):
    require(type(repetition) is int and repetition in range(5),'INVALID_REPETITION')
    return repetition


def make_slots(context,parents):
    q=context['context_id'];slots=[]
    def add(family,rule,r,parent=None,source=None):
        key=dict(context_id=q,family=family,rule=rule,repetition=r)
        slots.append(dict(key,slot_id=digest(key),effective_seed=None if family=='ORG-PARENT' else seed_for(r),
                          parent=parent,source_slot=source))
        return slots[-1]['slot_id']
    org=add('ORG-PARENT','natural',None)
    for r in range(5):
        leiden=add('LEIDEN-CALL','natural',r)
        targets=[('ORG-PARENT',None,org),('LEIDEN-CALL',None,leiden)]
        targets += [(p['view'],p['scientific_id'],None) for p in parents if p['repetition']==r]
        if context['cohort']=='PetClinicC0':targets += [('fixed-K2',None,None)]
        for role,parent,source in targets:
            tf=add('TFIDF-KM-ID','K:'+role,r,parent,source)
            add('RAND-BAL-K','K:'+role,r,parent,source)
            add('RAND-SIZE','size:TFIDF-KM-ID:K:'+role,r,None,tf)
            if role!='fixed-K2':add('RAND-SIZE','size:'+role,r,parent,source)
    return slots


class Runner:
    def __init__(self, output, campaign):
        self.work = Path(output).resolve()
        self.campaign = campaign
        self.b=Bindings();self.runtime=code_runtime();self.evaluator=origin();self.jobs={};self.outcomes={};self.metrics=[];self.events=[];self.preparation=[]
        put(self.work/'EVALUATOR_ORIGIN.json',self.evaluator);put(self.work/'RUNTIME_BINDING.json',self.runtime)

    def event(self,kind,**values):
        row=dict(utc=utc(),kind=kind,**values)
        p=self.work/'ATTEMPT_HISTORY.jsonl';p.parent.mkdir(parents=True,exist_ok=True)
        import json
        with p.open('a',encoding='utf-8') as f:f.write(json.dumps(row,sort_keys=True,allow_nan=False)+'\n');f.flush();os.fsync(f.fileno())
        self.events.append(row)

    def execute(self,q,data,ev,slot,k=None,sizes=None,features=None):
        family=slot['family'];r=slot['repetition'];seed=slot['effective_seed']
        capacities=sorted(sizes,reverse=True) if sizes else None
        spec=dict(campaign=self.campaign,context_id=q['context_id'],input_id=data['input_id'],family=family,
                  repetition=r,effective_seed=seed,K=k,capacities=capacities,runtime_id=self.runtime['code_id'])
        job_id=digest(spec)
        if job_id in self.jobs:return self.jobs[job_id]
        dest=self.work/'jobs'/job_id;receipt=dest/'completed.json';action='EXECUTED'
        if receipt.exists():
            done=read(receipt);require(done['spec']==spec,'STALE_FINAL5_RESUME')
            run=bound_read(self.b,done['run']);part=bound_read(self.b,done['partition']) if done.get('partition') else None
            action='RESUMED';self.event('RESUMED',job_id=job_id,additional_algorithm_attempts=0)
        else:
            if (dest/'started.json').exists():
                # Recover an authentic completed write after collector interruption.
                found=list(dest.glob('native/*/*/run.json'))
                if family=='RAND-SIZE' and (dest/'run.json').exists():found=[dest/'run.json']
                require(len(found)==1,'INTERRUPTED_JOB_REQUIRES_ATTEMPT_RECONCILIATION',job_id)
                run=read(found[0]);require(run['identity'].get('execution_context',{}).get('job_id')==job_id,'RECOVERY_OWNERSHIP')
                p=found[0].parent/'partition.json';part=read(p) if p.exists() else None
                done=dict(spec=spec,run=self.b.ref(found[0]),partition=self.b.ref(p) if part else None)
                action='RECOVERED_COMPLETION';self.event(action,job_id=job_id,additional_algorithm_attempts=0)
            else:
                put(dest/'started.json',dict(spec=spec,utc=utc(),pid=os.getpid(),execution_context=dict(campaign=self.campaign,job_id=job_id)))
                self.event('ALGORITHM_ATTEMPT_STARTED',job_id=job_id,family=family,context_id=q['context_id'],repetition=r,seed=seed)
                if family=='RAND-SIZE':
                    from random_controls.run import allocate
                    require(capacities and all(type(x)is int and x>0 for x in capacities) and sum(capacities)==len(data['entities']),'INVALID_CAPACITIES')
                    started=time.perf_counter();labels,diagnostics=allocate(len(data['entities']),capacities,seed)
                    identity=dict(spec,execution_context=dict(campaign=self.campaign,job_id=job_id));rid=digest(identity)
                    part=make_partition(data,family,rid,labels);counts=Counter(x['cluster_id'] for x in part['assignments'])
                    run=dict(schema_version='mono2micro-baseline-run-v1',request_id=rid,candidate_id=part['candidate_id'],
                        input_id=data['input_id'],population_id=data['population_id'],artifact_set_id=data['artifact_set_id'],
                        language=data['language'],project=data['project'],treatment=family,parameters=dict(K=None,seed=seed,capacities=capacities),
                        k_requested=None,k_actual=len(counts),seed=seed,cluster_sizes=list(counts.values()),status='success',reason=None,
                        identity=identity,warnings=[],diagnostics=diagnostics,elapsed_seconds=time.perf_counter()-started)
                    put(dest/'partition.json',part);put(dest/'run.json',run);runpath=dest/'run.json';partpath=dest/'partition.json'
                else:
                    runs=run_requests(data,[family],[k] if k is not None else None,[seed] if seed is not None else None,
                        output=dest/'native',prepared_text=features,
                        execution_context=dict(campaign=self.campaign,job_id=job_id,repetition=r,runtime_id=self.runtime['code_id']))
                    require(len(runs)==1,'UNAUTHORIZED_CARTESIAN_EXPANSION')
                    runpath=Path(runs[0]['path'])/'run.json';run=read(runpath);partpath=runpath.parent/'partition.json'
                    part=read(partpath) if run['candidate_id'] else None
                done=dict(spec=spec,run=self.b.ref(runpath),partition=self.b.ref(partpath) if part else None)
                self.event('ALGORITHM_ATTEMPT_FINISHED',job_id=job_id,status=run['status'],candidate_id=run['candidate_id'],run=done['run'])
            # Completion receipt is last, after native outputs and recorded outcome.
            put(receipt,done)
        job=dict(spec,job_id=job_id,action=action,status=run['status'],reason=run['reason'],candidate_id=run['candidate_id'],
                 request_id=run['request_id'],requested_K=k,occupied_K=run['k_actual'],sizes=sorted(run['cluster_sizes'],reverse=True) if part else None,
                 run=done['run'],partition=done['partition'],generation_seconds=run['elapsed_seconds'],constructor_seed=run['seed'],
                 warnings=run['warnings']+run['diagnostics'].get('warnings',[]))
        if part:self.score(q,data,ev,run,part,job)
        self.jobs[job_id]=job
        print('JOB',len(self.jobs),q['context_id'],family,'r',r,'K',k,run['status'],action,flush=True)
        return job

    def score(self,q,data,ev,run,part,job):
        owner,support,state,reason=saved_partition(part,data,run,dict(run_record=run,treatment=run['treatment']))
        require(state is None,'INVALID_SAVED_BASELINE',str(reason))
        require(ev['input_id']==data['input_id'],'EVIDENCE_INPUT_MISMATCH')
        identity=dict(candidate_id=part['candidate_id'],evidence_id=ev['evidence_id'],evaluator_id=self.evaluator['evaluator_id'])
        detail=self.work/'metrics'/(digest(identity)+'.json');start=time.perf_counter()
        if detail.exists() or receipt_path(detail).exists():
            measured,ref=load_score(detail,identity,owner,None);action='AUTHENTICATED_METRIC_REUSE'
        else:
            measured=dispatch(owner,ev);ref=save_score(detail,identity,owner,measured);action='LOCAL_DISPATCH_EXECUTED'
            self.event('LOCAL_DISPATCH_COMPLETED',job_id=job['job_id'],identity=identity,support_detail=ref)
        job['evaluation_seconds_this_invocation']=time.perf_counter()-start;job['score_action']=action;job['metric_detail']=ref
        for m in KEYS:
            v=measured[m]
            record=dict(campaign=self.campaign,context_id=q['context_id'],cohort=q['cohort'],language=q['language'],project=q['project'],
                kind='new_baseline',job_id=job['job_id'],candidate_id=part['candidate_id'],request_id=run['request_id'],
                family=job['family'],repetition=job['repetition'],effective_seed=run['seed'],requested_K=job['requested_K'],occupied_K=job['occupied_K'],
                sizes=job['sizes'],U_source=len(data['entities']),U_base=len(data['entities']),U_assigned=len(owner),U_scored=len(owner),unit=ev.get('unit',data['entity_unit']),
                input_id=data['input_id'],population_id=data['population_id'],source_snapshot_id=ev.get('source_snapshot_id', ev.get('native_sha256')),
                graph_fingerprint=stable(ev['graph']),operation_fingerprint=stable(ev['operations']),evidence_id=ev['evidence_id'],
                evaluator_id=self.evaluator['evaluator_id'],policy_id=CONFIG['composition'],metric=m,column=SLOTS[KEYS.index(m)],
                metric_id=v['metric_id'],value=v['value'],raw_value=v['raw_value'],status=v['status'],reason_code=v['reason_code'],
                scope='FULL',support=compact_support(v['support']),evidence_flags=v['evidence_flags'],support_detail=ref)
            record['result_id']='bl-final5/'+stable([identity,m]);self.metrics.append(record)

    def context(self,q,slots,parents):
        data=bound_read(self.b,q['input']);ev=bound_read(self.b,q['evidence']);validate_input(data)
        from scripts.report_example import check_evidence
        check_evidence(data, ev)
        pmap = {p['scientific_id']: p for p in parents}
        require(len(pmap) == len(parents), 'DUPLICATE_PARENT')
        for p in parents:
            require(p['context_id'] == q['context_id'] and p['adopted_donor'], 'PARENT_CONTEXT_MISMATCH')
            if p['state'] == 'READY':
                native = bound_read(self.b, p['partition'])
                membership = native['membership']
                sizes = sorted(Counter(membership.values()).values(), reverse=True)
                require(set(membership) == set(ev['population_ids']) and p['membership_fingerprint'] == stable(membership)
                        and p['candidate_id'] == 'final-main/' + stable(native)
                        and p['sizes'] == sizes and p['K'] == len(sizes), 'PARENT_AXIS_OR_SIZE_MISMATCH')
        features=None
        if not any(e['lexical']['state']=='unavailable' for e in data['entities']):
            from tfidf_km_id.run import fit_text
            start=time.perf_counter()
            try:
                features,vocabulary=fit_text(data)
            except ValueError as exc:
                if str(exc) != 'all_empty_vocabulary':
                    raise
            if features is not None:
                prep=dict(context_id=q['context_id'],input_id=data['input_id'],population_id=data['population_id'],N=features.shape[0],
                      dimension=features.shape[1],nnz=features.nnz,zero_rows=int(sum(features.getnnz(axis=1)==0)),
                      vocabulary_sha256=digest(vocabulary),seconds=time.perf_counter()-start,action='DETERMINISTIC_PREPARATION',algorithm_executions=0)
                self.preparation.append(prep)
        # Stages avoid controls of unavailable donors and avoid any K x seed union.
        for family in ['ORG-PARENT','LEIDEN-CALL','TFIDF-KM-ID','RAND-BAL-K','RAND-SIZE']:
            for slot in (s for s in slots if s['family']==family):
                k=None;sizes=None;dependency=None;hold=None
                if slot['parent']:
                    parent=pmap[slot['parent']]
                    require(parent['repetition']==slot['repetition'],'CROSS_REPETITION_PARENT')
                    if parent['state']!='READY':hold=parent['reason']
                    else:dependency=parent;k=parent['K'];sizes=parent['sizes']
                elif slot['source_slot']:
                    dep=self.outcomes[slot['source_slot']]
                    if dep['state']!='COMPLETED':hold='DEPENDENT_SLOT_'+dep['state']+': '+str(dep.get('reason'))
                    else:
                        dependency=self.jobs[dep['job_id']];k=dependency['occupied_K'];sizes=dependency['sizes']
                elif slot['rule']=='K:fixed-K2':k=2
                if family in ('TFIDF-KM-ID','RAND-BAL-K') and k is None and hold is None:hold='MISSING_AUTHORIZED_K'
                if family=='RAND-SIZE' and sizes is None and hold is None:hold='MISSING_AUTHORIZED_FULL_SIZES'
                if family=='TFIDF-KM-ID' and features is None:hold='LEXICAL_PREREQUISITE_UNAVAILABLE'
                if hold:
                    self.outcomes[slot['slot_id']]=dict(slot,state='HELD',reason=hold,job_id=None);continue
                job=self.execute(q,data,ev,slot,k=k if family in ('TFIDF-KM-ID','RAND-BAL-K') else None,
                                 sizes=sizes if family=='RAND-SIZE' else None,features=features)
                self.outcomes[slot['slot_id']]=dict(slot,state='COMPLETED' if job['partition'] else 'FAILED',job_id=job['job_id'],
                    candidate_id=job['candidate_id'],requested_K=job['requested_K'],occupied_K=job['occupied_K'],sizes=job['sizes'],
                    reason=job['reason'],parent_candidate_id=dependency.get('candidate_id') if dependency else None,
                    parent_job_id=dependency.get('job_id') if dependency else None,
                    parent_scientific_id=dependency.get('scientific_id') if dependency else None)
        self.check_locality()
        self.publish()

    def check_locality(self):
        illegal=[];loaded=[]
        for name,mod in sys.modules.items():
            f=getattr(mod,'__file__',None)
            if not f:continue
            p=Path(f).resolve()
            if name.startswith('evaluation.') and not p.is_relative_to((ROOT/'evaluation').resolve()):illegal.append(dict(module=name,path=str(p)))
            if name.startswith('evaluation.') and p.suffix=='.py':loaded.append(dict(module=name,**self.b.ref(p)))
        require(not illegal,'SIBLING_EVALUATOR_IMPORTED',str(illegal))
        write_json(self.work/'LOADED_LOCAL_MODULES.json',dict(sibling_metric_imports=illegal,modules=loaded))

    def publish(self):
        jsonlines(self.work/'OUTPUT_INDEX.jsonl',list(self.jobs.values()))
        jsonlines(self.work/'REQUEST_INDEX.jsonl',list(self.outcomes.values()))
        jsonlines(self.work/'SEVEN_METRIC_ROWS.jsonl',self.metrics)
        write_json(self.work/'PREPARATION.json',self.preparation)



def main():
    """Run the five-repeat protocol on an explicitly prepared context."""
    from common.io import new_directory
    from scripts.report_example import check_evidence
    from .final5_report import audit, summaries, contrasts, publish_validation
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument('--prepared', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--campaign', required=True, help='Identity for this independent series')
    args = parser.parse_args()
    for key in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','VECLIB_MAXIMUM_THREADS','NUMEXPR_NUM_THREADS'):
        os.environ[key] = '1'
    work = new_directory(args.output)
    b = Bindings()
    inp, evp = args.prepared/'input.json', args.prepared/'evidence.json'
    data, ev = read(inp), read(evp)
    check_evidence(data, ev)
    cohort = 'Independent'
    context = dict(context_id='/'.join([cohort, data['language'], data['project']]), cohort=cohort,
                   language=data['language'], project=data['project'], input=b.ref(inp), evidence=b.ref(evp))
    revision = data.get('revision', data.get('native_analysis', {}).get('repository'))
    binding = work/'source_binding.json'
    put(binding, dict(selected_row=dict(source_identity=dict(revision=revision)), input=context['input'], evidence=context['evidence']))
    context['final_binding'] = b.ref(binding)
    runner = Runner(work, args.campaign)
    slots = make_slots(context, [])
    plan = dict(campaign=args.campaign, runtime=runner.runtime, slots=slots, logical_slot_count=len(slots))
    put(work/'plan.json', plan)
    runner.context(context, slots, [])
    requests = lines(work/'REQUEST_INDEX.jsonl')
    qmap,jmap,rmap,pmap,mmap,counts = audit(read(work/'plan.json'), [context], [], lines(work/'OUTPUT_INDEX.jsonl'),
                                           requests, lines(work/'SEVEN_METRIC_ROWS.jsonl'),
                                           lines(work/'ATTEMPT_HISTORY.jsonl'), work)
    summaries(requests,mmap,work)
    contrasts(requests,qmap,jmap,rmap,pmap,mmap,work)
    publish_validation(work, counts)


if __name__ == '__main__':
    main()
