from typing import Optional, Tuple, List, Union
import os
import json
import logging

import torch
import numpy as np
import pandas as pd
from llm2vec import LLM2Vec

from utils import Granularity
from user_config import EXPERIMENTS_PATH, EMBEDDINGS_FILENAME


class FineTunedLLM2VecModel:
    FT_INSTRUCTION = "Given the source code, retrieve the bounded contexts; "

    def __init__(self, version: str = "340K",
                 granularity: Granularity = Granularity.METHOD,
                 device: Optional[str] = None, batch_size: int = 64,
                 path: Optional[str] = None, pooling_mode: str = "mean", max_seq_length: int = 512,
                 attn_implementation: Optional[str] = None):
        self.base_model = "meta-llama/Meta-Llama-3-8B-Instruct"
        self.mntp_peft = "McGill-NLP/LLM2Vec-Meta-Llama-3-8B-Instruct-mntp"
        self.model_name = "ME-llm2vec"
        self.logger = logging.getLogger(type(self).__name__)
        self.path = path if path else os.path.join(EXPERIMENTS_PATH, "data", "embeddings", "finetuned")
        self.version_id = version
        self.batch_size = batch_size
        self.pooling_mode = pooling_mode
        self.max_length = max_seq_length
        self.attn_implementation = attn_implementation
        self.device = device
        self.model = None
        self.granularity = granularity
        self.instruction = self.FT_INSTRUCTION

    def load_model(self):
        self.logger.debug("Loading model")
        # Load base model
        peft_path = os.path.join(EXPERIMENTS_PATH, "models", self.model_name, self.version_id)
        self.model = LLM2Vec.from_pretrained(
            self.mntp_peft,
            peft_model_name_or_path=peft_path,
            device_map=self.device,
            torch_dtype=torch.bfloat16,
            max_length=self.max_length,
            pooling_mode=self.pooling_mode
        )
        self.logger.debug(f"Model loaded in {self.device}")

    def get_default_data_path(self, app: str, granularity: Granularity = Granularity.CLASS) -> str:
        data_path = os.path.join(self.path, self.model_name, self.version_id, app, EMBEDDINGS_FILENAME)
        return data_path

    def generate_embeddings(self, repo_path: str, app: str, granularity: Granularity = Granularity.CLASS,
                            save: bool = True, path: Optional[str] = None) -> Tuple[np.ndarray, List[str]]:
        code_samples, names = self.load_sources(repo_path, app, granularity)
        if self.model is None:
            self.load_model()
        self.logger.debug(f"Generating embeddings")
        dataset = self.add_instruction(code_samples)
        embeddings = self.model.encode(dataset, self.batch_size, convert_to_numpy=True)
        if save:
            self.save_embeddings(embeddings, names, app, granularity, path)
        return embeddings, names

    def add_instruction(self, code: Union[List[str], str]):
        if isinstance(code, list):
            return [[self.instruction, sample, 0] for sample in code]
        else:
            return [self.instruction, code, 0]

    def save_embeddings(self, embeddings: np.ndarray, names: List[str], app: str,
                        granularity: Granularity = Granularity.METHOD, path: Optional[str] = None) -> str:
        data_path = path if path else self.get_default_data_path(app, granularity)
        self.logger.debug(f"Saving embeddings in {data_path}")
        df = pd.DataFrame(data=embeddings, index=names, columns=[f"f{i}" for i in range(embeddings.shape[1])])
        os.makedirs(os.path.dirname(data_path), exist_ok=True)
        df.to_parquet(data_path)
        return data_path

    def load_sources(self, repo_path: str, app: str, granularity: Granularity = Granularity.METHOD) -> Tuple[List[str], List[str]]:
        self.logger.debug(f"Loading source code")
        sources_file = "typeData.json" if granularity == Granularity.CLASS else "methodData.json"
        data_path = os.path.join(repo_path, app)
        with open(os.path.join(data_path, sources_file), "r") as f:
            elements = json.load(f)
        names = [f"{app}.{e['serviceName']}.{e['fullName']}" for e in elements]
        code_samples = [s["content"] for s in elements]
        return code_samples, names


