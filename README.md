# Ridgeline Quote Desk

## Repository

https://github.com/ThiagoFerraciolli/ridgeline-quote-desk

This repository contains a local, review-only RFQ processing prototype. It reads the six supplied RFQs and three reference CSVs, writes six JSON drafts, and evaluates the three drafts with labeled answer keys. It does not price quotes, check live inventory, issue quotes, or connect to an ERP.

## How to Run

The existing virtual environment uses Python 3.14. Dependencies are Pydantic v2, openpyxl, pypdf, and pytest, as listed in `requirements.txt`. From the repository root:

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python pipeline.py --threshold 0.85
.venv/bin/python -m evaluation.evaluate
.venv/bin/python -m pytest -q
```

The pipeline reads `customers.csv`, `products.csv`, `cross_reference.csv`, and `rfqs/` without modifying them. It writes the six official `outputs/rfq_*.json` filenames, validates each JSON draft before persistence, and prints processed, written, failed, and elapsed counts. One document's failure does not stop the others. `--threshold` accepts a value from 0 to 1; `--catalog-dir`, `--rfq-dir`, and `--output-dir` can point to other locations. The evaluation command reads saved outputs and the three files in `answer_key/`, then writes `evaluation/results.json`. Evaluation is the only implementation that reads answer keys. `evaluation/baseline.json` preserves the pre-correction metrics.

All generated lines have `needs_review: true` and `human_approval_required`. A JSON file is a draft, never an approved quote.

## Approach

**Implemented catalog.** `catalog.py` validates customer IDs, product IDs, positive Decimal list prices, supported units, status, optional dates, unique IDs, replacement references, and cross-reference targets. It indexes all three CSVs once per pipeline run. Conflicting supplier mappings remain multiple candidates. Discontinued products and mapping qualification notes are retained; replacements are never substituted automatically.

**Implemented extraction.** Separate plain-text email, text-bearing PDF, and Excel parsers produce the common Pydantic extraction schema. Original wording, references, quantities, units, specifications, customer evidence, and issues are retained. Unit aliases normalize to catalog units while the original value remains in the note. The forwarded email applies the latest motor and gasket changes once. An Excel "same as above but [size]" line can use the immediately preceding item when the reference is unambiguous; it still requires review. A handwritten PNG returns one explicit `stub` line with a transcription note and mandatory review, with no invented items. Scanned PDFs without extractable text also require manual review.

**Implemented matching.** `ProductMatcher` checks an exact Ridgeline ID, then a supplier cross-reference, then compatible description evidence. It checks specifications, category, units, packaging, status, and mapping notes. An unmapped supplier reference can use a strong, unique description match, with mandatory review. Conflicting supplier mappings, incompatible specifications, weak descriptions, and discontinued products do not become automatic selections. Scores from 0 to 1 have deterministic rationales. The 0.85 threshold adds matching triage; extraction issues and other mandatory review conditions remain active at every threshold. The output `note` preserves original and inferred unit evidence, candidate rationale, and review reasons.

The catalog's `list_price` is reference data and is **not** used to quote. Production pricing, discounts, availability, and inventory must come from authoritative systems at approval time, with source and timestamp recorded. No output here implies stock or a binding price.

## Evaluation

The independent evaluator compares saved outputs with the three labeled RFQs, totaling 19 labeled lines. Extraction accuracy counts correct customer IDs and correct text, quantity, and normalized-unit fields over 60 possible fields. Matching precision is TP/(TP+FP); recall is TP/(TP+FN); F1 is their harmonic mean. Coverage is selected products/19 labeled lines. Review rate is reviewed/labeled output lines. Mandatory compliance is correctly reviewed/key-flagged lines. A wrong selection is both a false positive and a false negative; missing and extra lines are counted explicitly. See `evaluation/results.json` for formulas, denominators, classifications, and per-document counts.

| Metric | Baseline | Current | Absolute change |
|---|---:|---:|---:|
| Extraction accuracy | 95.00% | 100.00% | 5.00 percentage points |
| Matching precision | 100.00% | 100.00% | 0 |
| Matching recall | 76.47% | 94.12% | 17.65 percentage points |
| Matching F1 | 86.67% | 96.97% | 10.30 percentage points |
| Matching coverage | 68.42% | 84.21% | 15.79 percentage points |
| Review rate | 100.00% | 100.00% | 0 |
| Mandatory review compliance | 100.00% | 100.00% | 0 |

Current matching has 16 correct selections from 17 expected products, zero false positives, and one false negative. The unselected discontinued item remains a deliberate human decision. In the latest run, all 29 output lines require human approval. The full suite passed with 48 tests and 6 subtests; all six output files passed the repository's JSON shape check.

| Threshold | Matching triage lines among 19 labeled lines | Universal approval |
|---:|---:|---:|
| 0.70 | 9 | 19 |
| 0.80 | 9 | 19 |
| **0.85** | **9** | **19** |
| 0.90 | 11 | 19 |
| 0.95 | 19 | 19 |

**Selected threshold: 0.85.** It is the highest tested threshold with the minimum observed matching triage workload. Triage prioritizes closer matching review; it does not change product decisions or waive approval. These results cover only three labeled RFQs, so they do not estimate future error rates or performance on scanned, handwritten, or unfamiliar formats.

## Production

### Proposed asynchronous architecture

The following is a proposal, not deployed functionality. Provider and exact US location remain to be selected and contractually verified.

```mermaid
flowchart LR
    A[RFQ ingestion] --> B[Validate type and create idempotency key]
    B --> C[Encrypted US-resident object storage]
    B --> D[Durable ingestion queue]
    D --> E[Extraction workers]
    E --> F[Catalog matching workers]
    F --> G[Schema and business validation]
    G --> H[Encrypted draft persistence]
    H --> I[Human review and correction]
    I --> J[Authoritative ERP pricing and inventory]
    J --> K[Final human approval]
    K --> L[Approved quote delivery]
    E --> M[Retry with backoff]
    F --> M
    G --> M
    M --> D
    M --> N[Dead-letter queue and operator replay]
    B --> O[Unsupported format review]
    O --> I
    I --> P[Versioned labeled evaluation data]
