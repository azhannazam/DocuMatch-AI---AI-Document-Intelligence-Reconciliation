# AI evaluation

Measures how well DocuMatch reads and reconciles documents, on a labelled synthetic dataset (spec section 13.6). Every
figure published anywhere in this repository comes from a run of this harness; none is typed by hand.

| Path | What it is |
|---|---|
| `generate_dataset.py` | Writes the dataset. Seeded: the same command writes byte-identical files on the same platform and library versions (the committed set was made on Windows; Linux writes other bytes for the same content). `manifest.json` identifies the committed files |
| `dataset/v1/` | 100 invoices, a bank statement, a transaction listing, 20 receipts, `ground_truth.json`, `manifest.json`; see its [README](dataset/v1/README.md) |
| `run_eval.py` | Runs the evaluation and writes `results/<run-id>.json` and `.md` |
| `results/` | Results of real runs, committed |
| `../backend/app/evaluation/` | The runner and the metrics, shared by `run_eval.py` and the app's Evaluation page |

## Running it

Needs Ollama with the configured model (`OLLAMA_MODEL`), and takes about 20 minutes on an RTX 3070 Ti.

```
backend\.venv\Scripts\python evaluation\run_eval.py --dataset-version v1
```

Without `--no-store` the run is also stored in the app's database (`DATA_DIR`), so that the Evaluation page shows it. An
admin can also start a run from that page. Either way the documents are processed in a temporary workspace with its own
database, which is deleted afterwards; the app's batches are never read or changed.

## What is measured

The values the application produced **before any human correction** are compared with the ground truth. These are the
model's answers after the application's own checks against the document text, so the figures describe the whole system,
not the model alone. Listing columns are confirmed as the app suggests them, the one step a person would otherwise take.

| Metric | Definition |
|---|---|
| Invoice number, total amount, invoice date accuracy | Exact match after the app's normalisation, over all 100 invoice documents; a failed or misclassified document counts as wrong |
| Supplier name accuracy | Similarity of the normalised names (`token_sort_ratio`) of at least 90 |
| Duplicate precision and recall | Over unordered pairs of invoice documents flagged as duplicates |
| Matching accuracy | Per invoice: the payments of its automatic match, else of its best suggestion, else none, equal to the truth (also when both are none). Also pair-level precision and recall, and the precision of automatic matches alone |
| Documents needing review | Documents in `NEEDS_REVIEW`, `FAILED` or `MAPPING_REQUIRED` after processing, over all documents |
| Wrong values sent to review | Of the invoices with at least one wrong value, the share that was sent to review |

## Reading the results

- **The documents are synthetic.** Real documents vary far more in layout, scan quality and wording; results may not
  transfer to them.
- **Small numbers.** There are 10 true duplicate pairs: one pair more or less moves recall by 10 points.
- **Matching counts empty predictions as right** for invoices that have no payment, and exact copies of an invoice count
  as separate invoices; a payment given to the copy makes both wrong. Each results file gives these counts.
- **Duplicate cases** include kinds the app's rules are not built for (a re-issue under a new number, a suffixed number),
  and look-alike invoices that are not duplicates (monthly series of the same amount).
- Results are comparable only between runs with the same dataset fingerprint (`dataset_manifest_sha256` in the results).

## Latest results

See [results/](results/). The newest run is summarised in the main [README](../README.md#ai-evaluation-results).
