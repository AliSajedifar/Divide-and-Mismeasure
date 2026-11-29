# Source and attribution

The benchmark owner licenses the project-authored adapters, family implementations, evaluation, documentation, test fixtures and Parcel/Tide example sources under the [Apache License, Version 2.0](LICENSE). The Parcel native package records the original parser-produced bytes for the three authored files. Its validation metadata can name the machine on which it was produced. Preparation verifies the member bytes at the selected package location. Tide contains the four authored source files only.

The local evaluation kernels come from the benchmark project's `mono2micro_eval` implementation. The [source manifest](evaluation/final_vendor/SOURCE_PROVENANCE.json) records the source and retained hashes, including the two bounded function extractions. The checked-in local code implements the benchmark's own seven-metric contract. The Apache license applies to the project contributions. Upstream algorithm and tokenizer lineage is listed below.

## Metric lineage

| ID | Repository and revision | File/functions | Blob SHA |
|---|---|---|---|
| G1 | `khaledsellami/decomp-rldec`, commit `45187548912b324fcaf489c7af6f5172f07833c1` | `rldec/metrics/modularity.py`, block modularity | `7e7551c38b24a04e69da2d55df90d63dc5f1c231` |
| G2 | `khalsel/MonoEmbed-EMSE25-RP`, commit `c93362c7de488b9970f2c16371fe0e9b166a4e8c` | `decompevaluation/monolithic/coupling.py`, log1p ICP and provider IFN | `bcbdc773ca07ce34ffcd8348639a955f8d3dc1da` |
| G3 | Same MonoEmbed commit | `decompevaluation/monolithic/cohesion.py`, pair comparisons, singleton/empty fallback, service macro | `5c692441379303e456e1871688a045f7adac27c5` |
| G4 | Same MonoEmbed commit | `decompevaluation/handlers/dataHandler.py`, name/type input sets and operation grouping | `cda4110ddb5ea84ffbf7f3e070458ec334e32243` |
| G5 | Same MonoEmbed commit | `decompevaluation/utils.py`, tokenizer and outlier processing | `a3619eaefe70b42aa8838ebaa0f82384e14f0c65` |
| G6 | Same MonoEmbed commit | `decompevaluation/monolithic/granularity.py`, differing NED defaults | `1e25cf7e648825ea61980eabf2d662c7d9579db7` |
| G7 | `kaliaanup/Mono2Micro-FSE-2021`; exact **file blob**, not an asserted publication commit | `metrics/metrics_util.py`: `structural_modularity`, `inter_call_percentage`, `interface_number`, `non_extreme_distribution` | `bb4bf5cd06b9035a96e23d1988c767f6e732ccbb` |

The evaluator implements the count modes, pair grouping, evidence scopes and denominators in its profiles. Its short case-boundary regular expression also appears verbatim in the earlier Apache-2.0 RLDec `rldec/metrics/utils.py`. The wrapper and aggregation code are specific to this evaluator. MonoEmbed supplies the scientific tokenizer reference. Its standalone implementation retains GPLv3. [Pinned RLDec tokenizer](https://github.com/khaledsellami/decomp-rldec/blob/45187548912b324fcaf489c7af6f5172f07833c1/rldec/metrics/utils.py) · [RLDec license](licenses/RLDec-Apache-2.0.txt) · [Pinned MonoEmbed implementation](https://github.com/khalsel/MonoEmbed-EMSE25-RP/blob/c93362c7de488b9970f2c16371fe0e9b166a4e8c/decompevaluation/utils.py)


## External tools

The PythonParser producer is installed separately from its pinned public revision. Node/Babel, JDK/JDT/Gson, Maven, and the Python numerical and parsing libraries keep their respective distribution terms. The package includes the authored worker source and dependency declarations. Runtime libraries and application datasets are supplied separately.

Native Java tests serialize small project-authored source and schema/selection records. The adapter fixtures create source strings in the tests. The package does not redistribute the research applications, trained models, or source-bearing operation extracts from those applications.
