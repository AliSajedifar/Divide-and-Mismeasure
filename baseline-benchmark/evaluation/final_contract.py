"""BL-F01 active measurement boundary. Historical profiles remain inactive."""
from collections import Counter
from .final_vendor.contracts import outcome, stable, InputError, require
from .final_vendor.source_entity import hard_measure, size_metrics, lift_named, POLICY
from .final_vendor.publication_metrics import publication_structural, chm_e, complete_signature
from .final_vendor.metrics.cohesion import cohesion
from .final_vendor.report_repair import unknown_support
from .final_vendor.fractional_overlap import validate_graph

SLOTS = ['SM', 'Static ICP', 'IFN', 'NED-5-20', 'NED-R', 'CHD', 'CHM-E']
KEYS = ['SM', 'Static_ICP', 'IFN', 'NED_5_20', 'NED_R', 'CHD', 'CHM_E']
IDS = dict(zip(KEYS, ['SM_density_ordered_v1', 'ICP_static_logplus1_zero_observed_v1',
    'IFN_entity_provider_v1', 'NED_entity_5_20_v1', 'NED_relative_entity_mass_eps0p5_v1',
    'CHD_service_v1', 'CHM_evidence_nonmatching_unknown_v1']))
CONFIG = dict(schema='baseline-final-seven-metrics-v1', composition=POLICY,
    preserved_base='mono2micro_static_candidate_v1.3', columns=SLOTS, metric_ids=IDS,
    operation_scope='source_named_declared_v1', tokenizer='monoembed_simple_name_case_preserving_v1',
    reference_metrics_enabled=False, ai_agreement_enabled=False, graph_selection='BOUND_SOURCE_GRAPH',
    signatures='BOUND_NATIVE_OPERATION_FACTS', selection='EXPLICIT_PREPARED_INPUT')

def dispatch(membership, evidence):
    """Call accepted kernels; failures stay local to their evidence dependency."""
    active = sorted(set(membership.values()))
    require(set(membership) == set(evidence['population_ids']), 'INCOMPLETE_BASELINE_PARTITION')
    ops, graph = evidence['operations'], evidence['graph']
    # Identity is shared by every metric and must never be hidden by lift_named.
    for oid, op in ops.items():
        require(op.get('id') == oid, 'OPERATION_ID_MISMATCH', oid)
        require(op.get('owner_id') in membership, 'UNKNOWN_OPERATION_OWNER', oid)
    named = lift_named(ops, membership)
    sizes = Counter(membership.values())
    inventory_missing = sorted(u for u in membership if evidence['inventories'][u]['state'] != 'complete')
    operation_inventory_missing = sorted(o for o, op in ops.items() if op.get('inventory_known') is not True)
    inventory_available = not inventory_missing and not operation_inventory_missing
    inventory_supported = inventory_available and not any(op.get('inventory_error') for op in ops.values())
    graph_ready = graph is not None and all(graph.get(k) is True for k in ('available', 'complete', 'valid'))
    graph_failure = None
    if graph_ready:
        # Catch only graph validation, before entering the combined hard kernel.
        try:
            validate_graph(graph, set(membership))
        except InputError as exc:
            graph_failure = {m: outcome(exc.status, exc.reason, support={'detail': exc.detail})
                             for m in ('SM', 'ICP', 'IFN')}
    # Retain the exact successful kernel and its blocks/provider support.
    if inventory_available and graph_ready and graph_failure is None:
        results = hard_measure(ops, membership, graph, named)
    else:
        g = graph_failure if graph_failure is not None else publication_structural(membership, graph, set(membership))
        results = {'SM': g['SM'], 'Static_ICP': g['ICP'], 'IFN': g['IFN'],
                   **size_metrics([sizes[s] for s in active])}
        for metric in ('CHD', 'CHM_E'):
            if not inventory_available:
                results[metric] = outcome('UNAVAILABLE', 'OPERATION_INVENTORY_NOT_AVAILABLE',
                    support={'unknown_inventory_ids': inventory_missing,
                             'unknown_operation_inventory_ids': operation_inventory_missing})
            else:
                results[metric] = cohesion(ops, named, active) if metric == 'CHD' else chm_e(ops, named, active)
    # chm_e already validates every operation's signature. Do not repeat that
    # validation after it returned a local failure, or fabricate U from a subset.
    signature = unknown_support(ops) if results['CHM_E']['status'] == 'VALUE' else {
        'unknown_signature_fraction': None, 'signature_completion_path_fraction': None}
    for metric, r in results.items():
        r['metric_id'] = IDS[metric]
        r.setdefault('evidence_flags', [])
        r['support'].update(K=len(active), size_vector=[sizes[s] for s in active],
                            unit_population_count=len(membership))
        if metric in ('CHD', 'CHM_E'):
            counts = Counter(named.values())
            f = sum(counts[s] < 2 for s in active) / len(active) if active and inventory_supported else None
            r['support'].update(unique_scored_operation_count=len(ops) if inventory_supported else None,
                operation_membership_count=len(named) if inventory_supported else None,
                fallback_service_fraction=f, fallback_additive_share=f/r['value'] if r['value'] and f is not None else None,
                service_pair_counts={s:counts[s]*(counts[s]-1)//2 for s in active} if inventory_supported else None)
            if not inventory_supported:
                r['support'].update(observed_operation_count=len(ops), observed_operation_membership_count=len(named),
                                    observed_service_operation_counts={s:counts[s] for s in active})
        if metric == 'CHM_E': r['support'].update(signature)
    return {m:results[m] for m in KEYS}
