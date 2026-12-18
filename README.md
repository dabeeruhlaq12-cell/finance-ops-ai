# finance-ops-ai

[![CI](https://github.com/dabeeruhlaq12-cell/finance-ops-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/dabeeruhlaq12-cell/finance-ops-ai/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Accounts payable and procurement automation for Indian businesses. It reads supplier invoices, checks them
against GST rules, matches them to the purchase order and goods receipt, catches duplicates, drafts the
email to the vendor when something is wrong, routes the invoice through a multi-level approval chain and
prepares the Tally voucher. It never pays anyone: releasing money needs a signed authorisation from a named
person, and the code is built so the automation cannot produce that signature.

Everything is measured on a synthetic but realistic dataset of invoices, purchase orders and receipts, with
the ground truth kept, so every number below can be reproduced with one command.

## The problem

A mid-sized Indian company paying a few hundred supplier bills a month runs into the same failures:

- **Lost input tax credit.** If the supplier's GSTIN is mistyped, the invoice is billed to the wrong GSTIN,
  or CGST + SGST is charged on an inter-state supply, the credit does not show up in GSTR-2B and the
  company pays the 18% again.
- **Paying for what never arrived.** An invoice for 50 units when the store received 35, or a price above
  the purchase order, gets paid because nobody compared the three documents.
- **Paying twice.** The same bill arrives again by email after a reminder, as `INV/42` instead of `INV-0042`,
  or scanned with an `O` where the `0` was.
- **No audit trail.** Approvals happen on WhatsApp; nobody can show who approved what, or that the person
  who raised the PO did not also approve the bill.

## What it does

| Requirement | Where | How |
|---|---|---|
| Invoice and PO extraction | `extraction/` | A deterministic extractor for common Indian layouts (bordered table, item blocks, Tally print) that repairs scanner errors only where structure proves the fix. An optional Claude extractor with JSON-schema output. |
| GST field validation | `gst.py` | GSTIN structure and mod-36 check digit, state codes, tax head (CGST + SGST vs IGST) from supplier state and place of supply, rate slabs, rule 46(b) invoice numbers, HSN/SAC format, IRN format, line and total arithmetic with rupee round-off. |
| PO, goods receipt and invoice reconciliation | `matching.py` | Line-level three-way match with price tolerance, accepted quantity (received minus rejected), and a ledger of quantity already billed so two invoices cannot both claim one delivery. |
| Duplicate detection | `duplicates.py` | Exact (supplier + number + financial year), fuzzy number (separators, leading zeros, OCR look-alikes) and same-amount-same-week. |
| Vendor communication drafts | `vendor_comms.py` | One email per held invoice listing exactly what the vendor must fix. Status is always `draft`; the library cannot send. |
| Multi-level approvals | `approvals.py` | Amount bands decide the chain; a price variance adds procurement, any override adds the finance controller. Enforces order, segregation of duties and one-person-one-step. |
| Tally and ERP interfaces | `integrations/` | Balanced purchase vouchers, Tally XML import envelopes, an `ERPAdapter` protocol with an in-memory mock, and documented wiring for Zoho Books, SAP Business One and Odoo. |
| Human authorisation before payment | `payments.py` | HMAC-signed authorisation over the exact batch contents by a human `payment_authoriser`; tamper, double-payment, preparer-signs and dual-control checks. |

## How a payment is protected

```
 agent / pipeline                        humans
 ----------------                        ------
 extract, validate, match  ──►  invoice "ready_for_approval"
                                         │
                                         ▼
                                approval chain (ap_clerk → dept_head → …)
                                 · in order · not the PO requester · one step per person
                                         │
 PaymentDesk.prepare(batch)  ◄───────────┘  only APPROVED invoices, never one already paid
          │
          ▼
 Signer.authorise(batch)  ◄── held by the authorisation service, not the agent
          │                   · human identity · payment_authoriser role · not the preparer
          ▼                   · HMAC over every payee, invoice and amount
 PaymentDesk.release  ──►  bank instruction CSV, invoices marked paid
                            · signature verifies · batch unchanged · two signers above ₹10 lakh
```

`finops demo` runs this end to end and shows each refusal: the agent trying to approve, a release with no
signature, the agent trying to sign, and the same batch released twice. The sister project
[agentcheck](https://github.com/dabeeruhlaq12-cell/agentcheck) checks the same two invariants (approval before
payment, no double payment) over agent traces.

## Quickstart

```bash
git clone https://github.com/dabeeruhlaq12-cell/finance-ops-ai
cd finance-ops-ai
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

finops demo                      # 40 invoices: process, approve, sign, release one batch
finops bench                     # the benchmark below; writes results/benchmark-rules.{json,md}
finops generate --n 200 --out data   # the synthetic dataset as text files + labels + masters
pytest && ruff check .
```

The core has no third-party dependencies.

## Results

`finops bench` with the defaults (seed 7): 1,000 invoices in the three layouts the rule extractor was written
for, of which 214 were run through a simulated scanner, and 300 invoices in a fourth layout it has never seen.

| Metric | Known layouts | Unseen layout |
|---|---|---|
| Invoices | 1000 | 300 |
| Processing time per invoice, p50 / p95 | 1.28 / 2.51 ms | 0.11 / 0.16 ms |
| Extraction field accuracy | 99.82% | 7.77% |
| Invoices extracted with every field correct | 99.1% | 0.0% |
| Exception rate (any finding) | 41.5% | 100.0% |
| Straight-through to approval | 58.5% | 0.0% |
| Planted defects caught | 100.0% | 0.0% |
| Defective invoices passed straight through | 0 | 0 |
| Straight-through invoices with a misread key field | 0 | 0 |
| Clean invoices wrongly flagged | 0.68% | 100.0% |
| Cost per invoice (model, see assumptions) | ₹20.61 | ₹46.67 |
| Manual baseline per invoice (assumed) | ₹46.67 | ₹46.67 |

Measured on Python 3.13, one x86-64 core; timings vary by a few tenths of a millisecond between runs. Full output, including per-field accuracy, recall for each of the
14 defect types and precision per exception type, is in [`results/`](results/).

**How to read this honestly**

- **Extraction accuracy on known layouts is an upper bound.** The rule extractor was written alongside those
  three layouts. The unseen-layout column is the realistic picture for a template-based extractor meeting a
  new vendor: it reads almost nothing. What matters is what happens next: every one of those invoices was
  held for a person and none reached approval. Failing closed is the design goal.
- **100% of planted defects caught is expected, not impressive.** The defect checks are deterministic rules
  and the generator plants exactly the defects they test. The informative numbers are the false flags on
  clean invoices (4 of 589, all scanned copies where a line or a tax figure was unreadable) and the two
  scanned invoices whose number was misread (`T-2O26-0240`): both went to review through the misread check
  instead of passing silently.
- **The exception rate reflects the test mix.** About 41% of the generated invoices carry a planted defect so
  that every check is exercised. A real inbox would show a lower rate.
- **Cost is a model.** Time and routing are measured; the rupee figures come from assumptions you should
  replace with your own: an AP executive at ₹350/hour loaded, 0.5 minutes to approve a clean invoice, 6 to
  review one, 8 to hold one and email the vendor, 8 to key in and match one by hand, ₹8 per cloud vCPU-hour.
  With those numbers human time is the entire cost; compute rounds to zero.
- **Claude extraction was not run for these numbers.** From the token counts of these documents, Claude
  Opus 5.5 extraction would add roughly ₹0.7 per invoice in input and output tokens before thinking tokens,
  which are not estimated. To measure it: `pip install -e ".[llm]"`, sign in with `ant auth login` or set
  `ANTHROPIC_API_KEY`, then `finops bench --extractor claude --n 100 --unseen 50`. This calls the paid API.

Method details: [docs/benchmark.md](docs/benchmark.md).

## Using it as a library

```python
from finops.extraction import RuleBasedExtractor
from finops.pipeline import APPipeline

pipe = APPipeline(buyer_gstin, vendors, purchase_orders, goods_receipts, RuleBasedExtractor(), today)
out = pipe.process("DOC-1", invoice_text)

out.result.decision  # "ready_for_approval" | "needs_review" | "on_hold"
out.result.findings  # typed findings with severity and the field they concern
out.result.approval_chain  # e.g. ("ap_clerk", "dept_head", "procurement_head", "finance_controller")
out.draft  # vendor email draft, or None
out.posting  # balanced purchase voucher for Tally/ERP, only when nothing blocks
```

## Integrations

Tally Prime receives vouchers through its XML-over-HTTP interface on port 9000; `to_tally_xml` produces the
import envelope with Tally's sign conventions, and `TallyClient` posts it. Other ERPs implement one method,
`post_purchase(posting) -> id`, which must be idempotent on supplier and invoice number.
See [docs/integrations.md](docs/integrations.md) for Tally setup and for Zoho Books, SAP Business One and Odoo.

## Project layout

```
src/finops/
  models.py           records: vendors, POs, GRNs, invoices, findings
  gst.py              GSTIN, tax head, rates, invoice number, arithmetic
  matching.py         three-way match and billed-quantity ledger
  duplicates.py       exact, fuzzy and same-amount duplicate checks
  approvals.py        policy, approval chain, segregation of duties
  payments.py         batches, human signatures, release controls
  vendor_comms.py     vendor email drafts
  pipeline.py         extract → validate → match → dedupe → route
  extraction/         rule-based and Claude extractors
  integrations/       postings, Tally XML, ERP adapter protocol
  synth/              synthetic data generator and invoice renderers
  bench.py            measurements and report
docs/                 architecture, controls, integrations, benchmark method
tests/                51 tests, no network
```

## Limitations

- Input is text. Scanned PDFs need an OCR step first (Tesseract, a cloud OCR, or Claude reading the PDF
  directly); the scanner simulation here models the errors OCR makes, not image processing.
- GST checks are format and arithmetic checks. Whether a GSTIN is active, and whether the supplier has filed
  GSTR-1 so the credit appears in GSTR-2B, needs a GST Suvidha Provider API, which is not included.
- SEZ supplies, exports, reverse charge, TDS under section 194Q and TCS are out of scope.
- GST rates are configuration (`GstRules.valid_rates`) and the item rates in the generator are illustrative.
- The approval store and payment ledger are in memory. A deployment needs a database with the same
  constraints (unique paid invoice, append-only approval history).
- All data is synthetic. The buyer is "Acme Event Infra Pvt Ltd"; every vendor GSTIN has a valid check digit
  but a PAN starting with `ZZ`, so none can belong to a real taxpayer.

## License

MIT. See [LICENSE](LICENSE).
