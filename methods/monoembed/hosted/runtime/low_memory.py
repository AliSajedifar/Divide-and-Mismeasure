"""Native PEFT module-wise MNTP merge, exact 340K attachment, and dispatch-aware LLM2Vec."""
import gc
import hashlib
import inspect
import json
from pathlib import Path
import time

import numpy as np
import psutil
import torch
from accelerate import init_empty_weights, load_checkpoint_and_dispatch
from accelerate.utils import set_module_tensor_to_device
from llm2vec import LLM2Vec
from llm2vec.models import LlamaBiModel
from peft import LoraConfig, get_peft_model
from peft.tuners.lora.layer import Linear as LoraLinear
from safetensors import safe_open
from safetensors.torch import save_file
from transformers import AutoConfig, AutoTokenizer


def sha(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def save_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, default=str) + "\n", encoding="utf-8")
    temporary.replace(path)


def native_skeleton(base_path):
    config = AutoConfig.from_pretrained(base_path, local_files_only=True)
    # Match the supported native from_pretrained default with this pinned stack.
    config = LlamaBiModel._autoset_attn_implementation(config, torch_dtype=torch.bfloat16)
    config._name_or_path = "meta-llama/Meta-Llama-3-8B-Instruct"
    original_dtype = torch.get_default_dtype()
    try:
        torch.set_default_dtype(torch.bfloat16)
        with init_empty_weights():
            model = LlamaBiModel(config)
    finally:
        torch.set_default_dtype(original_dtype)
    return model


def compose_checkpoint(root, inventory, emit):
    """Stream real native layers through PEFT.merge; never allocate the full base on CPU.

    PEFT 0.11.1's automatic disk adapter rewrite materializes a whole source shard
    and its merge hook retains CPU weight maps. Here its actual Linear.merge is
    applied to one real module at a time. No custom LoRA arithmetic is used.
    The 340K adapter is retained unmerged in the final native PEFT skeleton.
    """
    base_dir = Path(next(r["path"] for r in inventory["files"] if r["model"] == "base" and r["filename"] == "config.json")).parent
    mntp_dir = Path(next(r["path"] for r in inventory["files"] if r["model"] == "mntp" and r["filename"] == "adapter_config.json")).parent
    adapter_dir = root / "data/models/ME-llm2vec/340K"
    context = json.loads((root / "pins.json").read_text())
    signature = {"algorithm": "native-peft-module-merge-v1", "base": context["base"]["revision"],
                 "mntp": context["mntp"]["revision"], "assets": [[r["filename"], r["sha256"]] for r in inventory["files"]],
                 "adapter": [[r["path"], r["sha256"]] for r in context["monoembed_340k"]["file_identities"]],
                 "merge_source_sha256": hashlib.sha256(inspect.getsource(LoraLinear.merge).encode()).hexdigest(),
                 "delta_source_sha256": hashlib.sha256(inspect.getsource(LoraLinear.get_delta_weight).encode()).hexdigest(),
                 "merge_device": "cuda:0", "base_and_adapter_load_dtype": "bfloat16", "340K_merged": False}
    signature_id = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
    cache = root / "data/derived-model-cache" / signature_id[:16]
    cache.mkdir(parents=True, exist_ok=True)
    record_path = cache / "composition.json"
    if record_path.exists():
        record = json.loads(record_path.read_text())
        assert record["signature"] == signature
    else:
        record = {"signature": signature, "signature_id": signature_id, "groups": [], "complete": False}
    if record["complete"]:
        for group in record["groups"]:
            assert sha(cache / group["filename"]) == group["sha256"]
        emit("composition_cache_reused", signature_id=signature_id)
        return cache, base_dir, mntp_dir, adapter_dir, record

    index = json.loads((base_dir / "model.safetensors.index.json").read_text())["weight_map"]
    mntp_config = LoraConfig.from_pretrained(mntp_dir, local_files_only=True)
    mntp_model = get_peft_model(native_skeleton(base_dir), mntp_config)
    targets = {name.removeprefix("base_model.model."): module
               for name, module in mntp_model.named_modules() if isinstance(module, LoraLinear)}
    assert len(targets) == 224
    mntp_path = mntp_dir / "adapter_model.safetensors"
    final_adapter_path = adapter_dir / "adapter_model.safetensors"
    final_config = LoraConfig.from_pretrained(adapter_dir, local_files_only=True)
    assert set(mntp_config.target_modules) == set(final_config.target_modules)
    assert mntp_config.bias == final_config.bias == "none"
    groups = ["embed_tokens"] + [f"layers.{i}" for i in range(32)] + ["norm"]
    with safe_open(mntp_path, framework="pt", device="cpu") as mntp, safe_open(final_adapter_path, framework="pt", device="cpu") as adapter:
        assert len(mntp.keys()) == len(adapter.keys()) == 448
        record["source_adapter_dtypes"] = {"mntp": sorted({str(mntp.get_tensor(k).dtype) for k in mntp.keys()}),
                                           "340K": sorted({str(adapter.get_tensor(k).dtype) for k in adapter.keys()})}
        completed = {g["group"]: g for g in record["groups"]}
        for group_number, group in enumerate(groups):
            if group in completed:
                assert sha(cache / completed[group]["filename"]) == completed[group]["sha256"]
                emit("composition_group_reused", group=group)
                continue
            started = time.perf_counter()
            values = {}
            merged_modules = []
            source_keys = [key for key in index if key.startswith("model." + group + ".")]
            assert source_keys
            for source_key in source_keys:
                native_key = source_key.removeprefix("model.")
                native_module = native_key.removesuffix(".weight")
                with safe_open(base_dir / index[source_key], framework="pt", device="cpu") as base_file:
                    tensor = base_file.get_tensor(source_key)
                    assert tensor.dtype == torch.bfloat16
                    if native_module in targets:
                        target = targets[native_module]
                        set_module_tensor_to_device(target.base_layer, "weight", "cuda:0", value=tensor, dtype=torch.bfloat16)
                        for side in ["A", "B"]:
                            adapter_key = f"base_model.model.{native_module}.lora_{side}.weight"
                            set_module_tensor_to_device(target, f"lora_{side}.default.weight", "cuda:0",
                                                        value=mntp.get_tensor(adapter_key), dtype=torch.bfloat16)
                        with torch.no_grad():
                            target.merge(safe_merge=False, adapter_names=["default"])
                        values[f"base_model.model.{native_module}.base_layer.weight"] = target.get_base_layer().weight.detach().cpu()
                        for weight_name in ["base_layer.weight", "lora_A.default.weight", "lora_B.default.weight"]:
                            set_module_tensor_to_device(target, weight_name, "meta")
                        merged_modules.append(native_module)
                    else:
                        values["base_model.model." + native_key] = tensor
                del tensor
            prefix = "base_model.model." + group + "."
            for key in adapter.keys():
                if key.startswith(prefix):
                    final_key = key.replace(".lora_A.weight", ".lora_A.default.weight").replace(".lora_B.weight", ".lora_B.default.weight")
                    value = adapter.get_tensor(key)
                    assert value.dtype == torch.bfloat16
                    values[final_key] = value
            filename = f"part-{group_number:02d}.safetensors"
            temporary = cache / (filename + ".tmp")
            save_file(values, str(temporary), metadata={"format": "pt"})
            temporary.replace(cache / filename)
            entry = {"group": group, "filename": filename, "keys": list(values), "sha256": sha(cache / filename),
                     "bytes": (cache / filename).stat().st_size, "native_mntp_modules_merged": merged_modules,
                     "seconds": time.perf_counter() - started}
            record["groups"].append(entry)
            save_json(record_path, record)
            emit("composition_group_complete", group=group, tensors=len(values), seconds=entry["seconds"])
            del values
            gc.collect()
    del mntp_model, targets
    gc.collect()
    torch.cuda.empty_cache()
    final_model = get_peft_model(native_skeleton(base_dir), final_config)
    weight_map = {key: group["filename"] for group in record["groups"] for key in group["keys"]}
    assert set(weight_map) == set(final_model.state_dict()), "Derived state must cover every native base/340K parameter exactly"
    assert sum(len(g["native_mntp_modules_merged"]) for g in record["groups"]) == 224
    save_json(cache / "model.safetensors.index.json", {"metadata": {}, "weight_map": weight_map})
    final_model.config.save_pretrained(cache)
    record["complete"] = True
    record["tensor_count"] = len(weight_map)
    save_json(record_path, record)
    del final_model
    return cache, base_dir, mntp_dir, adapter_dir, record


