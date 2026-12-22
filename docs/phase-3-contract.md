# Phase 3 contract

What the engines, the backend services and the frontend agree on. It extends [api-contract.md](api-contract.md) and
[phase-2-contract.md](phase-2-contract.md) and wins where they differ. "Spec" is `Project_1_Technical_Specification.md`;
its sections 9.6 to 9.9 apply unless changed here. Excel and PDF export and the audit page are Phase 4.

## 1. Principles

1. Only the engines (rules) create `AUTO_MATCHED`, only a person creates `APPROVED`. Model output is limited to hints that
   help to find candidates and to explanations; it can never change a status, a score's gates or an amount.
2. Statuses of invoices, receipts and transactions are derived by one function, `recompute_statuses`, and set nowhere else.
3. What a person decided is never undone by the system. What the system decided is worked out again when data changes.

## 2. Engines (`backend/app/engines`, types in `engines/types.py`)

Pure functions, no database, no model calls, deterministic (ties go to the lowest id).

```python
# matching.py
def plan_matches(data: MatchingInput, config: EngineConfig) -> MatchingPlan
def rank_candidates(data: MatchingInput, config: EngineConfig, invoice_id: int) -> tuple[Candidate, ...]
    # For matching by hand: every debit with something left that is a candidate, best first, also rejected ones.
def transactions_to_ask(data: MatchingInput, config: EngineConfig) -> tuple[int, ...]
    # Debits in which rules find neither an invoice number of the batch nor a supplier.
def check_selection(data: MatchingInput, config: EngineConfig, invoice_ids: Sequence[int],
                    transaction_ids: Sequence[int], receipt_ids: Sequence[int]
                    ) -> tuple[tuple[RuleCheck, ...], ScoreBreakdown]          # gates only; for manual matches
# twins.py, similarity.py (names, identifiers in text, counterparties), duplicates.py, suspicious.py
# validation.py
def validate(data: ValidationInput, config: EngineConfig) -> tuple[Finding, ...]
def validate_document(document: DocumentFact, invoice: InvoiceFact | None, currency: str) -> tuple[Finding, ...]
    # The rules that need nothing but the document. `validate` includes them.
```

**Candidates.** Debits only. Foreign currency is never a candidate. A pair in `rejected` is no candidate for
`plan_matches`, alone or in a combination; a rejected combination blocks only itself.

**Identifiers.** An invoice number counts as found only when it stands on its own in the original text: `INV-1` is not in
`INV-12`, `1001` not in `210015`. Separators inside it may differ, except in a number of only digits, which must be printed
as one run of digits: `1234-5678` and the date `10/01/26` are not `12345678` and `100126`. A number of only digits and
fewer than six of them counts only right after "invoice", "inv", "bill" or "#" (also "invoice no."), or when it is the whole
reference; "acct no", "po no", "tel no" and the like never make it count. Otherwise it is too weak for the gate. `identifier_score` is 1.0 when the reference equals the number, 0.7 when it is contained in the
reference or description.

**Supplier similarity.** `token_set_ratio` between the supplier and the description without bank words, numbers and
references. A description that only shares part of the supplier's words ("services") must not score 100, and a name that is
followed by more of a name ("Acme" in "ACME LOGISTICS") scores at most 75; legal suffixes, bank words and purpose words such
as "rent" or "fee" are not more of a name. Payment services in front of a name (PAYPAL \*, Wise, SQ \*) are skipped. The gate
uses the stored text only; hints (`AiHint`) count for finding candidates, ranking and suggestions, at most 70 points of
similarity, but whether a match is automatic is judged on the score without hints, and a hint can only add doubts.
At most 100 payments are compared with one invoice; when more fit, none of them is automatic.

**Automatic only if** all four gates pass, the match is one payment for one invoice, the score reaches
`auto_match_min_score`, both documents are checked, no other candidate **of the invoice and no other invoice for the same
payment** is within `auto_match_min_margin`, and the payment is not a `TRANSACTION_LISTING` line that is missing from a
bank statement covering its date. Ambiguity is judged on all candidates that existed before the first assignment, so
two equal invoices and two equal payments never become automatic because the first pair was assigned. Every condition is
a `RuleCheck` with `is_gate=False`, so that a reviewer sees why a person is needed. Rule names: gates `CURRENCY_EQUAL`,
`AMOUNT_EQUAL`, `DATE_WINDOW`, `IDENTIFIER_OR_SUPPLIER`; conditions `SCORE`, `UNAMBIGUOUS`, `DOCUMENTS_CHECKED`,
`ONE_TO_ONE`, `ON_BANK_STATEMENT`. A missing invoice date fails `DATE_WINDOW`.

