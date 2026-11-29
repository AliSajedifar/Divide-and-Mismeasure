def fit_text(data):
    import numpy as np
    from scipy.sparse import csr_matrix
    from sklearn.feature_extraction.text import TfidfTransformer
    vocabulary = sorted({t for e in data['entities'] for t in e['lexical']['tokens']})
    if not vocabulary:
        raise ValueError('all_empty_vocabulary')
    index = {word: i for i, word in enumerate(vocabulary)}
    counts, cols, indptr = [], [], [0]
    for e in data['entities']:
        for word, count in sorted(e['lexical']['tokens'].items()):
            counts.append(count)
            cols.append(index[word])
        indptr.append(len(counts))
    matrix = csr_matrix((np.asarray(counts, dtype=np.float64), cols, indptr), shape=(len(data['entities']), len(vocabulary)), dtype=np.float64)
    transformer = TfidfTransformer(norm='l2', use_idf=True, smooth_idf=True, sublinear_tf=True)
    return transformer.fit_transform(matrix), vocabulary


def run(matrix, k, seed):
    import warnings
    from sklearn.cluster import KMeans
    with warnings.catch_warnings(record=True) as caught:
        model = KMeans(n_clusters=k, init='k-means++', n_init=10, algorithm='lloyd', max_iter=300, tol=1e-4, random_state=seed)
        labels = model.fit_predict(matrix)
    return [int(x) for x in labels], {'inertia': float(model.inertia_), 'n_iter': int(model.n_iter_), 'n_features': matrix.shape[1], 'warnings': [str(w.message) for w in caught], 'degenerate': len(set(labels)) < k}
