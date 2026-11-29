def graph_edges(data):
    ids = [e['id'] for e in data['entities']]
    indices = {u: i for i, u in enumerate(ids)}
    directed = {(indices[e['source_id']], indices[e['target_id']]) for e in data['calls']['edges'] if e['source_id'] != e['target_id'] and e['site_count'] > 0}
    weights = {}
    for a, b in directed:
        key = tuple(sorted((a, b)))
        weights[key] = weights.get(key, 0) + 1
    return weights


def run(data, seed):
    import igraph as ig
    import leidenalg
    weights = graph_edges(data)
    n = len(data['entities'])
    active = sorted({v for edge in weights for v in edge})
    if not active:
        return list(range(n)), {'n_isolates': n, 'n_undirected_edges': 0, 'modularity': None, 'degenerate': True}
    remap = {v: i for i, v in enumerate(active)}
    ordered = sorted(weights)
    graph = ig.Graph(n=len(active), edges=[(remap[a], remap[b]) for a, b in ordered], directed=False)
    part = leidenalg.find_partition(graph, leidenalg.ModularityVertexPartition, initial_membership=list(range(len(active))), weights=[weights[e] for e in ordered], n_iterations=-1, max_comm_size=0, seed=seed)
    labels = [None] * n
    for i, native in enumerate(active):
        labels[native] = int(part.membership[i])
    next_label = max(part.membership) + 1
    for i in range(n):
        if labels[i] is None:
            labels[i] = next_label
            next_label += 1
    return labels, {'n_isolates': n - len(active), 'n_undirected_edges': len(weights), 'modularity': float(part.quality())}
