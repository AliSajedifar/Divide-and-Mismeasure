# Hosted MonoEmbed

The local preparer binds the complete TYPE document order, original UTF-8 content and native keys to a representation producer. It creates a new project job, a checked payload and its paired notebook. Use the FoodFrenzy MonoEmbed publication for the small example. Local preparation requires Python 3.11 and the standard library. [Adapter recipe](../../examples/README.md)

```powershell
$J = "$T/Hosted example"
py -3.11 -B "$M/monoembed/scripts/prepare_project.py" prepare --package "$P" --out "$J"
py -3.11 -B "$M/monoembed/scripts/prepare_project.py" check --package "$P" --out "$J"
```

The FoodFrenzy example packages 23 documents together with the runtime, plan and license notices. Readback checks the original document texts, their ordered keys and digests, archive membership and hashes, runtime-source and producer identities, plan and exact notebook pairing. Every generated notebook starts with empty cell outputs and execution counts.

## Encode, fit and receive

1. Copy `payload.zip` to the exact `MyDrive/MonoEmbed-projects/project-…/` directory printed by the preparer. Open the paired `run.ipynb` in Colab, select one L4 GPU, mount the same Drive and run the setup cell.
2. Setup provisions Python 3.11.11 through uv 0.6.17. Encoding requires Torch 2.3.1 with CUDA 12.1, BF16, transformers 4.40.2, PEFT 0.11.1, accelerate 0.31.0 and llm2vec 0.1.8. Allow local storage for the unquantized base, composed checkpoint and offload. The runtime checks the device, memory, versions and numerical thread policy. [Environment pins](../../monoembed/hosted/environment-pins.json)
3. Run the execution cell. Supply gated Hugging Face access through its hidden prompt if requested. The loader verifies the base and MNTP files and seven replication-package adapter members. It composes the native bidirectional model and retains the unmerged 340K adapter. Encoding uses batch 1, instruction masking, mean pooling, a document limit of 400 and sequence limit of 512. [Recipe](../../monoembed/hosted/pins.json) · [Base and MNTP pins](../../monoembed/hosted/asset-pins.json) · [Adapter URLs and hashes](../../monoembed/hosted/adapter-downloads.json)
4. Completed representations are stored by producer ID on Drive. Matching generation identity, input, recipe, ordered raw float32 N×4096 data, hash and L4 runtime permit reuse. An AP-only job uses the pinned numerical environment. AP scales each dimension across the full population. It uses Euclidean affinity, damping 0.8, max_iter 200, convergence_iter 15, preference None and the requested repeat as random_state. It estimates exemplars without a preset K. The driver verifies completed row generations and the attempt/fit markers before finalization. Do not clear a writer claim while an earlier runtime is active.
5. Download the printed `native-return.zip`. Use an environment with NumPy, pandas and PyArrow for intake. The validator requires raw.pq, axis.json, generation.json, ap-attempt.json, ap-fit-complete.json and native-result.json. It checks the archive, job, producer, raw array, attempt/fit parameters and labels and reconstructs native groups. Nonconvergence retains its recorded status. A prepared upload is rejected at this boundary.

```powershell
$Return = (Resolve-Path (Read-Host 'Downloaded native-return.zip')).Path
& "$EnvRoot/hierdec/Scripts/python.exe" -B "$M/monoembed/scripts/prepare_project.py" receive --package "$P" --out "$J" --return-file "$Return"
```

Fresh hosted environment setup, numerical encoding, AP and positive native-return intake remain unobserved for the candidate. The local path setup below can provision the three host directories named by older Docker mount conventions. Colab manages its runtime-local cache and offload separately. The command creates empty paths and verifies their existence. [Hosted driver](../../monoembed/scripts/hosted_one.py)

```powershell
py -3.11 -B "$M/monoembed/scripts/setup_cache.py"
```