**Several payments or invoices.** Both kinds are only suggested. Payments that name the same invoice and together do not
exceed it form one `MANY_TO_ONE` group, also when something is still missing (then `AMOUNT_EQUAL` fails). The search
for one payment and up to five invoices of a supplier stops after 10,000 combinations; several solutions are only used
if the description names exactly one of them. An exact one-to-one match is preferred over a combination.

**Receipts** join a group with an invoice and a payment, never without a payment, and each receipt joins one group.
They add 5 points when their document is checked. They never pass a gate.

**Twins** (spec 9.5.3) are one to one, never of two lines of the same source. The bank statement line takes part, unless the
listing line already is in an approved match and the statement line is not.

**Exceptions.** Types and codes:

| Type | Rule codes | Subject (related) | `dedupe_key` |
|---|---|---|---|
| `DUPLICATE_INVOICE` | `DUP-1`..`DUP-4`, one finding per pair with the first that applies | later invoice (earlier invoice) | `DUP:<lower document id>:<higher document id>` |
| `DUPLICATE_PAYMENT` | `SUS-1`, `SUS-6` | later or extra transaction (other transaction, invoice) | `SUS-1:<id>:<id>`, `SUS-6:<transaction>:<invoice>` |
| `SUSPICIOUS_TRANSACTION` | `SUS-2`, `SUS-3`, `SUS-4`, `SUS-5`, `SUS-7` | transaction; `SUS-5` invoice; `SUS-2`, `SUS-7` transaction (invoice) | `<rule>:<ids>` |
| `AMOUNT_MISMATCH` | `AMT-1` | match group (invoice if there is one) | `AMT:<pair_key>` |
| `ARITHMETIC_MISMATCH` | `ARI-1` invoice (MEDIUM), `ARI-2` statement (HIGH) | document | `<rule>:<document>` |
| `MISSING_PAYMENT`, `MISSING_INVOICE`, `MISSING_RECEIPT` | `MIS-1`, `MIS-2`, `MIS-3` | invoice, transaction, transaction | `<rule>:<document>` or `<rule>:<transaction>` |
| `LOW_CONFIDENCE_EXTRACTION`, `EXTRACTION_FAILED` | `DOC-1`, `DOC-2` | document | `<rule>:<document>` |
| `DATE_ANOMALY`, `CURRENCY_MISMATCH` | `DAT-1`, `CUR-1` | document | `<rule>:<document>` |

- The missing and suspicious rules and `AMT-1` need `has_matching`. Lines that are left out as twins are never subjects.
- A document that says `CANCELLED` is not a failed extraction.
- `MIS-1`: an unmatched invoice is reported when its due date is not after the end of the batch's period, when it has no due
  date, or when the batch has no end date. `MIS-2` and `SUS-4` leave out bank charges and interest.
- `AMT-1` compares the payments of a group with what its invoices still owe after the other automatic and approved groups.
- `SUS-6`: allocations can never exceed an invoice, so a further unallocated debit that names a fully paid invoice is reported.
- `DUP-4` is not reported for two invoices whose numbers clearly differ and whose date or total differs: recurring
  invoices from one template look alike.

## 3. Confidence (`pipelines/confidence.py`)

Spec 9.4.5. `ExtractedField.confidence: float | None`. An `Extractor` always sets it.
`Extractor.needs_review(doc_type, result, threshold)` is true when the Phase 2 rule (D25, D33) says so **or** a critical field
is below the threshold. `document_confidence(...)` gives `documents.overall_confidence`: the lowest critical field; for
statements the same formula with the balances as consistency, at most 0.7 when the model structured the rows. A correction
sets a field to 1.0 and the document's value is worked out again. Documents processed before Phase 3 keep `null`.

## 4. AI assistance (`pipelines/assist.py`)

```python
class MatchAssistant:                                       # built on ChatModel, prompts and schemas in files
    def read_descriptions(self, lines: Sequence[tuple[int, str]]) -> dict[int, AiHint]
    def explain(self, question: MatchQuestion) -> str | None # plain text of at most 600 characters
```

