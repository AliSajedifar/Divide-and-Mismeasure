# Testing the Adapter

Supply the authorized lexical resource through `M2M_ADAPTER_STOPWORDS_FILE` as described in the [Adapter guide](../README.md) for the lexical contract and projection suites. The Go no-stopword route and CLI help also have coverage with the variable unset.

Complete the [wheel and validator quickstart](../README.md). In the same PowerShell session run the following from the candidate checkout. The runtime lock is sufficient for the Go example. The full lock provides pytest, pandas and the pinned development dependencies. Use a second venv so the installed example retains its recorded runtime.

```powershell
Set-Location -LiteralPath $Adapter
$scratch = Join-Path $Work 'test outputs'
New-Item -ItemType Directory -Path $scratch | Out-Null
py -3.11 -m venv "$Work/test env"
$CandidateTestPython = Join-Path $Work 'test env/Scripts/python.exe'
& $CandidateTestPython -I -m pip install --require-hashes -r "$Adapter/requirements.lock"
$env:M2M_GO_VALIDATOR_BUILD = Join-Path $Work 'validator-build.json'
$nodes = @(
  'tests/test_r10_selected.py::test_selected_custody_fails_closed'
  'tests/test_r10_selected.py::test_selected_valid_excluded_endpoint_retains_scope_loss'
  'tests/test_go_dcp_verifier_repair.py'
  'tests/test_javascript_adapter.py::JavaScriptAdapterTests::test_promised_local_missing_and_wrong_kind_rejected'
  'tests/test_python046.py::test_actual_files_against_independent_reconstruction'
  'tests/test_petclinic_c0.py::test_python_mixed_context_is_raw_but_not_text_or_structural_endpoint'
  'tests/test_java_additional5.py::test_valid_looking_composite_endpoint_reorder_is_rejected'
  'tests/test_veriarch_java_full.py'
  'tests/test_go_profile.py::test_dcp_terminal_and_deterministic_serialization'
)
& $CandidateTestPython -B -m pytest -p no:cacheprovider -q --tb=short "--basetemp=$scratch/candidate-tests" @nodes
& $CandidateTestPython -B -m pytest -p no:cacheprovider -q --collect-only --tb=short "--basetemp=$scratch/candidate-collect" @nodes
```

Run the operational and independent developer checks with fresh temporary directories.

```powershell
& $CandidateTestPython -B -m pytest -p no:cacheprovider -q --tb=short "--basetemp=$scratch/workflow" tests/test_go_workflow.py
$developer = @(
  'tests/test_go_profile.py::test_neutral_accounting_rejects_distinct_faults'
  'tests/test_go_profile.py::test_correctly_resealed_semantic_faults'
  'tests/test_profile_identity.py::test_implementation_framing_is_independently_reconstructed'
  'tests/test_adapter_semantic_contract.py'
  'tests/test_go_dcp_v2.py::test_ordered_composite_endpoint'
)
& $CandidateTestPython -B -m pytest -p no:cacheprovider -q --tb=short "--basetemp=$scratch/developer" @developer
& $CandidateTestPython -B -m pytest -p no:cacheprovider -q --tb=short "--basetemp=$scratch/full" tests
```

The pytest configuration selects the checkout's src directory. The installed CLI example runs outside that checkout. The regression fixture checks use independent source expectations, adverse native facts, resealed semantic corruption, canonical axis order, selected Java custody, and Python/JS source exposure. The Go version-rejection test requires the real validator build report. Exact historical replay additionally requires its original receipt and classes.
