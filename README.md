# Mono2Micro Benchmark

Start here for the research software used in the decomposition study. Choose an entry point based on whether you want to run a benchmark, analyze source or explore a study application.

| Repository | What it provides | Where to start |
| --- | --- | --- |
| [Mono2Micro Benchmark](https://github.com/AliSajedifar/microservice-decomposition-benchmark) | Two workflows. The decomposition-method benchmark prepares method-specific inputs, runs workers and evaluates their native results. The Baseline Benchmark has its own four language adapters, five families and seven-metric evaluator. | [Run HierDec on the bundled Ticket Monster projection](#start-with-the-bundled-ticket-monster-project) · [Run all five baselines on Parcel](baseline-benchmark/README.md#independent-quickstart-windows-powershell) |
| [Loss-aware parsers](https://github.com/AliSajedifar/loss-aware-parsers) | Four language-specific parsers capture source evidence and validate their native outputs. | [Choose a parser for your own project](https://github.com/AliSajedifar/loss-aware-parsers#choose-a-parser) |
| [PetClinic Cross-Language Benchmark](https://github.com/AliSajedifar/petclinic-cross-language-benchmark) | The four application implementations used as experimental subjects in the study. | [Run a language implementation](https://github.com/AliSajedifar/petclinic-cross-language-benchmark#run-an-application) · [Trace a feature across stacks](https://github.com/AliSajedifar/petclinic-cross-language-benchmark/blob/main/docs/DEVELOPMENT.md) |

The [research artifact guide](docs/RESEARCH_ARTIFACTS.md) connects the input and output contracts, developer guides, demonstrated routes and historical study snapshots.

For Baselines, start with [your own project](baseline-benchmark/docs/USAGE.md#from-your-python-source-to-a-result), compare the [five family profiles](baseline-benchmark/docs/USAGE.md#family-profiles), interpret the [local metrics](baseline-benchmark/evaluation/README.md#final-seven-metrics), or [extend a family, adapter or metric](baseline-benchmark/docs/DEVELOPMENT.md).

## Benchmark applications: PetClinic across four languages

Use the [behavioral contract](https://github.com/AliSajedifar/petclinic-cross-language-benchmark/blob/main/benchmark/contract.yaml) to compare operations in Java, JavaScript, Go and Python. For static analysis, select the source and build metadata required by the language route. The controlled C0 cohort also has [source admission rules](https://github.com/AliSajedifar/petclinic-cross-language-benchmark/tree/c0-v1.0.0-r1-public4/benchmark/scopes). Application startup is a separate workflow.

## Decomposition-method benchmark

Each method has a profile for the input it accepts and the native output its reader can verify.

| Method | Distributed here | Execution and readback |
| --- | --- | --- |
| [MSExtractor](methods/docs/methods/msextractor.md) | Local implementation | Evolutionary search and representative partitions |
| [HierDec](methods/docs/methods/hierdec.md) | Local implementation | Static hierarchy and layer readback |
| [RLDec](methods/docs/methods/rldec.md) | Local implementation | CPU training, restored policy and greedy partition |
| [MAGNET](methods/docs/methods/magnet.md) | Local implementation | Graph embeddings and selected groups |
| [MonoEmbed](methods/docs/methods/monoembed.md) | Hosted preparation, execution payload and return reader | Local preparation and return checks were exercised. Hosted L4 encoding, affinity propagation and returned assignments remain unverified. |
| [Mo2oM](methods/docs/methods/mo2om.md) | Launcher, implementation and model pins, native readback | Fresh runs require an authorized external adapted worker and UniXcoder model. |
| [Data-Centric Process (DCP)](methods/docs/methods/data-centric.md) | Launcher, frontend and resource bindings, native readback | Fresh runs require an authorized external adapted worker and its separate resources. |

The Mo2oM and DCP guides identify every required worker file by path and SHA-256. Only existing authorized holders of the matching adapted files can currently supply these workers. Each launcher accepts an absolute `--implementation-root` for execution. Saved-output checks work without the worker.

For new Java HierDec, MSExtractor and RLDec lexical projections, the affected JavaScript and Python routes, and multi-language PetClinic C0, set `M2M_ADAPTER_STOPWORDS_FILE` to the absolute path of the authorized Adapter-formatted English corpus. The Adapter validates its SHA-256. An absent or mismatched corpus causes projection or verification to exit 2. The bundled starter and the Go file-document example run without it. [Corpus identity and setup](adapter/README.md)

| Start here | Input → output | Setup |
| --- | --- | --- |
| [Adapter quickstart](adapter/README.md) | Authenticated parser publication → verified method-specific package, or a diagnostic explaining why the input cannot be emitted | Windows x64 CPython 3.11. Go readback also uses a JDK 21 validator built from the [pinned external parser](https://github.com/AliSajedifar/loss-aware-parsers/tree/a533ff4ada36842372e0e6e9e56c11368e44b3ef/go). Other parser versions, source-access rules and cohort prerequisites are listed in the [compatibility matrix](adapter/docs/DATA_CONTRACTS.md). |
| [Methods quickstart](methods/README.md) | Supported Java projections → native assignments, memberships or hierarchy, according to method | Use a separate environment for each numerical stack. The Windows MSExtractor route below uses CPython 3.11. Mo2oM and Data-Centric runs require a JDK and an operator-supplied implementation matching the per-file pins. Some routes also require separately acquired model weights or corpora. [Install by method](methods/docs/METHODS_LAYOUT.md) · [Selected settings](methods/profiles/selected-settings.json) |
| [Evaluation quickstart](evaluation/README.md) | Saved native result, matching source evidence and ID mapping → metric rows, manifest and HTML report | The ordinary evaluator runs in a separate CPython 3.11 environment using the standard library. The optional dual-view array reader uses NumPy. [Request and reader contracts](evaluation/docs/usage.md) · [Metric definitions](evaluation/docs/metrics.md) |

For your own Go module, follow the [parser-to-Adapter walkthrough](adapter/docs/go-native-v1.md). If you already have a supported method’s saved output and matching source evidence, follow [Prepare a request for your output](evaluation/docs/usage.md#prepare-a-request-for-your-output).

## Start with the bundled Ticket Monster project

From the repository root, run the commands below in PowerShell 7.4+ with Windows x64 CPython 3.11. The included projection of the Apache-licensed Ticket Monster monolith has both input ledgers and all 83 ordered Java types. HierDec reads the sealed arrays, runs its static DBSCAN hierarchy and reads back every layer. This starter begins at the Adapter **output** boundary. It needs no parser delivery, model download or reference labels. The Python dependencies are installed from the method lock.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$M = (Resolve-Path methods).Path
$Work = Join-Path $env:TEMP ("Ticket Monster " + [guid]::NewGuid())
$P = "$M/examples/adapter-publications/java/hierdec/ticket-monster/package"
py -3.11 -m venv "$Work/env"
$Python = "$Work/env/Scripts/python.exe"
& $Python -I -m pip install -r "$M/hierdec/requirements-windows.txt"
& $Python -I -m pip check
Push-Location -LiteralPath $Work
try {
    & $Python -I -B "$M/hierdec/scripts/run_static.py" run --package $P --out 'hierarchy'
    & $Python -I -B "$M/hierdec/scripts/run_static.py" check --package $P --out 'hierarchy'
} finally { Pop-Location }
```

The starter produces 14 layers. Layer 0 initializes the singleton labels and layer 13 is the terminal cut. [Starter provenance and license](methods/examples/README.md)

## Run the full Java handoff with an authorized FoodFrenzy delivery

The example uses the previously generated, complete FoodFrenzy Java selected-r10 run 1, source revision `92bf63a51aba3fdd7f9429f2f29ea60a67410354`. This advanced reproduction route is for existing authorized holders of that exact parser delivery. The public package excludes the delivery. Downloading upstream FoodFrenzy source supplies the application code only. General users can run the bundled Ticket Monster starter above. The authorized FoodFrenzy delivery contains the selected index, repeatability receipt, Adapter binding, five authority/schema resources and complete sealed subject package. The Adapter binding accepts a relocated package store. All original subject, role, membership and digest checks apply. The expected canonical bundle SHA-256 is `acf8ea711f1734202d25e73797b1b0c6b3b012c4c2b5e3a50aa5ea45164ed82d`. The pinned selected release is a separate prerequisite. A fresh Java parser capture cannot supply its campaign authorization.

Start PowerShell 7.4+ at this shared root after installing the Adapter and Evaluation wheels with their component quickstarts. Enter the installed executables, selected-input directory and canonical file when prompted. Choose an absent absolute output directory outside the component trees. The [example](examples/foodfrenzy_msextractor.py) runs the ordinary MSExtractor launcher and its independent check action in the external work directory. It joins the native class aliases to the verified Adapter axis and writes an ordinary Evaluation request with canonical IDs.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Root = (Get-Location).Path
$Cli = (Resolve-Path -LiteralPath (Read-Host 'Installed m2m-adapters.exe')).Path
$EvalPython = (Resolve-Path -LiteralPath (Read-Host 'Installed Evaluation python.exe')).Path
$Native = (Resolve-Path -LiteralPath (Read-Host 'Directory containing selected-packages.json')).Path
$env:M2M_ADAPTER_STOPWORDS_FILE = (Resolve-Path -LiteralPath (Read-Host 'Authorized Adapter-format English stopword file')).Path
$Canonical = (Resolve-Path -LiteralPath (Read-Host 'Selected FoodFrenzy canonical-bundle.json')).Path
$Work = [IO.Path]::GetFullPath((Read-Host 'New absolute external work directory'))
if (Test-Path -LiteralPath $Work) { throw 'Choose a fresh directory' }
New-Item -ItemType Directory -Path $Work | Out-Null
Set-Location -LiteralPath $Work
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
py -3.11 -m venv 'method env'
$MethodPython = Join-Path $Work 'method env/Scripts/python.exe'
& $MethodPython -I -m pip install -r "$Root/methods/msextractor/requirements-windows.txt"
& $MethodPython -I -m pip check
$Run = (& $Cli adapt --method msextractor --subject foodfrenzy --input-mode r10-selected-packages-v1 --input-root $Native --output-root 'projection' | Select-Object -Last 1) | ConvertFrom-Json
& $Cli verify-run --input-mode r10-selected-packages-v1 --input-root $Native --run-root $Run.run_root
$env:MSEXTRACTOR_POOL_WORKERS = '2'
& $MethodPython -I -B "$Root/examples/foodfrenzy_msextractor.py" --package $Run.run_root --canonical $Canonical --out 'method result'
& $EvalPython -I -B -m mono2micro_eval evaluate --manifest 'method result/request.json' --out 'packet'
& $EvalPython -I -B "$Root/evaluation/scripts/verify_packet.py" 'packet'
& $EvalPython -I -B -m mono2micro_eval report --results 'packet' --out 'readback.html'
Get-Content 'packet/results.jsonl' | ConvertFrom-Json | Format-Table family,component,status,value,reason_code
```

The [small profile](methods/msextractor/examples/small.json) used seed 0, population 100 and 20 generations. The verified run assigned 23 Java types to five partitions. Under `mono2micro_static_candidate_v1.3`, six intrinsic rows have values on the full declared populations (23 types and 118 named operations). The four reference rows carry `UNAVAILABLE / REFERENCE_POLICY_NOT_AVAILABLE`. The run used the documented all-public fallback and recorded finite three-objective statistics for generations 0–20.

## Coverage and limits

- The separate Go demonstration parsed an authored module and emitted one exact source document with the `Display` → `Label` binding. The hand-augmented fixture emits 16 documents. MonoEmbed hosted L4 encoding, affinity propagation and returned assignments remain unverified. [Go input and readback](adapter/docs/go-native-v1.md) · [Hosted method](methods/docs/methods/monoembed.md)
- On Windows, the external Mo2oM worker and pinned UniXcoder model produced 23 FoodFrenzy class rows. Five classes belonged to multiple groups and eight abstained. The external DCP worker produced six Personal Finance groups covering all 79 records. Both saved results passed native readback. [Mo2oM profile](methods/docs/methods/mo2om.md) · [DCP profile](methods/docs/methods/data-centric.md)
- RLDec’s small CPU route restores the saved policy with its recorded features and checks the greedy episode reward. The six Linux Docker contexts have static file checks. Their container executions remain unverified. [RLDec diagnostics](methods/docs/methods/rldec.md) · [Container scope](methods/docs/METHODS_LAYOUT.md)
- The ordinary FoodFrenzy packet reproduces its HTML from the saved manifest and scalar rows. Packet verification checks internal consistency. Authentication of external source evidence requires the original bytes and a trusted identity. [Evaluation CLI](evaluation/docs/usage.md)

For new treatments or readers, follow the component contracts. [Adapter architecture](adapter/docs/ARCHITECTURE.md) · [Method workers](methods/docs/DEVELOPING_METHODS.md) · [Evaluation development](evaluation/docs/development.md)

## Citing this toolkit

To cite this source release, use *Mono2Micro Benchmark*, version 0.2.0 [computer software], GitHub. Cite the version used for your results. [v0.2.0 source release](https://github.com/AliSajedifar/microservice-decomposition-benchmark/releases/tag/v0.2.0) · [Initial v0.1.0 release](https://github.com/AliSajedifar/microservice-decomposition-benchmark/releases/tag/v0.1.0)

When reporting results for a decomposition method, also cite the original work listed in the [method references](methods/NOTICES.md).

## Licenses and attribution

Apache License 2.0 covers the benchmark’s own code, documentation, support scripts and authored examples. Upstream method implementations, source excerpts, corpora and separately acquired models retain their respective terms. Operators supply the exact Adapter English corpus for corpus-dependent projections and the adapted Mo2oM or Data-Centric worker for fresh runs of either method. The distribution includes their interfaces and file identities. External use remains subject to the applicable terms. No additional redistribution grant was established for the excluded materials. The Ticket Monster starter and the saved-output Orchard and Dispatch examples use the bundled inputs. The advanced FoodFrenzy example requires an existing authorized copy of the selected parser delivery. [Project license](LICENSE) · [Material-by-material disposition](LICENSING.md) · [Adapter notices](adapter/docs/NOTICES.md) · [Methods notices](methods/NOTICES.md) · [Evaluation notices](evaluation/NOTICE.md) · [Baseline Benchmark notices](baseline-benchmark/NOTICE.md)
