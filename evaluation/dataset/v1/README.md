# DocuMatch synthetic evaluation dataset v1

**Everything here is synthetic.** Every supplier, customer, person, address, VAT number, bank
account and amount was invented by `evaluation/generate_dataset.py`; any likeness to a real business is
accidental. Results measured on these documents may not transfer to real documents.

This file, `ground_truth.json` and `manifest.json` are written by the generator, so every figure
below is counted from the ground truth, not typed by hand. Do not edit the files: change the
generator and run it again.

```
backend\.venv\Scripts\python evaluation\generate_dataset.py [--out evaluation/dataset/v1]
```

Running it again writes byte-identical files (seed 4613; PDFs without creation dates or
random ids; fixed JPEG settings; fixed workbook timestamps). `manifest.json` holds the SHA-256 of
every file.

## Batch

Currency GBP, period 2026-03-01 to 2026-04-30, dates
day-first (DMY).

## Contents (`documents/`)

| What | Count |
|---|---|
| Invoice PDFs (`invoices/`) | 100 |
| Invoice templates | 6: banner 11, boxed 19, classic 22, compact 23, letter 13, modern 12 |
| Invoices rasterised as scans (image only, no text layer) | 30 |
| Invoices of two pages, totals on page 2 | 4 |
| Duplicate pairs: exact re-renders | 5 |
| Duplicate pairs: near-duplicates | 5 |
| Hard negatives: look-alike invoices that are not duplicates (groups) | 11 (4) |
| Receipts (`receipts/`): PDF | 12 |
| Receipts: JPG (of which photographed on a desk) | 8 (6) |
| Bank statement PDF (`bank-statement.pdf`): lines | 111 |
| Transaction listing XLSX (`transaction-listing.xlsx`): lines | 94 |
| Listing lines that are the same payment as a statement line | 92 |
| Payments: exact | 65 |
| Payments: reduced by a bank fee | 5 |
| Payments: one payment for several invoices | 3 |
| Payments: part payments (two per invoice) | 6 |
| Payments only on the statement / only in the listing | 1 / 2 |
| Invoices with at least one payment | 80 |
| Statement lines that pay no invoice (rent, salaries, card spend, fees, credits) | 34 |
| Listing lines that pay no invoice | 16 |
| Credits on the statement | 11 |

Size of `documents/`: 10.7 MB.

## How it was made

- **Suppliers.** 20 invented suppliers, each with its own template, invoice-number
  style (`NW-2026-0042`, `OC/26/0057`, `20417`, `RS0214/26`, ...), label wording ("Invoice No.",
  "Inv #", "Bill number", "Tax invoice no.", "Our invoice", ...), day-first date format
  (`05/03/2026`, `5 March 2026`, `05.03.2026`, `2026-03-05`, `05/03/26`, ...), money format and
  payment terms. Some print a due date, some only their terms. Invoices have VAT at 20 % or 0 %,
  some a discount, some a purchase order or account number, some items over two lines, and
  4 run over two pages with the totals on page 2.
- **Scans.** About 30 % of the invoices were drawn, rendered at 150-170 dpi, rotated up to
  2.2 degrees, blurred, given paper noise and stored as grayscale JPEG pages in a PDF without a
  text layer.
- **Duplicates.** 10 of the 100 invoices repeat another one (`duplicate_pairs`, as
  `[original, copy]`, with a `case`). Exact re-renders, other bytes but the same content: 3
  scanned from paper (`RESCANNED`), 1 exported again (`EXPORTED_AGAIN`), 1 with a "COPY" stamp
  (`COPY_STAMP`). Near-duplicates: re-issued three weeks later under a new number and date with
  the same lines and total (`REISSUED_NEW_NUMBER`); the number with a suffix such as "-A" or "/R"
  (`NUMBER_SUFFIX`); a letter O for a zero (`LETTER_O_FOR_ZERO`); the number without its
  separators (`NUMBER_WITHOUT_SEPARATORS`); the same number re-issued a week later with the
  supplier's name written out (`NAME_WRITTEN_OUT`). A copy has no payment of its own.
- **Hard negatives.** 11 invoices look like duplicates but are not; they are listed in
  `hard_negatives` and never in `duplicate_pairs`, and are paid like other invoices. Three
  monthly series (a van lease, a cleaning contract, a software subscription), each three invoices
  with the same supplier, lines and total, consecutive numbers and one month apart; and two
  suppliers billing the same total on the same day.
- **What the duplicate cases cover, honestly.** The cases were chosen from what happens in
  accounts payable, not from the app's rules. Some are the kinds the app's rules name (a letter
  O for a zero, the same number); others are not, such as a new number and date for the same
  goods, or a suffix on the number, and may well be missed. With 10 true pairs and 11
  look-alikes, precision and recall each rest on few cases: one pair more or less moves recall
  by 10 points. Read them as an indication, not a rate.
- **Payments.** The statement and the listing are two views of one business current account.
  Supplier payments are described as banks print them: with the invoice number, with it
  compacted (`NW20260042`), with only the supplier's name, cut off after 28 characters, in mixed
  case, over two lines, or as a direct debit. Fee-reduced payments are the invoice total less a
  bank fee of £5 to £20 (`fee_minor`). The listing comes from the accounts: the supplier's full
  name, the invoice number as reference (not always), and sometimes the day before the bank's
  date. One direct debit is only on the statement; two late-April payments are only in the
  listing. Rent, salaries, VAT, energy, card spend, bank charges, interest, customer receipts
  (with our own sales invoice numbers) and a supplier refund pay no invoice.
- **Receipts.** 20 till receipts of 10 invented merchants: PDFs, flat
  scans and phone photos (tilted on a desk, uneven light). Those paid with the company card
  (4417) have a card line on the statement (`card_payment_line`); receipts take no part in the
  invoice matching.

## Ground truth (`ground_truth.json`)

Format as in `docs/phase-4-contract.md` section 5.1: amounts in minor units (pence), dates ISO,
paths relative to `documents/`. Values are the ones that were printed. Additions to the contract:
`subtotal_minor` is the amount before VAT (after any discount, shown in `discount_minor`);
invoices also give `pages`, `vat_rate_percent`, `po_number` and `supplier_tax_id`; statement and
listing lines give `balance_minor`, listing lines `reference`; receipts give `capture`
(`pdf`, `scan`, `photo`), `tax_minor`, `receipt_number`, `payment_method` and
`card_payment_line`; payments give `amount_minor` (the money that moved) and `fee_minor`, so that
`amount_minor + fee_minor` equals the sum of the allocations.
