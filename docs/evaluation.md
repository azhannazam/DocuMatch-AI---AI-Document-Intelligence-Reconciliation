# AI evaluation

How well DocuMatch AI reads and reconciles documents, measured on a labelled synthetic dataset (spec section 13.6).
This page holds the method and the latest results. Every figure on it comes from a stored run of the evaluation harness;
none is typed by hand or estimated.

The harness, the dataset and how to run it are described in [evaluation/README.md](../evaluation/README.md).

## Latest results

Run `20261222-122301-qwen2.5-7b`, 2026-12-22. Full report:
[evaluation/results/20261222-122301-qwen2.5-7b.md](../evaluation/results/20261222-122301-qwen2.5-7b.md), with every
item in the [`.json`](../evaluation/results/20261222-122301-qwen2.5-7b.json) file.

| Measurement | Result |
|---|---|
| Invoice number accuracy | 99 % (99 of 100) |
| Total amount accuracy | 100 % (100 of 100) |
| Invoice date accuracy | 100 % (100 of 100) |
| Supplier name accuracy (similarity of at least 90) | 99 % (99 of 100) |
| Duplicate precision | 100 % (9 of 9 flagged pairs are true duplicates) |
| Duplicate recall | 90 % (9 of 10 true pairs found) |
| Matching accuracy, per invoice | 86 % (86 of 100) |
| Matching, pair level | precision 92.6 %, recall 90.4 % |
| Automatic matches that were correct | 100 % (18 of 18) |
| Documents needing human review | 1.6 % (2 of 122) |
| Invoices with a wrong value that were sent to review | 0 % (0 of 2) |

### Setup of the run

| Item | Value |
|---|---|
| Model | `qwen2.5:7b` through Ollama 0.40.25 |
| Prompts | `invoice_v3`, `receipt_v2`, `descriptions_v1`, `explanation_v1` |
| OCR | PaddleOCR |
| Hardware | AMD Ryzen 7 5800X3D (8 cores), 16 GB RAM (15.9 GB reported), NVIDIA GeForce RTX 3070 Ti with 8 GB |
| System | Windows 11, Python 3.11.9 |
| Code version | `967eb09` |
| Dataset | documatch-synthetic v1, 122 documents, manifest SHA-256 `b6a8675a…29b78c8` |
| Time | Upload 1.5 s, processing 1,061.5 s (about 18 minutes), matching 13.7 s |
| Settings | The defaults: review threshold 0.80, amount tolerance 0, payments from 0 days before to 90 days after the invoice, automatic match at a score of at least 85 with a margin of 10, supplier similarity 85, all seven suspicious-payment rules on |
| Started from | The command line (`evaluation/run_eval.py`) |

**Second run from the app.** The same day the owner started a run from the app's Evaluation page (run #1, `qwen2.5:7b`,
stored in the app's database, not in `evaluation/results/`). It gave exactly the same figures: invoice number 99/100,
total 100/100, date 100/100, supplier 99/100, duplicate precision 9/9 and recall 9/10, matching 86/100 with automatic
matches 18/18 correct and 11 errors from a duplicate's copy, 2/122 documents needing review, and 0/2 wrong values sent
to review.

**Third run, for the screenshots.** A separate temporary instance, used for the README screenshots, ran the evaluation
again on 2026-12-22 (from the API, on the uncommitted Phase 5 code; processing 1,080.7 s). It gave the same figures
once more, including matching precision 0.926 and recall 0.904 over pairs. Three runs on one machine show the results
repeat there; they say nothing about other hardware or other models.

### What went wrong

- **Invoice number** (`inv-027`, a scan): `GFM4O215` was read as `GFM40215`, the letter O as a zero.
- **Supplier** (`inv-028`): the customer's name, Harrow & Finch Interiors Ltd, was taken for the supplier, Tamsin
  Clarke Interiors.
- **Neither of these two invoices was sent to review.** Confidence scoring did not catch either wrong value. The two
  documents that were sent to review (`inv-003` and `inv-071`) had every value right.
- **Duplicates:** the missed pair (`inv-087` and `inv-098`) is an invoice re-issued under a new number and date, a kind
  the app's rules are not built for.