def load_dispatched(cache, base_dir, mntp_dir, adapter_dir, offload_dir, emit):
    free_gpu, total_gpu = torch.cuda.mem_get_info(0)
    free_cpu = psutil.virtual_memory().available
    gib = 1024 ** 3
    max_memory = {0: max(gib, free_gpu - 2 * gib), "cpu": max(256 * 1024 ** 2, min(2 * gib, free_cpu - 3 * gib))}
    emit("placement", free_gpu_bytes=free_gpu, total_gpu_bytes=total_gpu, free_cpu_bytes=free_cpu,
         max_memory=max_memory, offload_folder=str(offload_dir), advisory=True)
    with init_empty_weights():
        model = get_peft_model(native_skeleton(base_dir), LoraConfig.from_pretrained(adapter_dir, local_files_only=True))
    model = load_checkpoint_and_dispatch(model, str(cache), device_map="auto", max_memory=max_memory,
        no_split_module_classes=["ModifiedLlamaDecoderLayer"], offload_folder=str(offload_dir),
        offload_buffers=False, dtype=torch.bfloat16, offload_state_dict=True, force_hooks=True)
    model.config._name_or_path = "meta-llama/Meta-Llama-3-8B-Instruct"
    model.eval()
    tokenizer = AutoTokenizer.from_pretrained(mntp_dir, local_files_only=True)
    tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "left"
    config = json.loads((adapter_dir / "llm2vec_config.json").read_text())
    return model, tokenizer, config, {"hf_device_map": model.hf_device_map, "max_memory": max_memory,
        "adapter_names": list(model.peft_config), "active_adapters": model.active_adapters,
        "parameter_dtypes": sorted({str(p.dtype) for p in model.parameters()}),
        "buffer_dtypes": sorted({str(b.dtype) for b in model.buffers()}),
        "unmerged_340K_modules": sum(isinstance(m, LoraLinear) and not m.merged for m in model.modules()),
        "attention": model.config._attn_implementation, "name_or_path": model.config._name_or_path,
        "bidirectional": all(not layer.self_attn.is_causal for layer in model.get_base_model().layers)}


