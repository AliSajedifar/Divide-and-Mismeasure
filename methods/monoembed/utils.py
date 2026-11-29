import enum
import os
from typing import List, Tuple

import numpy as np
import pandas as pd
from user_config import EMBEDDINGS_FILENAME


@enum.unique
class Granularity(enum.Enum):
    CLASS = 0
    METHOD = 1


def load_embeddings(app: str, embeddings_path: str) -> Tuple[np.ndarray, List[str]]:
    embeddings_path = os.path.join(embeddings_path, app, EMBEDDINGS_FILENAME)
    if embeddings_path is None or not os.path.exists(embeddings_path):
        raise FileNotFoundError(f"Embeddings files not found: {embeddings_path}!")
    embeddings = pd.read_parquet(embeddings_path)
    names = embeddings.index.tolist()
    return embeddings.values, names