"""Read-only accounting and descriptive reporting for the executed FINAL5 queue.

No algorithm or metric kernel is called here. All values come from authenticated
local dispatcher receipts and the linked seed-level result index.
"""
import csv
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from common.io import ROOT, digest, write_json
from .final5_inputs import bound_read
from .final_io import Bindings, read, lines, jsonlines
from .final_contract import CONFIG, KEYS, SLOTS
from .final_main import compact_support
from .final_vendor.contracts import require, stable
from .f03_cache import load_score, receipt_path
from .contracts import saved_partition

DIRECTION = dict(SM='higher', Static_ICP='lower', IFN='lower', NED_5_20='lower',
                 NED_R='lower', CHD='higher', CHM_E='higher')


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def summarize(values, n_planned):
    require(all(v is None or numeric(v) for v in values), 'INVALID_SUMMARY_VALUE')
    xs = [v for v in values if v is not None]
    return dict(n_planned=n_planned, n_defined=len(xs),
                mean=statistics.mean(xs) if xs else None,
                sample_sd=statistics.stdev(xs) if len(xs) > 1 else None,
                median=statistics.median(xs) if xs else None,
                observed_min=min(xs) if xs else None, observed_max=max(xs) if xs else None)


def csvwrite(path, rows):
    require(bool(rows), 'EMPTY_REPORT_TABLE', str(path))
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with Path(path).open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, separators=(',', ':'), allow_nan=False)
                             if isinstance(v, (dict, list)) else v for k, v in row.items()})


def summaries(requests, mmap, directory):
    groups = defaultdict(list)
    for s in requests:
        groups[(s['context_id'],s['family'],s['rule'])].append(s)
    output, fixed = [], []
    for (q, family, rule), rows in sorted(groups.items()):
        rows.sort(key=lambda s: -1 if s['repetition'] is None else s['repetition'])
        require(len(rows) == (1 if family == 'ORG-PARENT' else 5), 'INCORRECT_SERIES_DENOMINATOR')
        for key in KEYS:
            observations = [mmap[s['job_id']][key] if s['state'] == 'COMPLETED' else None for s in rows]
            values = [m['value'] if m else None for m in observations]
            result = dict(context_id=q,cohort=q.split('/')[0],family=family,rule=rule,metric=key,
                          preferred_direction=DIRECTION[key],series='FIXED_REFERENCE' if family == 'ORG-PARENT' else 'FIVE_REPETITION_RECIPE',
                          **summarize(values,len(rows)),
                          states=dict(Counter(m['status'] if m else s['state'] for s,m in zip(rows,observations))),
                          physical_jobs=len({s['job_id'] for s in rows if s['job_id']}),
                          repetitions=[s['repetition'] for s in rows],requested_K=[s.get('requested_K') for s in rows],
                          occupied_K=[s.get('occupied_K') for s in rows],slot_ids=[s['slot_id'] for s in rows])
            (fixed if family == 'ORG-PARENT' else output).append(result)
    csvwrite(Path(directory)/'FIVE_REPEAT_SUMMARIES.csv',output)
    csvwrite(Path(directory)/'ORG_FIXED_REFERENCE_SUMMARIES.csv',fixed)
    return output, fixed


