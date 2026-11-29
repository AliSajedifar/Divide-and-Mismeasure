"""Metric-local annotations. Values and historical states are never edited."""
from .contracts import stable, require

SIGNATURE='CONSERVATIVE_NONMATCHING_UNKNOWN_SIGNATURE_EVIDENCE'
DEGENERATE='DEGENERATE_SERVICE_CONTRIBUTIONS'
ORDER=['MSExtractor','HierDec','Mo2oM-Hard','Mo2oM-Overlap','RLDec','MAGNET-Method','MAGNET-Source','Data-Centric','MonoEmbed']
COLS=['SM','Static_ICP','IFN','NED_5_20','NED_R','CHD','CHM_E']

def flags(metric, original):
    return [f for f in (original or []) if (f!=SIGNATURE or metric=='CHM_E') and
            (f!=DEGENERATE or metric in ('CHD','CHM_E'))]

def annotation(record, support, *, is_method=False, is_cover=False):
    metric=record['metric']; row=record.get('support',{}).get('row_support',{})
    s=dict(support); s.pop('row_support',None)
    numeric=record['status']=='VALUE'; full=record['scope_status']=='FULL'
    actual_full=record.get('U_assigned')==record.get('U_base')
    # A full-view unavailable obligation can retain FULL; a number cannot hide omissions.
    require(not(numeric and full and not actual_full), 'PARTIAL_MISLABELLED_FULL')
    reasons=[]
    if not numeric: reasons.append('NON_NUMERIC_STATE')
    if not full: reasons.append('ASSIGNED_ONLY_OR_PARTIAL_COVER')
    if record.get('record_role')=='ASSIGNED_ONLY_DIAGNOSTIC': reasons.append('DIAGNOSTIC_ONLY')
    k=s.get('K',row.get('K'))
    if k==1: reasons.append('SINGLE_SERVICE_DESCRIPTIVE_BASELINE')
    if metric in ('CHD','CHM_E'):
        if metric=='CHD':s.setdefault('nonempty_lexical_pair_count',s.get('lexical_pair_count_with_nonempty_union',0))
        if k and 'services_with_zero_operations' in s and 'services_with_one_operation' in s:
            s.setdefault('fallback_service_fraction',(s['services_with_zero_operations']+s['services_with_one_operation'])/k)
        if not s.get('operation_pair_count',0): reasons.append('NO_OPERATION_PAIR_SUPPORT')
        if metric=='CHD' and not s.get('nonempty_lexical_pair_count',0): reasons.append('NO_LEXICAL_PAIR_SUPPORT')
        f=s.get('fallback_service_fraction')
        if f is not None:
            s['additive_fallback_contribution']=f
            s['fallback_share_of_scalar']=f/record['value'] if numeric and record['value'] else None
            s['fallback_share_reason']=None if numeric and record['value'] else 'UNDEFINED_AT_ZERO_OR_NONNUMERIC_SCALAR'
    allowed=not reasons
    group=dict(unit=record.get('unit'),view='METHOD' if is_method else 'COVER' if is_cover else 'SOURCE_HARD',
               scope=record['scope_status'],policy=record['policy_id'],graph=record['graph_fingerprint'],
               source=record['source_snapshot_id'],operation=record['operation_fingerprint'],metric=metric,
               scored_population=record.get('population_fingerprint'),declared_count=record.get('U_base'),assigned_count=record.get('U_assigned'))
    return dict(result_id=record['result_id'],parent_result_fingerprint=record['result_fingerprint'],
        metadata_schema='metric-local-support-v29',evidence_flags=flags(metric,record.get('evidence_flags')),
        metric_support=s,main_table_eligible=allowed,summary_eligible=allowed,all_rows_visible=True,
        comparability_group=stable(group),comparison_dimensions=group,eligibility_reasons=reasons,
        interpretation='Descriptive value under the stated evidence and unit; eligibility is not completeness of runtime calls or recovered semantics.')

def display_cell(record, annotation):
    prefix='p:' if record['scope_status']=='PARTIAL' and record['status']=='VALUE' else ''
    return dict(text=prefix+(format(record['value'],'.6g') if record['status']=='VALUE' else record['status']),
        coverage=f"{record['U_assigned']}/{record['U_base']}",
        denominator='assigned-only scored population' if prefix else 'declared scored population',
        support=annotation['metric_support'],summary_eligible=annotation['summary_eligible'])
