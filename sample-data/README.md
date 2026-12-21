# Sample data

Synthetic demo documents: 20 invoices, 5 receipts, a bank statement and an Excel transaction listing.
Every name, address, account and number is invented. Never add real financial documents here.

- `scripts/generate_sample_data.py` creates the files; the result is always the same.
- `expected.json` says what each document contains.
- `scripts/try_sample_data.py` processes the set and compares the results. It is a working check, not an evaluation.

Four invoices and one receipt are simulated scans. For the reconciliation phase the set also contains: three unpaid
invoices, one of which is a copy of an earlier invoice, a payment reduced by a bank fee, one payment for two
invoices, payments without an invoice, and lines that are only in the statement.