def contrasts(requests, qmap, jmap, rmap, pmap, mmap, output):
    rows=[];pending={};b=Bindings()
    links=[s for s in requests if s['parent'] or s['source_slot']]
    # Existing natural-K descriptive reference relations. ORG remains one job,
    # referenced at each main repetition; these are links, not execution slots.
    natural={(s['context_id'],s['family'],s['repetition']):s for s in requests
             if s['family'] in ('ORG-PARENT','LEIDEN-CALL')}
    for p in pmap.values():
        for family in ['ORG-PARENT','LEIDEN-CALL']:
            ref=natural[(p['context_id'],family,None if family=='ORG-PARENT' else p['repetition'])]
            link=dict(ref,parent=p['scientific_id'],source_slot=None,repetition=p['repetition'],
                      rule='natural:'+p['view'],relation='NATURAL_K_DESCRIPTIVE',
                      parent_candidate_id=p.get('candidate_id'),parent_scientific_id=p['scientific_id'],parent_job_id=None)
            if p['state']!='READY':link.update(state='HELD',reason='PARENT_'+p['state']+': '+p['reason'])
            links.append(link)
    # Retain F03's achieved-K TF-IDF versus balanced control relation, using only
    # the same scheduled recipe and repetition, never every equal-K cross pair.
    balanced={(s['context_id'],s['repetition'],s['rule']):s for s in requests if s['family']=='RAND-BAL-K'}
    for tf in (s for s in requests if s['family']=='TFIDF-KM-ID'):
        control=balanced[(tf['context_id'],tf['repetition'],tf['rule'])]
        link=dict(control,parent=None,source_slot=tf['slot_id'],rule='K:TFIDF-KM-ID:'+tf['rule'],relation='ACHIEVED_K',
                  parent_candidate_id=tf.get('candidate_id'),parent_job_id=tf.get('job_id'),parent_scientific_id=None)
        if tf['state']!='COMPLETED':link.update(state='HELD',reason='TFIDF_PARENT_'+tf['state']+': '+str(tf['reason']))
        links.append(link)
    links=[dict(s,comparison_link_id=stable([s['context_id'],s['rule'],s['family'],s['repetition'],s['slot_id'],s['parent'],s['source_slot']]),
                generation_slot_id=s['slot_id'],generation_state=rmap[s['slot_id']]['state'],
                baseline_repetition=rmap[s['slot_id']]['repetition']) for s in links]
    require(len({s['comparison_link_id'] for s in links})==len(links),'DUPLICATE_COMPARISON_LINK')
    jsonlines(Path(output)/'COMPARISON_LINK_INDEX.jsonl',links)
    for s in links:
        main = pmap.get(s['parent'])
        prior = rmap.get(s['source_slot'])
        parent_job = jmap.get(prior.get('job_id')) if prior else None
        parent = main or parent_job
        for key in KEYS:
            control = mmap[s['job_id']][key] if s.get('job_id') in mmap else None
            peer = mmap[parent_job['job_id']][key] if parent_job else None
            reason=None;difference=None
            if s['state'] != 'COMPLETED': reason='CONTROL_'+s['state']+': '+str(s['reason'])
            elif parent is None: reason='PARENT_UNAVAILABLE'
            elif s['family'] in ('TFIDF-KM-ID','RAND-BAL-K') and s['occupied_K'] != parent.get('occupied_K',parent.get('K')):
                reason='OCCUPIED_K_UNMATCHED'
            elif not numeric(control['value']): reason='NONNUMERIC_BASELINE: '+control['status']
            elif main: reason='PENDING_FINAL_MAIN_LOCAL_SCORE'
            elif not numeric(peer['value']) or not numeric(control['value']):
                reason='NONNUMERIC_PAIR: parent='+peer['status']+'; control='+control['status']
            else:
                compatibility=['input_id','population_id','source_snapshot_id','evidence_id','evaluator_id','policy_id','unit']
                require(all(peer[k] == control[k] for k in compatibility), 'INCOMPATIBLE_BASELINE_PAIR')
                difference=peer['value']-control['value']
            eligible=reason is None
            row=dict(context_id=s['context_id'],cohort=qmap[s['context_id']]['cohort'],repetition=s['repetition'],
                comparison_id=stable([s['context_id'],s['rule'],s['family'],s['repetition'],s['slot_id'],s['parent'],s['source_slot'],key]),
                control_family=s['family'],rule=s['rule'],slot_id=s['slot_id'],control_job_id=s.get('job_id'),
                relation=s.get('relation','SAME_REPETITION_K_CONTROL' if s['family'] in ('TFIDF-KM-ID','RAND-BAL-K') else 'SAME_REPETITION_FULL_SIZE_CONTROL'),
                baseline_repetition=control['repetition'] if control else None,
                control_candidate_id=s.get('candidate_id'),control_result_id=control['result_id'] if control else None,
                parent_kind='main' if main else 'baseline',parent_scientific_id=main['scientific_id'] if main else None,
                parent_attempt=main['selected_execution'].get('attempt') if main else None,
                parent_view=main['view'] if main else (prior['family'] if prior else None),
                parent_candidate_id=parent.get('candidate_id') if parent else None,
                parent_job_id=parent_job['job_id'] if parent_job else None,parent_result_id=peer['result_id'] if peer else None,
                metric=key,preferred_direction=DIRECTION[key],sign='parent_value - baseline_value',
                parent_value=peer['value'] if peer else None,baseline_value=control['value'] if control else None,
                difference=difference,eligible=eligible,state='ELIGIBLE' if eligible else ('PENDING' if reason=='PENDING_FINAL_MAIN_LOCAL_SCORE' else 'EXCLUDED'),
                reason=reason,scope='FULL',mask=None)
            rows.append(row)
            if reason=='PENDING_FINAL_MAIN_LOCAL_SCORE':
                pid=main['scientific_id'];q=qmap[s['context_id']]
                if pid not in pending:
                    ev=bound_read(b,q['evidence'])
                    pending[pid]=dict(scientific_id=pid,context_id=s['context_id'],repetition=s['repetition'],view=main['view'],
                        selected_execution=main['selected_execution'],candidate_id=main['candidate_id'],
                        membership=main['partition'],membership_fingerprint=main['membership_fingerprint'],
                        evidence=q['evidence'],evidence_id=ev['evidence_id'],source_snapshot_id=ev['source_snapshot_id'],
                        input=q['input'],graph_fingerprint=ev['graph_fingerprint'],operation_fingerprint=ev['operation_fingerprint'],
                        unit=ev['unit'],required_evaluator_id=read(Path(output)/'EVALUATOR_ORIGIN.json')['evaluator_id'],
                        dispatcher='evaluation.final_contract.dispatch',scope='FULL',mask=None,metrics=list(KEYS),
                        reason='No final peer metric values published in authoritative completed campaign; historical scalars not imported',
                        linked_control_slots={},state='PENDING_LOCAL_EVALUATOR_REQUEST_NOT_EXECUTED')
                pending[pid]['linked_control_slots'].setdefault(s['slot_id'],{})[key]=control['result_id']
    csvwrite(Path(output)/'PAIRED_CONTRASTS.csv',rows)
    jsonlines(Path(output)/'PENDING_MAIN_LOCAL_EVALUATION.jsonl',list(pending.values()))
    groups=defaultdict(list)
    for row in rows:
        groups[(row['context_id'],row['control_family'],row['rule'],row['metric'])].append(row)
    sums=[]
    for (q,family,rule,key),group in sorted(groups.items()):
        sums.append(dict(context_id=q,cohort=qmap[q]['cohort'],control_family=family,rule=rule,metric=key,
                         preferred_direction=DIRECTION[key],sign='parent_value - baseline_value',
                         **summarize([r['difference'] for r in group],len(group)),
                         n_eligible=sum(r['eligible'] for r in group),states=dict(Counter(r['state'] for r in group))))
    csvwrite(Path(output)/'PAIRED_CONTRAST_SUMMARIES.csv',sums)
    reason=dict(positions=len(rows),states=dict(Counter(r['state'] for r in rows)),
                comparison_links=len(links),execution_requests=len(requests),
                exclusions=dict(Counter(r['reason'] for r in rows if r['reason'])),
                pending_main_candidates=len(pending),pending_main_metric_positions=len(pending)*7,
                final_main_metrics_imported=0,sign='parent_value - baseline_value',
                denominators='Per exact context, parent view/control rule and metric; five planned pairs. ORG is shared fixed reference.',
                independence='Multiple logical links to a physical job are dependent references, not additional replications.',
                masked_companions='No new mask authorized for these final donor recipes; partial MAGNET donors remain held.')
    write_json(Path(output)/'COMPARISON_ACCOUNTING.json',reason)
    return rows,reason




