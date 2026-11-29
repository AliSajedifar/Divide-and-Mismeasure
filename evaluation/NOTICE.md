# Source and attribution

The saved-output readers interpret MSExtractor, HierDec, Mo2oM, RLDec, MAGNET, Data-Centric Process and MonoEmbed artifacts. The project licenses its reader implementations, metric kernels, profiles, documentation and authored examples under [Apache License 2.0](LICENSE).

The base profile follows the case-preserving simple-name tokenizer in Khaled Sellami and Mohamed Aymen Saied’s MonoEmbed replication package. The upstream code license is reproduced in [licenses/MonoEmbed-GPL-3.0.txt](licenses/MonoEmbed-GPL-3.0.txt). The optional NumPy array reader uses the separately installed NumPy distribution.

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

## Test material

The two `tests/fixtures/foodfrenzy*.json` files preserve the source-derived names and signature atoms for 118 operations, canonical identifiers and ownership. The input also records call-site observations, native memberships and model-adjudicated reference labels. The expected file contains normalized operations, memberships and independently recorded metric expectations. These are bounded benchmark records from the pinned FoodFrenzy revision. Neither file contains Java method bodies. The source application and canonical parser delivery require a separate basis for redistribution. [FoodFrenzy source](https://github.com/scanurag/FoodFrenzy/tree/92bf63a51aba3fdd7f9429f2f29ea60a67410354)

`go-operation.json` preserves a parsed `AddPet(p *Pet)` signature and its evidence IDs. `publication-support.json` preserves benchmark role, support and matched-population rows. Orchard and Dispatch are project-authored examples. The upstream license copies in this distribution accompany the attribution above.
