"""Additive publication conditions; historical profile kernels stay unchanged."""
from collections import Counter
from copy import deepcopy

from .contracts import InputError, outcome, require, stable
from .metrics.cohesion import cohesion
from .metrics.structural import structural

PROFILE = 'mono2micro_publication_operation_core_v1'
STAGE = 'non_rldec_freeze_v1'
ICP_ID = 'ICP_static_logplus1_zero_observed_v1'
CHM_ID = 'CHM_evidence_nonmatching_unknown_v1'


def publication_structural(membership, graph, population):
    """Zero is allowed only after the frozen graph contract has been validated."""
    try:
        require(graph is not None and graph.get('available') is True,
                'CALL_GRAPH_NOT_AVAILABLE', status='UNAVAILABLE')
        require(graph.get('complete') is True, 'DECLARED_CALL_SCOPE_INCOMPLETE', status='UNAVAILABLE')
        require(graph.get('valid') is True, 'INVALID_CALL_GRAPH')
        require(set(membership) == set(population), 'INCOMPLETE_CALLABLE_ASSIGNMENT')
        require(isinstance(graph.get('positive_pairs'), list), 'INVALID_GRAPH_PAIRS')
        # Validate even self edges: a bad endpoint/count cannot be hidden by scope filtering.
        result = structural(dict(sorted(membership.items())), sorted(graph['positive_pairs']), graph['count_mode'])
        icp = result['ICP']
        if icp['reason_code'] == 'ZERO_INCLUDED_WEIGHT':
            icp.update(status='VALUE', reason_code=None, value=0.0, raw_value=0.0,
                       evidence_flags=['ZERO_OBSERVED_CALL_WEIGHT_CONVENTION'])
        for row in result.values():
            row['support'].update(graph_available=True, declared_scope_complete=True,
                                  valid_included_endpoints=True, population_count=len(population))
        result['ICP']['metric_id'] = ICP_ID
        return result
    except InputError as exc:
        return {f: outcome(exc.status, exc.reason, support={'detail': exc.detail}) for f in ('SM', 'ICP', 'IFN')}


def unknown_token(operation_id, kind, position=None):
    # Typed tuples cannot collide with explicit string atoms, including literal
    # strings that happen to look like a serialization of an unknown token.
    return ('CHM_E_UNKNOWN_V1', operation_id, kind, position)