def audit(plan, contexts, parents, jobs, requests, metrics, history, directory):
    b = Bindings()
    qmap = {q['context_id']: q for q in contexts}
    jmap = {j['job_id']: j for j in jobs}
    rmap = {s['slot_id']: s for s in requests}
    pmap = {p['scientific_id']: p for p in parents}
    require(len(jmap) == len(jobs) and len(rmap) == len(requests), 'DUPLICATE_JOB_OR_SLOT')
    planned = {s['slot_id']: s for s in plan['slots']}
    require(len(planned) == len(plan['slots']) and set(rmap) == set(planned), 'UNACCOUNTED_PLANNED_SLOT')
    require(all(all(rmap[sid][k] == v for k, v in slot.items()) for sid, slot in planned.items()),
            'REQUEST_PLAN_MISMATCH')
    require(len(qmap) == len(contexts) and len(pmap) == len(parents)
            and all(j['context_id'] in qmap for j in jobs), 'JOB_OR_PARENT_CONTEXT_MISMATCH')
    require({s['job_id'] for s in requests if s['state'] in ('COMPLETED','FAILED')} == set(jmap),
            'UNACCOUNTED_PHYSICAL_JOB')
    require(len(requests) == plan['logical_slot_count'], 'REQUEST_TOTAL_MISMATCH')
    for ref in plan['runtime']['files']:
        b.verify(ref)
    evaluator = read(Path(directory)/'EVALUATOR_ORIGIN.json')
    from .final5_run import origin
    require(evaluator == origin(), 'REPEATED_EVALUATOR_SOURCE_BINDING')
    for ref in evaluator['files'] + evaluator['bound_local_kernel_closure']:
        b.verify(ref)
    loaded = read(Path(directory)/'LOADED_LOCAL_MODULES.json')
    require(not loaded['sibling_metric_imports'], 'NONLOCAL_EVALUATOR_EXECUTION')
    for ref in loaded['modules']:
        b.verify(ref)
    mmap = defaultdict(dict)
    require(len({m['result_id'] for m in metrics}) == len(metrics), 'DUPLICATE_METRIC_RESULT')
    for m in metrics:
        require(m['metric'] not in mmap[m['job_id']], 'DUPLICATE_METRIC_POSITION')
        mmap[m['job_id']][m['metric']] = m
    starts = Counter(h['job_id'] for h in history if h['kind'] == 'ALGORITHM_ATTEMPT_STARTED')
    finishes = Counter(h['job_id'] for h in history if h['kind'] == 'ALGORITHM_ATTEMPT_FINISHED')
    scores = Counter(h['job_id'] for h in history if h['kind'] == 'LOCAL_DISPATCH_COMPLETED')
    require(starts == finishes and set(starts) == set(jmap), 'UNRECONCILED_ALGORITHM_ATTEMPT')
    require(all(n == 1 for n in starts.values()), 'UNEXPECTED_RETRY')
    mismatch = []
    for q in contexts:
        ev = bound_read(b, q['evidence'])
        data = bound_read(b, q['input'])
        from scripts.report_example import check_evidence
        check_evidence(data, ev)
        binding = bound_read(b, q['final_binding'])
        selection = binding['selected_row']
        if 'input' in binding or 'evidence' in binding:
            require(binding.get('input') == q['input'] and binding.get('evidence') == q['evidence'],
                    'CONTEXT_SOURCE_BINDING')
        source = selection.get('source_identity', {})
        selected_revision = source.get('revision', source.get('frozen_commit', selection.get('source_revision')))
        require(data.get('revision', data.get('native_analysis', {}).get('repository')) == selected_revision, 'LEXICAL_SOURCE_REVISION_MISMATCH')
        ids = set(ev['population_ids'])
        require(ids == {e['id'] for e in data['entities']}, 'POPULATION_MISMATCH')
        require(sum(j['family'] == 'ORG-PARENT' for j in jobs if j['context_id'] == q['context_id']) == 1,
                'ORG_PHYSICAL_MULTIPLICATION')
        graph_id, operations_id = stable(ev['graph']), stable(ev['operations'])
        for j in (j for j in jobs if j['context_id'] == q['context_id']):
            run = bound_read(b, j['run'])
            require(run['seed'] == j['effective_seed'] == j['constructor_seed'], 'CONSTRUCTOR_SEED_MISMATCH')
            require((j['repetition'] is None and j['family'] == 'ORG-PARENT') or
                    j['repetition'] == j['effective_seed'] in range(5), 'REPETITION_SEED_MISMATCH')
            receipt = read(Path(directory)/'jobs'/j['job_id']/'completed.json')
            require(receipt['run'] == j['run'] and receipt['partition'] == j['partition'], 'COMPLETION_RECEIPT_MISMATCH')
            spec = receipt['spec']
            require(digest(spec) == j['job_id'] and all(j[k] == v for k, v in spec.items())
                    and j['runtime_id'] == plan['runtime']['code_id'] and j['campaign'] == plan['campaign']
                    and j['input_id'] == data['input_id'], 'JOB_SPEC_MISMATCH')
            require(run['request_id'] == j['request_id'] and run['treatment'] == j['family']
                    and run['k_requested'] == j['requested_K'] == j['K'], 'JOB_REQUEST_MISMATCH')
            require(run['status'] == j['status'] and run['candidate_id'] == j['candidate_id'], 'OUTCOME_MISMATCH')
            require(run['identity']['execution_context']['job_id'] == j['job_id'], 'GENERATION_OWNERSHIP_MISMATCH')
            if not j['partition']:
                require(not mmap.get(j['job_id']), 'FAILED_PARTITION_HAS_METRICS')
                continue
            part = bound_read(b, j['partition'])
            owner, _, state, reason = saved_partition(part, data, run, dict(run_record=run, treatment=run['treatment']))
            require(state is None, 'SAVED_PARTITION_REJECTED', str(reason))
            require(len(owner) == len(part['assignments']) and set(owner) == ids, 'NOT_FULL_BASELINE')
            sizes = sorted(Counter(owner.values()).values(), reverse=True)
            require(sizes == j['sizes'] and len(sizes) == j['occupied_K'], 'REALIZED_SIZE_MISMATCH')
            if j['requested_K'] is not None and j['requested_K'] != j['occupied_K']:
                mismatch.append(dict(job_id=j['job_id'], context_id=q['context_id'], repetition=j['repetition'],
                                     family=j['family'], requested_K=j['requested_K'], occupied_K=j['occupied_K']))
            if j['family'] == 'RAND-SIZE':
                require(sizes == j['capacities'], 'SIZE_CONTROL_MISMATCH')
            identity = dict(candidate_id=part['candidate_id'], evidence_id=ev['evidence_id'],
                            evaluator_id=evaluator['evaluator_id'])
            measured, proof = load_score(j['metric_detail']['path'], identity, owner, None)
            require(proof == j['metric_detail'], 'METRIC_DETAIL_BINDING_MISMATCH')
            require(set(mmap[j['job_id']]) == set(KEYS), 'MISSING_SEVEN_METRIC_POSITION')
            for key, m in mmap[j['job_id']].items():
                expected = dict(candidate_id=j['candidate_id'], request_id=j['request_id'], family=j['family'],
                                context_id=q['context_id'], cohort=q['cohort'], project=data['project'],
                                language=data['language'], campaign=j['campaign'], kind='new_baseline',
                                repetition=j['repetition'], effective_seed=run['seed'], requested_K=j['requested_K'],
                                sizes=sizes, population_id=data['population_id'], scope='FULL',
                                unit=ev.get('unit', data['entity_unit']), policy_id=CONFIG['composition'],
                                source_snapshot_id=ev.get('source_snapshot_id', ev.get('native_sha256')),
                                graph_fingerprint=graph_id, operation_fingerprint=operations_id,
                                column=SLOTS[KEYS.index(key)], support_detail=proof,
                                result_id='bl-final5/'+stable([identity,key]))
                require(all(m[k] == v for k, v in expected.items()), 'RESULT_JOB_ASSOCIATION')
                require(m['support'] == compact_support(measured[key]['support'])
                        and m['evidence_flags'] == measured[key]['evidence_flags'], 'RESULT_SUPPORT_MISMATCH')
                require(all(m[k] == measured[key][k] for k in ('value','raw_value','status','reason_code','metric_id')),
                        'RESULT_RECEIPT_VALUE_MISMATCH')
                require(m['evaluator_id'] == evaluator['evaluator_id'] and m['evidence_id'] == ev['evidence_id'] and
                        m['input_id'] == data['input_id'], 'RESULT_ORIGIN_MISMATCH')
                require(all(m[k] == len(ids) for k in ('U_source','U_base','U_assigned','U_scored')),
                        'RESULT_POPULATION_MISMATCH')
                require(m['occupied_K'] == len(sizes), 'RESULT_K_MISMATCH')
                require(m['value'] is None or numeric(m['value']), 'NONFINITE_RESULT')
    for s in requests:
        if s['state'] == 'HELD':
            require(s['job_id'] is None, 'HELD_SLOT_HAS_JOB')
        if s['state'] in ('COMPLETED','FAILED'):
            job = jmap[s['job_id']]
            require((s['state'] == 'COMPLETED') == bool(job['partition'])
                    and all(s[k] == job[k] for k in ('candidate_id','repetition','family','context_id',
                                                      'sizes','requested_K','occupied_K')), 'REQUEST_JOB_MISMATCH')
        if s['state'] != 'COMPLETED':
            require(s['state'] in ('HELD','FAILED') and s['reason'], 'UNEXPLAINED_REQUEST_STATE')
            continue
        j = jmap[s['job_id']]
        require(j['repetition'] == s['repetition'] and j['family'] == s['family'] and
                j['context_id'] == s['context_id'], 'REQUEST_JOB_MISMATCH')
        parent = pmap[s['parent']] if s['parent'] else (
            jmap[rmap[s['source_slot']]['job_id']] if s['source_slot'] else None)
        if parent:
            require(parent['context_id'] == s['context_id']
                    and s['parent_job_id'] == parent.get('job_id')
                    and s['parent_scientific_id'] == parent.get('scientific_id')
                    and (not s['parent'] or parent['state'] == 'READY'), 'PARENT_LINK_MISMATCH')
            require(parent['repetition'] == s['repetition'] or parent.get('family') == 'ORG-PARENT',
                    'CROSS_REPETITION_LINK')
            require(s['parent_candidate_id'] == parent['candidate_id'], 'PARENT_ID_MISMATCH')
            if s['family'] in ('TFIDF-KM-ID','RAND-BAL-K'):
                require(s['requested_K'] == parent.get('occupied_K', parent.get('K')), 'WRONG_PARENT_K')
            elif s['family'] == 'RAND-SIZE':
                require(s['sizes'] == parent['sizes'], 'WRONG_PARENT_SIZES')
        elif s['rule'] == 'K:fixed-K2':
            require(s['requested_K'] == 2 and qmap[s['context_id']]['cohort'] == 'PetClinicC0', 'WRONG_FIXED_K')
    require(sum(scores.values()) == len(mmap) and set(scores) == set(mmap), 'DISPATCH_TOTAL_MISMATCH')
    require(all(n == 1 for n in scores.values()), 'UNEXPECTED_DISPATCH_REPEAT')
    counts = dict(planned_logical_requests=len(requests), unique_generation_jobs=len(jobs),
                  actual_algorithm_attempts=sum(starts.values()), completed_algorithm_attempts=sum(finishes.values()),
                  local_dispatch_executions=sum(scores.values()), new_metric_positions=len(metrics),
                  imported_main_metric_positions=0, masked_companion_measurements=0,
                  resumptions=sum(h['kind'] == 'RESUMED' for h in history),
                  recovered_outputs=sum(h['kind'] == 'RECOVERED_COMPLETION' for h in history), retries=0,
                  request_states=dict(Counter(s['state'] for s in requests)),
                  algorithm_states=dict(Counter(j['status'] for j in jobs)),
                  metric_states=dict(Counter(m['status'] for m in metrics)),
                  physical_jobs_by_family=dict(Counter(j['family'] for j in jobs)),
                  physical_jobs_by_cohort=dict(Counter(qmap[j['context_id']]['cohort'] for j in jobs)),
                  planned_requests_by_family=dict(Counter(s['family'] for s in requests)),
                  shared_completed_links=sum(s['state'] == 'COMPLETED' for s in requests)-len(jobs),
                  main_parent_states=dict(Counter(p['state'] for p in parents)),
                  parent_holds=dict(Counter(p['reason'] for p in parents if p['state'] != 'READY')),
                  request_holds=dict(Counter(s['reason'] for s in requests if s['state'] == 'HELD')),
                  requested_occupied_K_mismatches=mismatch,
                  recorded_timing_seconds=dict(
                      deterministic_preparation=sum(p['seconds'] for p in read(Path(directory)/'PREPARATION.json')),
                      generation_wrapper=sum(j['generation_seconds'] for j in jobs),
                      evaluation_and_receipt_io=sum(j['evaluation_seconds_this_invocation'] for j in jobs),
                      first_to_last_event=(datetime.fromisoformat(history[-1]['utc'])-datetime.fromisoformat(history[0]['utc'])).total_seconds()),
                  verified_bound_files=len(b.files), evaluator_id=evaluator['evaluator_id'])
    write_json(Path(directory)/'EXECUTION_ACCOUNTING.json', counts)
    return qmap, jmap, rmap, pmap, mmap, counts


def publish_validation(directory, counts):
    write_json(Path(directory)/'FINAL_VALIDATION.json', dict(passed=True, checks=[
        'Every planned slot accounted exactly once; physical dedup separated from comparison links',
        'Actual started/finished algorithm events reconciled to native generation ownership',
        'One fresh ORG per context; every stochastic constructor received its own repetition seed',
        'Same-r donor K and exact positive size vector; no K-by-seed Cartesian expansion',
        'Full saved source partitions verified against exact input IDs and file hashes',
        'All seven positions matched authenticated commit-last local evaluator receipts',
        'Bound evaluator source files and local module origins verified'],
        accounting=counts))
