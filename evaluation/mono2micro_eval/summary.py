"""Five-repeat display statistics for normalized measurement records."""
import statistics
from collections import defaultdict
from .contracts import require, stable
from .metadata_repair import ORDER
from .source_entity import COLS


def summary(rows):
    main=[r for r in rows if r['record_role']=='MAIN_OBLIGATION'];diag={(r['logical_id'],r['view'],r['metric']):r for r in rows if r['record_role']=='ASSIGNED_ONLY_DIAGNOSTIC'}
    groups=defaultdict(list)
    for r in main:
        d=diag.get((r['logical_id'],r['view'],r['metric']));shown=r if r['status']=='VALUE' or not d else d
        key=tuple(r[k] for k in ['campaign','arm','language','subject','method','effective_condition','view','projection_policy','policy_id','evidence_id','base_population_fingerprint','unit','metric'])
        groups[key].append((r,shown))
    result=[]
    for key,members in groups.items():
        members.sort(key=lambda p:p[0]['repeat_id']);rr=[s for _,s in members];r=rr[0]
        require([s['repeat_id'] for s in rr]==list(range(5)),'SUMMARY_REPEAT_SET')
        vals=[s['value'] for s in rr if s['status']=='VALUE'];eligible=[s['value'] for s in rr if s['status']=='VALUE' and s['summary_eligible']]
        def stats(v):return dict(n=len(v),mean=statistics.mean(v) if v else None,sample_sd=statistics.stdev(v) if len(v)>1 else None,sample_sd_reason=None if len(v)>1 else 'INSUFFICIENT_NUMERIC_OBSERVATIONS',median=statistics.median(v) if v else None,minimum=min(v) if v else None,maximum=max(v) if v else None)
        s={k:r[k] for k in ['campaign','arm','language','subject','method','effective_condition','view','projection_policy','policy_id','evidence_id','base_population_fingerprint','unit','metric']}
        cov=[v['coverage'] for v in rr if v['coverage'] is not None];masks={v['population_fingerprint'] for v in rr}
        s.update(summary_id=stable(list(key)),planned_repeats=5,n_defined=len(vals),n_summary_eligible=len(eligible),**{k:v for k,v in stats(vals).items() if k!='n'},eligible_statistics=stats(eligible),
            statistic_rule='ALL_DEFINED_DISPLAY_VALUES_MEDIAN_OBSERVED_MIN_MAX',partial_marker=any(v['scope_status']=='PARTIAL' and v['status']=='VALUE' for v in rr),full_count=sum(v['status']=='VALUE' and v['scope_status']=='FULL' for v in rr),partial_count=sum(v['status']=='VALUE' and v['scope_status']=='PARTIAL' for v in rr),other_count=sum(v['status']!='VALUE' for v in rr),population_status='VARIABLE_SCORED_POPULATION' if len(masks)>1 else 'FIXED_SCORED_POPULATION',coverage_min=min(cov) if cov else None,coverage_median=statistics.median(cov) if cov else None,coverage_max=max(cov) if cov else None,K_by_repeat=[v['K'] for v in rr],U_by_repeat=[v['U'] for v in rr],F_by_repeat=[v['F'] for v in rr],
            repeats=[dict(repeat_id=a['repeat_id'],logical_id=a['logical_id'],main_result_id=a['result_id'],main_status=a['status'],main_reason=a['reason_code'],display_result_id=v['result_id'],value=v['value'],status=v['status'],reason=v['reason_code'],scope=v['scope_status'],summary_eligible=v['summary_eligible'],eligibility_reasons=v['eligibility_reasons'],context_id=v['context_id']) for a,v in members],exclusions=[dict(repeat_id=v['repeat_id'],status=v['status'],reason=v['reason_code']) for v in rr if v['status']!='VALUE'],eligible_exclusions=[dict(repeat_id=v['repeat_id'],reasons=v['eligibility_reasons']) for v in rr if not v['summary_eligible']])
        result.append(s)
    result.sort(key=lambda s:(['PetClinicC0','Core20','NativeJava6'].index(s['arm']),s['language'],s['subject'],ORDER.index(s['view']),COLS.index(s['metric'])))
    return result

