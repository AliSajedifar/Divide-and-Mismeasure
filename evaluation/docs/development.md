# Developing and checking Evaluation

Evaluation starts with a saved native output and its supporting evidence. Adapter and Methods own the upstream material. Ordinary request preparation consists of recording those artifacts and their existing identities in a manifest. The [Dispatch template](../examples/dispatch/request.json) exercises the same entry point as an arbitrary new subject. The [input table](usage.md) identifies the required records for each reader.

## From native artifact to result

| Stage | Where to work and what crosses the boundary |
| --- | --- |
| Command and preflight | `__main__.py` calls `cli.main`. `engine.read_request` checks envelope, accepted profile/policy, metric families, required project/run fields and packaged profile resource. `prepare_evaluation` resolves destinations, CLI overrides, run/project joins. Validation is executable Python, with versioned profile JSON. [Dispatch](../mono2micro_eval/cli.py) · [Engine](../mono2micro_eval/engine.py) |
| Inputs | `Artifacts.read/json` resolves locators, raw-byte expectations and ZIP members and records evidence. `evidence.load` normalizes the supported source format and fingerprints graph, lexical and signature evidence independently. `engine.load_reference` validates the fixed same-snapshot reference when requested. [Artifacts](../mono2micro_eval/artifacts.py) · [Evidence](../mono2micro_eval/evidence.py) |
| Native result | `contracts.METHODS` is the fixed set. `adapters.READERS` maps each method to its module by replacing hyphens with underscores. `adapters.read` checks the method/format pair and calls the module's `read(run, store)` via a relative import. Each returns a list of `Candidate` objects. Membership tuples carry native key, service (or None), and native ordinal (or None). Candidate ID, unit, representative flag, role, metadata and issues travel with them. [Registry](../mono2micro_eval/adapters/__init__.py) · [Types](../mono2micro_eval/contracts.py) |
| Resolution and view | `mapping.bind` joins native occurrences to the declared population, tracks abstentions, overlap, unresolved rows, duplicate counts and exact binding pairs. `views.class_bound/build` admits a lossless class projection and creates family-specific entity/operation populations. Fixed reference admission has a separate gate. [Mapping](../mono2micro_eval/mapping.py) · [Views](../mono2micro_eval/views.py) |
| Computation | `engine.metric_rows` routes hard families to the kernels. Its local `emit` applies range/domain and eligibility checks, records the view, and builds result ID, comparability key and input fingerprint. Optional dual policies use `dual_engine`; native-cover uses `cover_engine`. The Python normalized-view function calls the source-entity/publication kernels. [Metric definitions and hand calculations](metrics.md) |
| Stored output | `contracts.outcome` carries status, reason, value, raw value and support. `reporting.write_packet` writes JSONL, CSV and HTML, then the completion manifest. `alignment_reporting` joins ordinary 1.3 views, creates matrices and renders groups. `wide.load_packet` and `reporting.report_only` read saved files. The [verifier](../scripts/verify_packet.py) adds ordinary envelope, count and scalar-state checks. [Writer/readback](../mono2micro_eval/reporting.py) · [Ordinary columns](../mono2micro_eval/alignment_reporting.py) |

### Add a metric to a successor profile