class DispatchedLLM2Vec(LLM2Vec):
    """Skip only whole-model device relocation for an actually hooked dispatch."""
    def configure_evidence(self, out, names, identity, emit):
        self.evidence_out, self.native_names, self.identity, self.emit = out, names, identity, emit
        self.converted, self.token_records, self.batch_records = [], [], []
        self.relocation_skips, self.processed = 0, 0
        self.row_cache = out / "rows"
        self.row_cache.mkdir(exist_ok=True)

    def to(self, *args, **kwargs):
        device, dtype, non_blocking, memory_format = torch._C._nn._parse_to(*args, **kwargs)
        dispatched = bool(getattr(self.model, "hf_device_map", None)) and hasattr(self.model, "_hf_hook")
        if dispatched and device is not None and dtype is None and memory_format is None:
            assert device.type == "cuda" and device.index in (None, 0)
            self.relocation_skips += 1
            return self
        return super().to(*args, **kwargs)

    def _convert_to_str(self, instruction, text):
        converted = super()._convert_to_str(instruction, text)
        self.converted.append(converted)
        reduced = converted.split("!@#$%^&*()", 1)[1]
        record = {"ordinal": len(self.converted) - 1, "raw_content_utf8_sha256": hashlib.sha256(text.encode()).hexdigest(),
                  "raw_tokens": len(self.tokenizer(text, add_special_tokens=False, truncation=False)["input_ids"]),
                  "reduced_tokens": len(self.tokenizer(reduced, add_special_tokens=False, truncation=False)["input_ids"]),
                  "native_word_reduction_changed_content": reduced != text}
        self.token_records.append(record)
        return converted

    def tokenize(self, texts):
        features = super().tokenize(texts)
        self.current_tokens = {"input_ids": features["input_ids"].tolist(),
                               "attention_tokens": features["attention_mask"].sum(dim=1).tolist(),
                               "pooling_tokens": features["embed_mask"].sum(dim=1).tolist()}
        return features

    def get_pooling(self, features, last_hidden_states):
        # Native pooling uses the mask and hidden states together; placement only.
        for key, value in features.items():
            if isinstance(value, torch.Tensor) and value.device != last_hidden_states.device:
                features[key] = value.to(last_hidden_states.device)
        return super().get_pooling(features, last_hidden_states)

    def _encode(self, sentences_batch, device=None, convert_to_numpy=False, multiprocessing=False):
        assert not multiprocessing and len(sentences_batch) == 1
        order = np.argsort([-self._text_length(s) for s in self.converted])
        ordinal = int(order[self.processed])
        row_path = self.row_cache / f"{ordinal:02d}.npy"
        identity_path = self.row_cache / f"{ordinal:02d}.json"
        started = time.perf_counter()
        if row_path.exists() and identity_path.exists():
            saved = json.loads(identity_path.read_text())
            assert saved["identity"] == self.identity and saved["native_key"] == self.native_names[ordinal]
            assert saved["sha256"] == sha(row_path)
            result = torch.from_numpy(np.load(row_path, allow_pickle=False))
            if "tokenization" in saved:
                self.current_tokens = saved["tokenization"]
            else:
                assert saved.get("origin") == "VERIFIED_PREDECESSOR_RAW_VECTOR"
                self.tokenize(sentences_batch)  # Tokenizer only; raw vector stays untouched.
                saved["tokenization"] = self.current_tokens
                save_json(identity_path, saved)
            reused = True
        else:
            result = super()._encode(sentences_batch, device="cuda:0", convert_to_numpy=convert_to_numpy, multiprocessing=False)
            array = result.to(torch.float32).numpy()
            assert array.shape == (1, 4096) and np.isfinite(array).all()
            temporary_row = row_path.with_suffix('.npy.tmp')
            with temporary_row.open('wb') as stream:
                np.save(stream, array, allow_pickle=False)
            temporary_row.replace(row_path)
            save_json(identity_path, {"identity": self.identity, "native_key": self.native_names[ordinal],
                "ordinal": ordinal, "sha256": sha(row_path), "tokenization": self.current_tokens})
            reused = False
        self.processed += 1
        record = {"native_sorted_batch": self.processed - 1, "ordinal": ordinal, "native_key": self.native_names[ordinal],
                  "reused": reused, "seconds": time.perf_counter() - started, "tokenization": self.current_tokens}
        self.batch_records.append(record)
        save_json(self.evidence_out / "row-progress.json", self.batch_records)
        save_json(self.evidence_out / "tokenization.json", self.token_records)
        self.emit("row_complete", ordinal=ordinal, completed=self.processed, reused=reused, seconds=record["seconds"])
        return result
