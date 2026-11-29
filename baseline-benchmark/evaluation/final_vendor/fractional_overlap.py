# Exact function extraction; see SOURCE_PROVENANCE.json.
from .contracts import require

def validate_graph(graph, population):
    require(graph and graph.get('available') is True, 'CALL_GRAPH_NOT_AVAILABLE', status='UNAVAILABLE')
    require(graph.get('valid') is True, 'INVALID_CALL_GRAPH')
    require(graph.get('complete') is True, 'DECLARED_CALL_SCOPE_INCOMPLETE', status='UNAVAILABLE')
    require(graph.get('count_mode')=='CALLSITE_TARGET_ENTITY', 'UNSUPPORTED_COUNT_MODE')
    require(isinstance(graph.get('positive_pairs'),list), 'INVALID_GRAPH_PAIRS')
    seen=set()
    for a,b,n in graph['positive_pairs']:
        require(a in population and b in population,'INVALID_CALLABLE_ENDPOINT')
        require(type(n) is int and n>0,'INVALID_CALL_COUNT')
        require((a,b) not in seen,'DUPLICATE_AGGREGATE_PAIR');seen.add((a,b))