def complete_signature(op):
    """Evidence completion only. None means unknown structure, [] known empty."""
    require(op.get('inventory_known') is True, 'OPERATION_INVENTORY_NOT_AVAILABLE', status='UNAVAILABLE')
    require(not op.get('inventory_error') and not op.get('signature_error'), 'INVALID_SIGNATURE_EVIDENCE')
    counts = Counter({k: 0 for k in ('unknown_input_signature_count', 'unknown_parameter_type_count',
        'unknown_return_signature_count', 'unknown_return_type_count', 'known_empty_input_count',
        'known_empty_output_count', 'explicit_signature_operation_count', 'completed_signature_operation_count')})
    if op.get('signature_known') is True:
        require(all(isinstance(op.get(k), list) and all(isinstance(a, str) and a.strip() for a in op[k])
                    for k in ('input_atoms', 'output_atoms')), 'INVALID_SIGNATURE_ATOMS')
        inputs, outputs = set(op['input_atoms']), set(op['output_atoms'])
        counts['explicit_signature_operation_count'] = 1
    else:
        facts = op.get('signature_evidence', {})
        inputs, outputs = set(facts.get('explicit_input_atoms', [])), set(facts.get('explicit_output_atoms', []))
        require(all(isinstance(a, str) and a.strip() for a in inputs | outputs), 'INVALID_SIGNATURE_ATOMS')
        parameters, returns = facts.get('parameters'), facts.get('returns')
        if parameters is None:
            inputs.add(unknown_token(op['id'], 'UNKNOWN_INPUT_SIGNATURE'))
            counts['unknown_input_signature_count'] += 1
        else:
            require(isinstance(parameters, list), 'INVALID_PARAMETER_STRUCTURE')
            for position, parameter in enumerate(parameters):
                require(isinstance(parameter, dict), 'INVALID_PARAMETER_FACT')
                name, typ = parameter.get('name'), parameter.get('type')
                if name is not None:
                    require(isinstance(name, str) and bool(name.strip()), 'INVALID_EXPLICIT_PARAMETER_NAME')
                    inputs.add(name)
                if typ is None:
                    inputs.add(unknown_token(op['id'], 'UNKNOWN_PARAMETER_TYPE', position))
                    counts['unknown_parameter_type_count'] += 1
                else:
                    require(isinstance(typ, str) and bool(typ.strip()), 'INVALID_EXPLICIT_TYPE')
                    inputs.add(typ)
        if returns is None:
            outputs.add(unknown_token(op['id'], 'UNKNOWN_RETURN_SIGNATURE'))
            counts['unknown_return_signature_count'] += 1
        else:
            require(isinstance(returns, list), 'INVALID_RETURN_STRUCTURE')
            for position, typ in enumerate(returns):
                if typ is None:
                    outputs.add(unknown_token(op['id'], 'UNKNOWN_RETURN_TYPE', position))
                    counts['unknown_return_type_count'] += 1
                else:
                    require(isinstance(typ, str) and bool(typ.strip()), 'INVALID_EXPLICIT_TYPE')
                    outputs.add(typ)
        counts['completed_signature_operation_count'] = 1
    counts['known_empty_input_count'] = int(not inputs)
    counts['known_empty_output_count'] = int(not outputs)
    # Normalization through the completion path is distinct from missing evidence.
    counts['signature_completion_path_operation_count'] = counts['completed_signature_operation_count']
    counts['actual_unknown_operation_count'] = int(any(counts[k] for k in (
        'unknown_input_signature_count', 'unknown_parameter_type_count',
        'unknown_return_signature_count', 'unknown_return_type_count')))
    counts['normalized_explicit_signature_operation_count'] = 1 - counts['actual_unknown_operation_count']
    return inputs, outputs, dict(counts)


def signature_serialization(inputs, outputs):
    def atoms(values):
        return sorted([{'explicit': a} if isinstance(a, str) else {'unknown': list(a)} for a in values], key=stable)
    return {'inputs': atoms(inputs), 'outputs': atoms(outputs)}


def chm_e(operations, membership, active):
    completed = {}; totals = Counter(); evidence = {}; unknown_ids = []
    try:
        for oid in sorted(membership):
            op = operations[oid]
            inputs, outputs, counts = complete_signature(op)
            totals.update(counts)
            if counts['actual_unknown_operation_count']: unknown_ids.append(oid)
            completed[oid] = dict(op, signature_known=True, input_atoms=list(inputs), output_atoms=list(outputs))
            evidence[oid] = signature_serialization(inputs, outputs)
        # Exactly the historical pairwise Jaccard and service-macro kernel.
        result = cohesion(completed, dict(sorted(membership.items())), sorted(active), True)
        sizes = Counter(membership.values())
        result['support'].update(totals)
        result['support'].update(service_sizes={s: sizes[s] for s in sorted(active)},
            service_pair_counts={s: sizes[s]*(sizes[s]-1)//2 for s in sorted(active)},
            signature_coverage_count=len(completed), named_population_count=len(operations),
            unknown_operation_count=len(unknown_ids), signature_evidence_fingerprint=stable(evidence),
            interpretation='CONSERVATIVE_EVIDENCE_COMPLETION_NOT_RECOVERED_SEMANTIC_TYPES')
        result['metric_id'] = CHM_ID
        if unknown_ids: result['evidence_flags'] = sorted(set(result.get('evidence_flags', []) + ['CONSERVATIVE_NONMATCHING_UNKNOWN_SIGNATURE_EVIDENCE']))
        return result
    except InputError as exc:
        return outcome(exc.status, exc.reason, support={'detail': exc.detail})
