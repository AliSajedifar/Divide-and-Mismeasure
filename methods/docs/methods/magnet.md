# MAGNET

The executable FRDG route verifies ordered node and document IDs, owner bindings, document hashes, and symmetric binary adjacency reconstructed from directed occurrences. It trains Word2Vec features and a DMoN model for each candidate K, retaining soft and hard assignments.

Set `$Method = 'magnet'` and install the method environment. Use the Adapter recipe for `foodfrenzy` and keep its result in `$P`. The output directory must be fresh. [Installation](../METHODS_LAYOUT.md) · [Adapter recipe](../../examples/README.md)

```powershell
$Python = "$EnvRoot/magnet/Scripts/python.exe"
$Nltk = "$M/magnet/resources/nltk_data"
& $Python -B "$M/magnet/scripts/setup_resources.py" --dest "$Nltk"
if ($LASTEXITCODE -ne 0) { throw 'WordNet setup failed' }
& $Python -B "$M/magnet/scripts/run_frdg.py" run --package "$P" --out "$T/Graph small" --config "$M/magnet/examples/small.json" --nltk-data "$Nltk"
if ($LASTEXITCODE -ne 0) { throw 'Method execution failed. Inspect the native diagnostics.' }
& $Python -B "$M/magnet/scripts/run_frdg.py" check --package "$P" --out "$T/Graph small"
```

The tokenizer uses the hash-pinned NLTK WordNet archive. It splits identifiers, strips end digits and applies the native stopword policy. A single supported branch keeps its own mean. When both branches contribute, weights are 0.3 member and 0.7 owner. The enabled fallback uses pre-stopword tokens only for both-empty identifiers. It preserves the original documents for CMQ/CHM. The corpus orders node contributions before first-seen owners. The example uses four Word2Vec workers, 100 dimensions, window 5 and minimum count 1.

The example tests K=2,3,4 with ten updates each. The ordinary grid uses `range(2, owner_count//2)` and 1,000 updates per candidate. The native four-component selector ranks the standardized SMQ, CMQ, CHD and CHM scores. Read `graph_data.npz`, `lexical-provenance.json`, `assignments-k*.npz`, `results.csv` and `_bestCLuster.csv`. Native readback verifies soft argmax, memberships and the selected CSV. Requested K and occupied groups are separate counts. The native selector takes the first row of pandas’ descending criteria sort with its default tie ordering. The small profile uses an unseeded TensorFlow initialization and multi-worker Word2Vec. Read the actual scores and memberships for each run. FoodFrenzy triggered zero both-empty fallbacks. The separate identifier test exercises the eight known both-empty cases without fitting a model. The current source derives from the lexical-fallback implementation.

Historical fixed-feature conditions used Word2Vec seed 0/workers 1, up to K=20 and seed 1000×repeat+K. The 25 Core20 Java selections used the corrected four-component objective. The other 125 Final1050 and all Final175 Java selections used SMQ+CMQ.

[Selected scientific settings](../../profiles/selected-settings.json) · [Source attribution](../../NOTICES.md)