Both may raise `PipelineError`; the run then goes on without them and says so. `explain` gets the invoice, up to three
candidates and up to five earlier approved matches of the supplier in this batch ("RAG concepts", spec 9.6.4) and names the
candidate it prefers. Everything from documents is delimited and neutralised as in Phase 2.

## 5. Database (migration `0003`)

The spec's `matching_runs`, `match_groups`, `match_group_items` and `exceptions`, exactly, plus:

- `bank_transactions.ai_hints_json TEXT`: `{"counterparty", "references", "model_name", "prompt_version"}`; asked once per line and
  dropped when its description or reference changes.
- `batches.data_version INTEGER NOT NULL DEFAULT 0`: increases whenever an invoice, receipt, transaction, or the status of a
  document changes. `matching_runs.data_version INTEGER NOT NULL`. When they differ, the results are out of date.
- Settings `suspicious_rules` (JSON list, default all seven codes) added to those of spec 6.4.

`rule_checks_json`: `[{rule, passed, detail, is_gate}]`. `score_breakdown_json`: the fields of `ScoreBreakdown`.
`match_group_items.allocated_minor` of a receipt is its amount. `details_json` of an exception: `{"message", "evidence"}`.

## 6. Services

**Running matching** (`RUN_MATCHING`, batch-level job, one at a time per batch): ask the model about unclear descriptions → load →
`plan_matches` → store in one transaction, only if `data_version` is still the same, otherwise load again → statuses →
validation with `DUP-4` → explanations, each stored on its own. A group that comes out the same keeps its row and id;
the others are removed or created. The audit log gets only the differences. While Ollama is down everything but the AI
steps still works (`stats.ai_available`). Refused (409 `INVALID_STATE_TRANSITION`) while documents are being processed.

**After every decision** statuses are recomputed and the validation rules run in the same transaction, without `DUP-4`,
whose exceptions then stay as they are.

**Batch status:** `CLOSED`, else `PROCESSING` while there are jobs, else `READY_FOR_REVIEW` once a matching run has
succeeded, else `OPEN`. Uploads are allowed in all but `CLOSED`.

**Exceptions.** A new finding is stored as `OPEN`. One that is no longer found becomes `RESOLVED` (`SYSTEM`) if it was `OPEN`; decided
ones keep their decision. A finding whose stored exception is `RESOLVED`, or was decided on different `evidence`, opens
again. Everything is audited.

**Changing documents that are matched.** Correcting a value that matters for matching, processing again, changing the type
and deleting are refused (409 `INVALID_STATE_TRANSITION`, "unmatch first") while a record of the document is in an `APPROVED` match.
Automatic and suggested matches with a changed record, or whose document needs review again, are removed (automatic ones only
in the second case). Records that are deleted take their matches and exceptions with them; processing again therefore also
forgets rejections. The audit log keeps all of it.

**Settings changes** mark open batches out of date and recompute their statuses.

## 7. API

