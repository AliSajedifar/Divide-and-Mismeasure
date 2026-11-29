from abc import ABC, abstractmethod
from typing import Optional, Dict, List, Tuple
import os
import logging

import numpy as np

from utils import Granularity, load_embeddings


class Decomposer(ABC):
    def __init__(self, name: str, granularity: Granularity = Granularity.METHOD,
                 encoder_or_path = None):
        self.name = name
        self.granularity = granularity
        if encoder_or_path is None:
            self.encoder = None
            self.embeddings_path: Optional[str] = None
        else:
            self.encoder = None
            self.embeddings_path: Optional[str] = encoder_or_path
        self.logger = logging.getLogger(self.__class__.__name__)
        self.requires_training = False

    def decompose(self, app: str, encoder_or_path=None,
                  *args, **kwargs) -> Dict[str, int]:
        if encoder_or_path is None:
            embeddings_path = self.embeddings_path
        else:
            embeddings_path = encoder_or_path
        return self.decompose_from_embeddings(app, embeddings_path, *args, **kwargs)

    def decompose_from_embeddings(self, app: str, embeddings_path: Optional[str] = None,
                                  *args, **kwargs) -> Dict[str, int]:
        embeddings_path = embeddings_path if embeddings_path is not None else self.embeddings_path
        if embeddings_path is None or not os.path.exists(embeddings_path):
            raise FileNotFoundError("Embeddings files not found!")
        embeddings, names = self.load_embeddings(app, embeddings_path)
        clusters = self.cluster(embeddings, names, *args, **kwargs)
        decomposition = {n: c for n, c in zip(names, clusters)}
        return decomposition

    def load_embeddings(self, app: str, embeddings_path: Optional[str] = None) -> Tuple[np.ndarray, List[str]]:
        embeddings_path = embeddings_path if embeddings_path is not None else self.embeddings_path
        self.logger.debug(f"Loading embeddings from {embeddings_path}")
        return load_embeddings(app, embeddings_path)

    @abstractmethod
    def cluster(self, embeddings: np.ndarray, names: Optional[List[str]] = None, *args, **kwargs) -> List[int]:
        raise NotImplementedError()