1. Specify the unit, admitted population, counted objects, weights, domain, range, direction, scope and support before coding. Decide whether it belongs to the ordinary hard profile, an operation view, a cover or a later selected policy. Give the scientific formula/version its own identity when those choices change.
2. Follow an existing family such as `NED`: `contracts.METRICS/IDS`, the packaged profile's family→implementation IDs, `engine.read_request`'s admitted profile/family set, and the explicit branches in `engine.metric_rows`. Implement a pure kernel under `metrics/` returning `outcome`. Extend the family routing, `emit` range handling and `views.comparability` for the actual evidence dependencies. A profile JSON entry by itself does not schedule or compute a value. For a successor, wire its ID through evaluation and reporting dispatch as well.
3. Preserve null versus zero, scope and diagnostic IDs. Define required evidence and local failure reasons. Include summands, denominators and convention flags in support. If eligibility differs from the existing families, update the eligibility rules for that profile and document the effect on defined and eligible n. A new seven-column study contract would also need an explicit successor to `source_entity.COLS`, its hard/cover translations, annotation, scorer/summary and report order. The scientific version identifies the column definitions.
4. Follow the row into `reporting.write_packet` and `alignment_reporting.COLUMNS/GROUPS/column` for the intended profile. Review representative/all-candidate/partial matrices, `wide.COMPONENTS` and any profile-specific tables using fixed lists. A JSONL result can otherwise be absent from HTML. A change to a scalar must not be made while rendering it.
5. Add a hand-calculated example whose answer would change under a plausible denominator error. Include domain/missingness cases, status and support, a full evaluation and packet-only readback. For repeats, verify planned versus defined values and eligibility separately. [Coverage and worked expectations](metrics.md)

### Extend a reader or support a new saved dialect

1. For an existing method extend its module in `adapters/`. Admit the precisely identified version in `adapters.read`; preserve existing `-v1` and `-r10-v1` behavior. Introducing a method would require a deliberate successor to the fixed `METHODS` registry and its presentation labels/order. There is no external loading or registration step.
2. Write down which file identifies the *saved* selected candidate, which axis supplies row order, and which native labels mean abstention, overlap or a real service. For example, MonoEmbed's names and labels zip in the producer order. Dispatch independently expects Desk→type:desk→2, Stock→type:stock→0, Order→type:order→2. Sorting the names before the join changes that observation.
3. Access artifacts through `store`, validate container, lengths, allowed label domain and identity bindings, and return candidates using the existing tuple contract. Keep native objectives and fit warnings in metadata. Use candidate issues and scoped auxiliary findings for affected branches. A corrupt axis is an invalid input. A legitimate absent graph can leave structure unavailable and a valid size score intact. Preserve multiple exports and actual representative identity.
4. Reuse `mapping.bind`, existing unit declarations and the exact source/operation evidence contract. Reader-specific enrichment such as Mo2oM's pre-threshold capture belongs to its versioned view. Preserve any external selection authority and verify it against its own producer contract.
5. Test a tiny native file with explicitly enumerated expected tuples, canonical IDs, selection and sizes. Include an ordering mismatch, an abstention/overlap if supported and a missing optional dependency. Run through the actual CLI, inspect catalog and row scope, and render a copied packet. Update the support table and profile packaging when adding resources. [Existing reader tests](../tests/test_readers.py) · [End-to-end example](../tests/test_ordinary_contracts.py)


## Running the tests

In the quickstart PowerShell session, install the optional numeric array reader in the same isolated environment and run the source suite from the checkout.

```powershell
& $python -I -B -m pip install --disable-pip-version-check "$($wheel)[dual-view]"
Push-Location $evaluation
& $python -B -m unittest discover -v
Pop-Location
```

The [ordinary contracts](../tests/test_ordinary_contracts.py) enumerate the axis bindings, hand-derived values, changed-partition control and repeat denominators. [Native-cover arithmetic](../tests/test_native_cover.py) uses a bounded FoodFrenzy extract with 118 named operations, original ordered memberships, site/target observations and separately supplied expectations. Its boundary starts with resolved observations. [Eligibility tests](../tests/test_publication_validity.py) use selected observed role and support fields alongside hand-computed overlap and projection cases. The Go signature test uses the original AddPet operation and explicit atom sets for its three variants.

## Executable identity

`engine.implementation_identity` hashes all package Python files and profile JSON files using relative names and SHA-256. The package version and source inventory travel in each new packet. The profile digest binds the formula settings. Input fingerprints also bind the implementation. The wheel includes the same resources as the source package. Schemas and HTML templates are implemented in Python. The public readers resolve declared user artifacts relative to the manifest and require no external subject catalog.
