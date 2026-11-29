"""Strict report selection and additive actual-unknown support, no scalar changes."""
from collections import Counter
from copy import deepcopy
from .contracts import require,stable
from .metadata_repair import display_cell,SIGNATURE
from .publication_metrics import complete_signature

def unknown_support(operations):
    totals=Counter()
    for op in operations.values():totals.update(complete_signature(op)[2])
    count=len(operations);unknown=totals['actual_unknown_operation_count']
    return dict(totals,unknown_operation_count=unknown,signature_coverage_count=count,
        unique_scored_operation_count=count,unknown_signature_fraction=unknown/count if count else None,
        signature_completion_path_fraction=totals['signature_completion_path_operation_count']/count if count else None)

def apply_support(record,overlay):
    """Keep canonical scalar identity; separately name the metadata successor."""
    result=deepcopy(record)
    if record['result_id'] not in overlay:return result
    patch=overlay[record['result_id']]
    require(patch['parent_result_fingerprint']==record['result_fingerprint'],'SUPPORT_PARENT_MISMATCH')
    require(patch['value']==record['value'] and patch['status']==record['status'],'SUPPORT_SCALAR_CHANGE')
    result['support'].update(patch['support_delta'])
    flags=[f for f in result.get('evidence_flags',[]) if f!=SIGNATURE]
    if patch['support_delta']['unknown_operation_count']:flags.append(SIGNATURE)
    result['evidence_flags']=sorted(set(flags));result['support_metadata_id']=patch['metadata_id']
    if 'metadata' in result:
        result['metadata']['metric_support'].update(patch['support_delta'])
        result['metadata']['evidence_flags']=result['evidence_flags']
    return result

def select_display(row,metric,canonical,overlay=None):
    primary=canonical[row[metric+'_result_id']];selected=primary
    require(primary['metric']==metric and primary['row_id']==row['row_id'],'PRIMARY_DISPLAY_BINDING_MISMATCH')
    eligible=row['display']=='MAGNET-Source' or (row.get('cohort')=='NativeJava6' and primary.get('arm')=='NativeJava6')
    if eligible and primary['status']=='UNAVAILABLE' and primary.get('reason_code')=='INCOMPLETE_SOURCE_ASSIGNMENT':
        key=row.get(metric+'_partial_result_id')
        require(bool(key) and key in canonical,'MISSING_ASSIGNED_DIAGNOSTIC')
        diagnostic=canonical[key]
        for field in ['row_id','metric','native_output_sha256','source_snapshot_id','unit','policy_id','U_base','U_assigned',
                      'selected_attempt_id','execution_identity','candidate_id','view','master_seed','attempt_id']:
            require(primary.get(field)==diagnostic.get(field),'CROSS_PARENT_DISPLAY_DIAGNOSTIC',field)
        require((diagnostic['status']=='VALUE' or row.get('cohort')=='NativeJava6' and diagnostic['status']=='UNDEFINED') and diagnostic['scope_status']=='PARTIAL' and
                diagnostic['record_role']=='ASSIGNED_ONLY_DIAGNOSTIC' and diagnostic['U_assigned']<diagnostic['U_base'],
                'INVALID_ASSIGNED_DIAGNOSTIC')
        selected=diagnostic
    selected=apply_support(selected,overlay or {})
    meta=selected.get('metadata') or dict(metric_support=selected['support'],summary_eligible=False if selected['record_role']=='ASSIGNED_ONLY_DIAGNOSTIC' else None)
    cell=display_cell(selected,meta)
    marker='p:' if cell['text'].startswith('p:') else ''
    return selected,dict(cohort=row.get('cohort'),row_id=row['row_id'],metric=metric,
        primary_result_id=primary['result_id'],primary_status=primary['status'],full_obligation_status=primary['status'],
        display_result_id=selected['result_id'],display_status=selected['status'],display_value=selected['value'],
        display_scope=selected['scope_status'],U_assigned=selected['U_assigned'],U_base=selected['U_base'],marker=marker,
        summary_eligible=meta['summary_eligible'],record_role=selected['record_role'],support_metadata_id=selected.get('support_metadata_id'))
