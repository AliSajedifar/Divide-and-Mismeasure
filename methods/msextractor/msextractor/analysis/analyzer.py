from typing import Union, List

import numpy as np


class StrAnalyzer:
    def __init__(self, granularity: str = "class", is_distributed: bool = False):
        assert granularity in ["class", "method"]
        self.sim_str: Union[np.ndarray, None] = None
        self.granularity = granularity
        self.is_distributed = is_distributed

    def get_matrix(self):
        return self.sim_str

    def build_sim_matrix(self):
        """Average incoming-call shares over the directions with observed calls."""
        calls = np.asarray(self.get_calls(), dtype=np.float64)
        if calls.ndim != 2 or calls.shape[0] != calls.shape[1] or not np.isfinite(calls).all() or (calls < 0).any():
            raise ValueError("Expected a square matrix of finite nonnegative call counts")
        incoming = calls.sum(axis=0)
        supported = (incoming > 0).astype(int)
        shares = np.divide(calls, incoming, out=np.zeros_like(calls), where=incoming > 0)
        directions = supported[:, None] + supported
        # Without incoming calls on either endpoint the structural contribution is zero.
        self.sim_str = np.divide(shares + shares.T, directions, out=np.zeros_like(calls), where=directions > 0)

    def get_classes(self) -> Union[np.ndarray, List[str]]:
        raise NotImplementedError()

    def get_methods(self) -> Union[np.ndarray, List[str]]:
        raise NotImplementedError()

    def get_public_classes(self) -> np.ndarray:
        raise NotImplementedError()

    def get_public_methods(self) -> np.ndarray:
        raise NotImplementedError()

    def get_calls(self) -> np.ndarray:
        raise NotImplementedError()

    def get_names(self) -> Union[np.ndarray, List[str]]:
        return self.get_methods() if self.granularity == "method" else self.get_classes()

    def get_public_atoms(self) -> Union[np.ndarray, List[str]]:
        return self.get_public_methods() if self.granularity == "method" else self.get_public_classes()


class SemAnalyzer:
    def __init__(self, granularity: str = "class", is_distributed: bool = False):
        assert granularity in ["class", "method"]
        self.sim_sem: Union[np.ndarray, None] = None
        self.granularity = granularity
        self.is_distributed = is_distributed

    def get_matrix(self):
        return self.sim_sem

    def get_classes(self) -> Union[np.ndarray, List[str]]:
        raise NotImplementedError()

    def get_methods(self) -> Union[np.ndarray, List[str]]:
        raise NotImplementedError()

    def get_names(self) -> Union[np.ndarray, List[str]]:
        return self.get_methods() if self.granularity == "method" else self.get_classes()
