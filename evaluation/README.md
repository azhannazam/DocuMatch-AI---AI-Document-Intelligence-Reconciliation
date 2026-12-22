# AI evaluation harness

Measures how well DocuMatch reads and reconciles documents, on a labelled synthetic dataset (spec section 13.6). Every
figure published anywhere in this repository comes from a run of this harness; none is typed by hand.

**The method, the metric definitions, the latest results and how to read them are in
[docs/evaluation.md](../docs/evaluation.md).** This file describes only the folder and how to run it.

| Path | What it is |
|---|---|
| `generate_dataset.py` | Writes the dataset. Seeded: the same command writes byte-identical files on the same platform and library versions (the committed set was made on Windows; Linux writes other bytes for the same content). `manifest.json` identifies the committed files |
| `dataset/v1/` | 100 invoices, a bank statement, a transaction listing, 20 receipts, `ground_truth.json`, `manifest.json`; see its [README](dataset/v1/README.md) |
| `run_eval.py` | Runs the evaluation and writes `results/<run-id>.json` and `.md` |
| `results/` | Results of real runs, committed |
| `../backend/app/evaluation/` | The runner and the metrics, shared by `run_eval.py` and the app's Evaluation page |

## Running it

Needs Ollama with the configured model (`OLLAMA_MODEL`). The run of 2026-12-22 took about 18 minutes on an RTX 3070 Ti.

```
backend\.venv\Scripts\python evaluation\run_eval.py --dataset-version v1
```

On macOS or Linux use `backend/.venv/bin/python evaluation/run_eval.py --dataset-version v1`.

Without `--no-store` the run is also stored in the app's database (`DATA_DIR`), so that the Evaluation page shows it. An
admin can also start a run from that page. Either way the documents are processed in a temporary workspace with its own
database, which is deleted afterwards; the app's batches are never read or changed.
