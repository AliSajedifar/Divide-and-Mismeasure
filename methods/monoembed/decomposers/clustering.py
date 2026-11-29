import warnings
from typing import Optional, List, Dict, Type

import numpy as np
from sklearn.cluster import KMeans, DBSCAN, OPTICS, MeanShift, AgglomerativeClustering, HDBSCAN, AffinityPropagation
from sklearn.base import ClusterMixin
from sklearn.preprocessing import scale

from decomposers import Decomposer
from utils import Granularity


class ClusteringDecomposer(Decomposer):
    ALGORITHMS: Dict[str, Type[ClusterMixin]] = {
        "kmeans": KMeans,
        "dbscan": DBSCAN,
        "optics": OPTICS,
        "mean-shift": MeanShift,
        "hierarchical": AgglomerativeClustering,
        "hdbscan": HDBSCAN,
        "affinity": AffinityPropagation
    }

    def __init__(self, algorithm: str = "kmeans", granularity: Granularity = Granularity.METHOD,
                 encoder_or_path=None, scaling: bool = False, **hyperparameters):
        if algorithm not in self.ALGORITHMS:
            raise ValueError(f"you must choose one of {self.ALGORITHMS.keys()}")
        self.algorithm = algorithm
        self.algorithm_class = self.ALGORITHMS[algorithm]
        self.hyperparameters = hyperparameters
        self.scaling = scaling
        super().__init__(algorithm, granularity, encoder_or_path)

    def cluster(self, embeddings: np.ndarray, names: Optional[List[str]] = None, *args, **kwargs) -> List[int]:
        if self.scaling:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                embeddings = scale(embeddings, axis=0)
        hyperparams = self.hyperparameters | kwargs
        if "n_clusters" in hyperparams:
            if self.algorithm not in ["kmeans", "hierarchical"]:
                hyperparams.pop("n_clusters")
        alg_instance = self.algorithm_class(**hyperparams)
        clusters: np.ndarray = alg_instance.fit_predict(embeddings)
        if names is not None:
            assert len(names) == len(clusters)
        return clusters.tolist()
