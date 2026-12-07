# Divide and Mismeasure: Rethinking the Evaluation of Monolith-to-Microservice Decomposition

This is the research repository accompanying the paper.

[Open PDF in browser](https://alisajedifar.github.io/Divide-and-Mismeasure/paper/divide-and-mismeasure.pdf) · [View PDF on GitHub](paper/divide-and-mismeasure.pdf) · [Manuscript v1.0](https://github.com/AliSajedifar/Divide-and-Mismeasure/releases/tag/manuscript-v1.0) · [Explore the research software](#explore-the-research-software)

By Ali Sajedifar, Asal Khajeh, Artin Bahrami, Radmehr Rahimpour, Kiyan Rezaee, Morteza Ziabakhsh, Niloofar Nikfarjam, Sadegh Eskandari, and Mohammad M. Ghassemi

Keep an entire application in one service and no calls cross a service boundary. The share of calls that cross between services, called the *inter-service call proportion* (ICP), is then zero. The unsplit application gets the best possible score on this common measure of coupling. What does that score tell us about where to split the code?

We tested seven methods on Core20, a collection of 20 open-source applications with five each in Java, JavaScript, Go and Python. Five runs per method and application produced 700 of the 1,225 method runs recorded across the study’s four arms. To find out what the proposed splits achieved, we shuffled code while keeping each method’s service sizes. We also grouped code by similar names, such as `OrderService` and `OrderRepository`, or by its existing folders.

Across the five methods eligible for the name-based comparison, 97 comparable method–application pairs had lower ICP than a random split into roughly equal-sized services. **In 36 of those pairs, grouping by names alone matched or beat the method’s ICP** at the same service count, without training. On 10 of the 17 applications where all five methods were eligible, switching from balanced random grouping to grouping by names changed which method had the largest ICP advantage over the reference.

<img src="paper/figure-1.png" width="560" alt="All five methods beat balanced random grouping on every application. Most wins survive shuffling at the method’s own service sizes. Against grouping by names, wins range from 40% for MSExtractor to 100% for HierDec.">

*Figure 1. Only HierDec beat grouping by names on every comparable application. Each bar covers 20 applications, except HierDec against identifier clustering (17). A win requires lower ICP.*

## Explore the research software

The public quickstarts demonstrate individual workflows on bundled examples. To trace a result reported in the paper to its inputs, method and evaluator, use the [research artifact guide](docs/RESEARCH_ARTIFACTS.md).

| To explore | Where to start |
| --- | --- |
| Run a decomposition method on a Java application | [Ticket Monster starter](#start-with-the-bundled-ticket-monster-project) |
| Try the independent Baseline Benchmark’s five families and seven metrics | [Baseline Benchmark](baseline-benchmark/README.md) · [Run all five families on Parcel](baseline-benchmark/README.md#independent-quickstart-windows-powershell) |
| Analyze your own source code | [Choose a Java, JavaScript, Go or Python parser](https://github.com/AliSajedifar/loss-aware-parsers#choose-a-parser) |
| Follow the same clinic workflow across four languages | [Run a PetClinic application](https://github.com/AliSajedifar/petclinic-cross-language-benchmark#run-an-application) · [Trace a feature across stacks](https://github.com/AliSajedifar/petclinic-cross-language-benchmark/blob/main/docs/DEVELOPMENT.md) |

To try the baselines on your own source, follow the Python walkthrough and use the metric definitions to interpret the resulting scores. [Python walkthrough](baseline-benchmark/docs/USAGE.md#from-your-python-source-to-a-result) · [Five family profiles](baseline-benchmark/docs/USAGE.md#family-profiles) · [Metric definitions](baseline-benchmark/evaluation/README.md#final-seven-metrics) · [Extend the Baseline Benchmark](baseline-benchmark/docs/DEVELOPMENT.md)

## Start with the bundled Ticket Monster project

Run HierDec from the repository root using PowerShell 7.4+ and Windows x64 CPython 3.11. The repository includes prepared input for all 83 Java types in Ticket Monster. The `pip install` step may need to download the Python dependencies listed in the method’s lock file.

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

The starter produces 14 layers. Layer 0 gives each type its own label, and layer 13 is the final cut. The last command checks the saved hierarchy. [Starter provenance and license](methods/examples/README.md)

## Decomposition-method benchmark

To run a method on another project, prepare its input with the Adapter, run the method and evaluate its output against the same source snapshot. Each guide lists the inputs and environment for that step. [Adapter quickstart](adapter/README.md) · [Method profiles](methods/README.md) · [Evaluation quickstart](evaluation/README.md)

For a Go module, follow the [parser-to-Adapter walkthrough](adapter/docs/go-native-v1.md). If you already have a saved result, see [Prepare a request for your output](evaluation/docs/usage.md#prepare-a-request-for-your-output).

### Run the full Java handoff with an authorized FoodFrenzy delivery

With the selected FoodFrenzy parser delivery, you can run MSExtractor and generate an evaluation report. The walkthrough lists the required files next to the commands. [FoodFrenzy prerequisites and walkthrough](docs/ARTIFACT_SCOPE.md#run-the-full-java-handoff-with-an-authorized-foodfrenzy-delivery)

### Coverage and limits

The scope guide records the worker and corpus requirements for new runs, the saved outputs that passed verification, and the limits of the hosted and container routes. [Artifact scope and prerequisites](docs/ARTIFACT_SCOPE.md) · [Verification by workflow](docs/ARTIFACT_SCOPE.md#coverage-and-limits)

## Benchmark applications: PetClinic across four languages

The four implementations share a behavioral contract. For static analysis, the controlled PetClinic cohort specifies which source files to include for each language. [Behavioral contract](https://github.com/AliSajedifar/petclinic-cross-language-benchmark/blob/main/benchmark/contract.yaml) · [Study source selection](https://github.com/AliSajedifar/petclinic-cross-language-benchmark/tree/c0-v1.0.0-r1-public4/benchmark/scopes)

## Cite the manuscript

```bibtex
@misc{sajedifar2026divide,
  author = {Sajedifar, Ali and Khajeh, Asal and Bahrami, Artin and
            Rahimpour, Radmehr and Rezaee, Kiyan and Ziabakhsh, Morteza and
            Nikfarjam, Niloofar and Eskandari, Sadegh and Ghassemi, Mohammad M.},
  title  = {{Divide and Mismeasure: Rethinking the Evaluation of Monolith-to-Microservice Decomposition}},
  year   = {2026},
  note   = {Research manuscript, version 1.0},
  url    = {https://github.com/AliSajedifar/Divide-and-Mismeasure/releases/tag/manuscript-v1.0}
}
```

## Citing this toolkit

To cite this source release, use *Mono2Micro Benchmark*, version 0.2.0 [computer software], GitHub. Cite the version used for your results. [v0.2.0 source release](https://github.com/AliSajedifar/Divide-and-Mismeasure/releases/tag/v0.2.0) · [Initial v0.1.0 release](https://github.com/AliSajedifar/Divide-and-Mismeasure/releases/tag/v0.1.0)

When reporting results for a decomposition method, also cite the original work listed in the [method references](methods/NOTICES.md).

## Licenses and attribution

Apache License 2.0 covers the benchmark’s own code, documentation, support scripts and authored examples. Upstream method implementations, source excerpts, corpora and separately acquired models retain their respective terms. External workers and corpora are subject to the terms in the licensing guide. [Project license](LICENSE) · [Material-by-material disposition](LICENSING.md) · [Adapter notices](adapter/docs/NOTICES.md) · [Methods notices](methods/NOTICES.md) · [Evaluation notices](evaluation/NOTICE.md) · [Baseline Benchmark notices](baseline-benchmark/NOTICE.md)
