def allocate(n, capacities, seed):
    import numpy as np
    if sum(capacities) != n or any(type(c) is not int or c <= 0 for c in capacities):
        raise ValueError('Capacities must be positive and sum to n')
    permutation = np.random.Generator(np.random.PCG64(seed)).permutation(n)
    labels = [None] * n
    offset = 0
    for label, count in enumerate(capacities):
        for index in permutation[offset:offset + count]:
            labels[int(index)] = label
        offset += count
    return labels, {'capacities': capacities, 'generator': 'numpy.PCG64', 'order': 'canonical_entity_id'}


def balanced(n, k):
    q, r = divmod(n, k)
    return [q + (i < r) for i in range(k)]