New error codes: 409 `OVER_ALLOCATION`, `JOB_ALREADY_RUNNING`, `OPEN_EXCEPTIONS`; 422 `RULE_VIOLATION_REQUIRES_JUSTIFICATION`
(`details`: `{field: <rule>, issue: <detail>}`; the envelope keeps `field`, not the spec's `rule`).

```ts
type ReconciliationStatus = "UNMATCHED" | "SUGGESTED" | "PARTIALLY_MATCHED" | "RECONCILED" | "EXCLUDED";
type MatchStatus = "SUGGESTED" | "AUTO_MATCHED" | "APPROVED" | "REJECTED";
type RuleCheck = { rule: string; passed: boolean; detail: string; is_gate: boolean };
type ScoreBreakdown = { amount: number; identifier: number; supplier: number; date: number; receipt: number; total: number };

type InvoiceRow = /* Phase 2 invoice row */ & { reconciliation_status: ReconciliationStatus;
  allocated_minor: number; allocated: string; outstanding_minor: number | null; outstanding: string | null; confidence: number | null };
type ReceiptRow = /* Phase 2 */ & { reconciliation_status: ReconciliationStatus; confidence: number | null };
type BatchTransaction = /* Phase 2 */ & { reconciliation_status: ReconciliationStatus; allocated_minor: number; allocated: string;
  counterparty_name: string | null; twin_of: number | null;       // twin_of: the line that stands for this payment
  ai_hint: { counterparty: string | null; references: string[] } | null };  // what the model read; shown labelled as AI

type MatchInvoice = InvoiceRow & { allocated_here_minor: number; allocated_here: string };
type MatchTransaction = BatchTransaction & { allocated_here_minor: number; allocated_here: string };
type Match = { id: number; batch_id: number; match_type: "ONE_TO_ONE" | "ONE_TO_MANY" | "MANY_TO_ONE"; origin: "ENGINE" | "MANUAL";
  status: MatchStatus; score: number | null; score_breakdown: ScoreBreakdown | null; rule_checks: RuleCheck[];
  all_gates_passed: boolean; ai_rationale: string | null; invoices: MatchInvoice[]; transactions: MatchTransaction[];
  receipts: ReceiptRow[]; difference_minor: number; difference: string;   // payments minus what the invoices owe
  decided_by: UserRef | null; decided_at: string | null; decision_note: string | null; created_at: string };

type Candidate = { transaction: BatchTransaction; remaining_minor: number; remaining: string; checks: RuleCheck[];
  score: ScoreBreakdown; all_gates_passed: boolean; was_rejected: boolean };

type ExceptionStatus = "OPEN" | "APPROVED" | "REJECTED" | "RESOLVED";
type ExceptionRow = { id: number; batch_id: number; exception_type: string; rule_code: string; severity: "LOW" | "MEDIUM" | "HIGH";
  message: string; entity_type: string; entity_id: number; related_entity_type: string | null; related_entity_id: number | null;
  document_id: number | null;                                       // to open the subject, when there is one
  status: ExceptionStatus; resolution_note: string | null; resolved_by: UserRef | null; resolved_at: string | null; created_at: string };
type ExceptionDetail = ExceptionRow & { evidence: Record<string, unknown>; rule_description: string;
  documents: Document[]; invoices: InvoiceRow[]; receipts: ReceiptRow[]; transactions: BatchTransaction[]; match: Match | null };

type MatchingRun = { id: number; status: "RUNNING" | "SUCCEEDED" | "FAILED"; started_by: UserRef | null; started_at: string;
  finished_at: string | null; stats: { auto_matched: number; suggested: number; kept: number; exceptions_open: number;
  ai_available: boolean | null; duration_ms: number } | null };     // ai_available: null when the model was not needed
type BatchSummary = {
  documents: { total: number; by_type: {...}; needs_review: number; failed: number; in_progress: number };
  invoices: { total: number; reconciled: number; suggested: number; partially_matched: number; unmatched: number;
              total_minor: number; total: string; reconciled_minor: number; reconciled: string };        // batch currency only
  transactions: { total: number; debits: number; reconciled: number; suggested: number; partially_matched: number;
                  unmatched_debits: number; twins: number; only_in_statement: number; only_in_listing: number };
  receipts: { total: number; linked: number };
  matches: { auto_matched: number; approved: number; suggested: number; rejected: number };
  exceptions: { open: number; by_type: Record<string, number>; by_severity: Record<string, number> };    // open ones
  matching: { last_run: MatchingRun | null; is_stale: boolean; job: JobOut | null } };                    // job: queued or running
```

In `invoices`, `total` and `reconciled` are counts; the money fields are `total_minor`, `total_amount`, `reconciled_minor` and
`reconciled_amount`. Manual `allocations` are `[{invoice_id, bank_transaction_id, amount_minor}]` (spec 7.3). In `transactions`, twins are counted in `total` and `twins`
only; the two `only_in_…` figures are 0 unless the batch has both sources.

| Method and path | Role | Body / query | Success |
|---|---|---|---|
| GET, PUT `/settings` | admin | all keys of spec 6.4 and `suspicious_rules`; PUT takes any subset | the settings |
| GET `/batches/{id}/summary` | any | | `BatchSummary` |
| GET `/batches/{id}/invoices` | any | + `reconciliation_status` (repeatable), `amount_min`, `amount_max` (`"12.50"`), `date_from`, `date_to` | list of `InvoiceRow` |
| GET `/batches/{id}/receipts` | any | + the same | list of `ReceiptRow` |
| GET `/batches/{id}/transactions` | any | + the same, `include_twins=true` | list; `q` also searches the counterparty |
| POST `/batches/{id}/matching-runs` | reviewer | | 202 `JobOut` |
| POST `/batches/{id}/validation-runs` | reviewer | | 202 `JobOut` |
| GET `/batches/{id}/matches` | any | paging, `status` (repeatable), `q` (supplier, invoice number, description, reference), `amount_min/max`, `date_from/to` (payment), `score_min`, `score_max` | list of `Match`; lowest score first for `SUGGESTED` only, else newest payment first |
| GET `/matches/{id}` | any | | `Match & {candidates: Candidate[]}` (others for its first invoice) |
| GET `/batches/{id}/candidates` | any | `invoice_id` | `Candidate[]`, at most 50 |
| POST `/batches/{id}/matches` | reviewer | `{invoice_ids, bank_transaction_ids, receipt_ids?, allocations?, justification?}` | 201 `Match`, `APPROVED`, `MANUAL` |
| POST `/matches/{id}/approve` | reviewer | `{note?}`; 422 when a gate failed and there is no note | `Match` |
| POST `/matches/{id}/reject` | reviewer | `{note}` | `Match` |
| DELETE `/matches/{id}?status=` | reviewer | `status`: the status the reviewer saw (required); a different current status gives 409 and changes nothing | 204 |
| GET `/batches/{id}/exceptions` | any | paging, `type`, `severity`, `status` (all repeatable), `q` (message) | list; open first, then severity, then newest |
| GET `/exceptions/{id}` | any | | `ExceptionDetail` |
| POST `/exceptions/{id}/approve`, `/reject` | reviewer | `{note}` | `ExceptionDetail` |
| POST `/exceptions/{id}/reopen` | reviewer | `{note}`; only `APPROVED`, `REJECTED` | `ExceptionDetail` |
| POST `/batches/{id}/exceptions/decide` | reviewer | `{ids: number[] (1–200), decision: "APPROVE"\|"REJECT", note}`; all or none | `{decided: number}` |
| POST `/batches/{id}/close` | reviewer | `{acknowledge_open_exceptions?: boolean}`; 409 `OPEN_EXCEPTIONS` when there are some and it is not true | `Batch` |

Also: `Batch` gains `open_exceptions: number`; `Document` gains `overall_confidence: number | null`; `Field.confidence` is a number or null;
`DocumentDetail` gains `open_exceptions: ExceptionRow[]` and `is_in_approved_match: boolean`. Notes: 1–2,000 characters after trimming.
Every change is announced on the event stream as a batch change (`document_id: null`).

**Matches.** `reject` is possible from `SUGGESTED` and `AUTO_MATCHED`. `DELETE` ("Unmatch") turns `AUTO_MATCHED` into `REJECTED` (spec 10.3),
removes an `APPROVED` match so that the pair can be proposed again, and on a `REJECTED` match takes the rejection back; on `SUGGESTED` it is
409. Approving a match, or creating one, removes suggestions that no longer fit. A manual match needs at least one invoice and
one debit, all of this batch and in one currency (amounts are never converted; 400 otherwise), no twins (400), and is
one-to-one, one-to-many or many-to-one (400). Without `allocations` as much as possible is allocated. More than is left on
either side is 409 `OVER_ALLOCATION`. When a gate fails and a justification is given, the `AMOUNT_MISMATCH` exception is stored as already
`APPROVED` with that text; the same goes for approving a suggestion.

## 8. Frontend

Routes: `/batches/:id/reconciliation`, `/batches/:id/match/new?invoice=`, `/batches/:id/exceptions`, `/exceptions/:id`, thresholds on
`/settings`. Batch navigation: Overview, Documents, Data, Reconciliation, Exceptions, Upload.
E2E relies on these names: overview button `Run matching`; reconciliation h1 `Reconciliation`, tabs `Matched`, `Needs approval`,
`Unmatched invoices`, `Unmatched transactions`, `Rejected`; buttons `Approve`, `Reject`, `Unmatch`, `Find match`; manual match h1
`Match by hand`, button `Create match`, text box `Justification`; exceptions h1 `Exceptions`; text box `Note`; dialogs confirm with `Approve`
or `Reject`; settings tab or section `Matching rules`, button `Save settings`. Status words: `Unmatched`, `Suggested`, `Partly paid`, `Reconciled`,
`Matched automatically`, `Approved`, `Rejected`, `Open`, `Resolved`.
Model text is labelled "AI" and looks different from rule results. Shortcuts `A`, `R`, `J`, `K` where a list is reviewed.
