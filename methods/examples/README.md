# Adapter publications

The bundled HierDec starter is the current Adapter's Java R10 Ticket Monster projection. The source is `ticket-monster-msa/monolith` at `343e998d193e09d7a9366a10d4332ea80f6c66a5`. It has 83 TYPE rows and 461 selected call occurrences. The complete package retains both original ledgers, the ordered carriers, lexical provenance, loss records and the producer's execution record. Its Apache 2.0 license accompanies the package. [Source revision](https://github.com/ticket-monster-msa/monolith/tree/343e998d193e09d7a9366a10d4332ea80f6c66a5) · [License](adapter-publications/java/hierdec/ticket-monster/LICENSE)

## Produce an example or supply a project

Install the separately distributed `m2m_adapters` package in its supported Python environment. For a corpus-dependent Adapter projection, set `M2M_ADAPTER_STOPWORDS_FILE` to an absolute path to the authorized, checksum-matched Adapter-format corpus. The sealed Ticket Monster HierDec starter reads its bundled arrays directly. The receiver used here expects run schema v3, entity order v1 and an emitted terminal. The advanced FoodFrenzy route is for existing authorized holders of the exact selected Java run-1 parser delivery. It is excluded from the public package. Downloading the upstream FoodFrenzy source supplies only application code. General users can follow the [bundled Ticket Monster starter](../../README.md). For the selected Java route, supply the authenticated run-1 Parser packages, index, repeatability file, selected-packages binding and its pinned authority, approval, registry and two schema resources. The binding resolves the exact subject files at their declared locations. The Adapter's `r10-selected-packages-v1` mode restricts subject eligibility. For a compatible complete Parser export use `--input-mode export-v1`. Both modes rely on the independently distributed Adapter and its validation resources.

Using the README variables, run the following PowerShell block. Set the method and subject from the profile. It executes the real `adapt` and `verify-run` CLI operations. The last output line on success is the publication directory for `--package`. A verified refusal retains its diagnostic and exits 2. Choose an absent output directory outside the input binding.

```powershell
$AdapterPython = (Resolve-Path (Read-Host 'Adapter environment python.exe')).Path
$Binding = (Resolve-Path (Read-Host 'Java R10 selected-packages binding directory')).Path
$Method = 'hierdec'
$Subject = 'foodfrenzy'
$Reply = py -3.11 -B "$M/examples/prepare_publication.py" --adapter-python "$AdapterPython" --input-root "$Binding" --method $Method --subject $Subject --out "$T/inputs/$Method/$Subject"
if ($LASTEXITCODE -ne 0) { throw "Adapter failed or refused the input. $Reply" }
$P = $Reply[-1]
```

| Method | Small verification subject | Required treatment |
| --- | --- | --- |
| hierdec | foodfrenzy and personal-finance | HIERDEC_CURR_STATIC_CLASS_PARSER_ADAPTED_V1 |
| msextractor | foodfrenzy | MSEX_CURR_CLASS_PARSER_ADAPTED_V1 |
| mo2om | foodfrenzy | MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2 |
| rldec | foodfrenzy | RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1 |
| magnet | foodfrenzy | MAGNET_PARSER_FRDG_STATIC_ABLATION_V1 |
| data-centric | personal-finance | DCP_PARSER_EXPLICIT_ORM_TABLE_DOCUMENT_RELATIONSHIP_LOSS_FEASIBILITY_V1 |
| monoembed | foodfrenzy | MONOEMBED_340K_AP_PARSERDOC_ADAPTED_V1 |

The FoodFrenzy revision is `92bf63a51aba3fdd7f9429f2f29ea60a67410354`. Personal Finance uses `9f810ca6633832fd459bb8a2e5c1172a1ad4b49c`. Their examined revisions had no identified source redistribution license. The recipe generates their publications for the operator. DCP requires actual emitted table data and every governed production source member in the correct directory structure. FoodFrenzy has a DCP refusal. [FoodFrenzy](https://github.com/scanurag/FoodFrenzy/tree/92bf63a51aba3fdd7f9429f2f29ea60a67410354) · [Personal Finance](https://github.com/hardikSinghBehl/personal-finance-management-system/tree/9f810ca6633832fd459bb8a2e5c1172a1ad4b49c)