- **Matching:** 14 invoices are wrong. 11 of the 14 errors are a payment suggested for the exact copy of a duplicate
  invoice instead of the original. The two copies cannot be told apart from the documents, so both count as wrong. No
  automatic match was wrong. Of the 86 correct invoices, 14 are invoices without a payment for which nothing was
  predicted; the other 6 invoices without a payment received a wrong suggestion.

## How to read the results

- **The documents are synthetic, so these results may not transfer to real documents.** Real layouts, scan quality and
  wording vary far more. The suppliers, the layouts and the invoice-number styles were all written for this dataset.
- **The figures describe the whole system, not the model alone.** They compare the values the application produced
  before any human correction, the model's answers after the application's own checks against the document text, with
  the ground truth.
- **Small numbers.** There are 10 true duplicate pairs: one pair more or less moves recall by 10 points. Two wrong values
  are too few to say how well confidence scoring catches errors; this run says only that it caught neither.
- **Most matches are suggestions.** Only 18 matches were automatic; the rest of the correct links were suggestions that
  a person approves or rejects. The app is built to suggest when in doubt, because a wrong automatic match is the worst
  error it can make.
- Results can be compared only between runs with the same dataset fingerprint (`dataset_manifest_sha256` in the results
  file) and the same settings.

## Method

### Dataset

[documatch-synthetic v1](../evaluation/dataset/v1/README.md), written by `evaluation/generate_dataset.py` with a fixed
seed. Every supplier, customer, address, account and amount is invented. In short: 100 invoice PDFs from 20 invented
suppliers and 6 templates, of which 30 are scans without a text layer and 4 run over two pages; 5 exact and 5 near
duplicate pairs, plus 11 look-alike invoices that are not duplicates; 20 receipts (12 PDF, 8 JPG); one bank statement
PDF; one transaction listing in Excel. 80 invoices have at least one payment and 20 have none. The dataset's
[README](../evaluation/dataset/v1/README.md), written by the generator, gives every count.

The ground truth (`ground_truth.json`) is written by the same generator, so it cannot drift from the documents.

### Running

The harness runs the real application: upload, OCR, the model, the checks, matching and validation, with the settings
of the app. It works in a temporary workspace with its own database and files, which is deleted afterwards; the user's
batches are never read or changed. Columns of the transaction listing are confirmed as the app suggests them, the one
step a person would otherwise take (in the run above none needed confirming). A run can be started from the command
line or by an admin from the Evaluation page; both use the same code (`backend/app/evaluation/`) and both store the
run so that the Evaluation page shows it.

Each run records the model, prompts, OCR engine, dataset fingerprint, settings, code version, hardware and durations.

### Metrics

All metrics use the application's values **before any human correction**.

| Metric | Definition |
|---|---|
| Invoice number, total amount, invoice date accuracy | Exact match after the app's normalisation, over all 100 invoice documents. Amounts are compared in minor units (pence). A failed or misclassified document counts as wrong |
| Supplier name accuracy | Similarity of the normalised names (`token_sort_ratio`) of at least 90 |
| Duplicate precision and recall | Over unordered pairs of invoice documents flagged as duplicates |
| Matching accuracy | Per invoice: the payments of its automatic match, else of its best suggestion, else none, equal to the truth (also when both are none). Of suggestions with equal scores, the one with the lowest id counts. Exact copies of an invoice count as separate invoices with no payment of their own |
| Matching, pair level | Precision and recall over invoice and payment pairs, and the precision of automatic matches alone |
| Documents needing review | Documents in `NEEDS_REVIEW`, `FAILED` or `MAPPING_REQUIRED` after processing, over all documents. The spec counts only the first two; a column mapping also needs a person (decision D52) |
| Wrong values sent to review | Of the invoices with at least one wrong value, the share that was sent to review |

### What the dataset is built to test

- Different templates, label wording, date and money formats, and invoice-number styles per supplier.
- Scans: rasterised pages with noise and a slight skew; receipts photographed on a desk.
- Duplicates the rules look for (exact re-renders, near-duplicates) and kinds they are not built for (a re-issue under a
  new number, a suffixed number), and look-alike invoices that must not be flagged, such as monthly invoices of the same
  amount.
- Payments that are exact, reduced by a bank fee, split into two parts, or that pay several invoices at once; payments
  in only one of the two sources; and statement lines that pay no invoice.