```

**Reliability proposal.** Derive an idempotency key from the source event ID and attachment digest; enforce uniqueness before draft creation and on replay. Process each RFQ independently. Retry transient worker and ERP failures with bounded exponential backoff and jitter; after a configured attempt limit, place the event in a dead-letter queue (DLQ) with the error class and correlation ID. Operators inspect and explicitly replay DLQ items. Malformed or unsupported files go to manual review without invented extraction. Do not retry deterministic validation failures indefinitely. Draft and final approval writes should be idempotent.

**Security proposal.** Keep RFQ content, backups, logs, and subprocessors within contractually verified US data residency. Encrypt objects and databases at rest with managed keys and use TLS in transit. Apply least-privilege service roles, reviewer roles, separation of approval duties, retention limits, and audited access. Store credentials in a secret manager, rotate them, and redact secrets and sensitive customer content from structured logs. Record immutable event IDs, source hashes, parser/catalog versions, reviewer edits, ERP response references, and approval identity/time for auditability. These controls are not present in the local prototype.

**Observability proposal.** Emit structured events with correlation ID, RFQ ID, stage, duration, outcome, attempt number, and error class, without raw RFQ text. Monitor ingestion volume, queue age, stage latency (p50/p95), extraction failures, unmatched and ambiguous rates, review backlog, DLQ depth, ERP errors, and approval turnaround. Alert with a runbook link and affected IDs when DLQ depth exceeds zero, a queue item waits over five minutes, or a stage error rate exceeds 5% for 15 minutes. These are proposed starting thresholds to tune during a pilot, not measured service levels.

**Planning cost estimate, not a vendor quote.** Assume one short document per RFQ, 400 RFQs/week, 52 weeks/year, and 12 months/year: about 1,733 RFQs/month. Assume variable automated cost of USD 0.04/RFQ (USD 0.02 extraction and matching compute, USD 0.005 storage, USD 0.015 queue and telemetry) plus USD 250/month of fixed service and security overhead. This gives about **USD 0.18/RFQ** including allocated fixed overhead and **USD 319/month** at that volume (`1,733 × 0.04 + 250`). These are budget assumptions, not observed bills or provider prices. They exclude human labor, OCR for handwritten/scanned files, ERP fees, taxes, and unusually large attachments. Validate them against vendor quotes and a pilot before budgeting.

**Planning latency, not a measured SLA.** Target 2–15 seconds of automated work for a short text-bearing RFQ, plus 0–30 seconds of queue wait under the assumed load. Human review and approval may take an assumed 5–15 minutes of active work, plus an unbounded business queue wait; handwritten and unsupported files require transcription first. Local CLI elapsed time does not predict production latency.

**Reviewer feedback proposal.** Save every correction as versioned labeled data: source RFQ hash, original draft, corrected extraction and match, reason, reviewer identity, timestamp, and catalog version. Keep it separate from immutable source files and the existing evaluation keys. Curate and approve labels before adding them to a holdout evaluation set; never change matching rules solely to fit a single case.

### Prioritized two-week roadmap

1. **Days 1–2:** Choose and verify US-resident hosting and subprocessors; define retention, access roles, encryption, secrets, and audit requirements.
2. **Days 3–4:** Build authenticated ingestion, encrypted storage, idempotency keys, queue, bounded retries, DLQ, and replay controls.
3. **Day 5:** Containerize extraction workers, validate file types and schemas, and route unsupported files to manual review.
4. **Days 6–7:** Integrate versioned catalog data and authoritative ERP pricing/inventory; test stale data, unavailable stock, and unit conversions.
5. **Day 8:** Build reviewer correction and final approval workflow with immutable audit events and quote issuance gates.
6. **Day 9:** Add dashboards, alerts, failure drills, and security/access tests; create a labeled feedback review process.
7. **Day 10:** Pilot with representative RFQs, measure cost and latency, validate reviewer workload and rollback, then decide whether to release.
