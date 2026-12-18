# Integrations

The pipeline produces a `Posting` for every invoice that has no blocking finding: purchases (by department)
and input CGST/SGST/IGST debited, the supplier credited, a round-off line if the invoice rounded to the
rupee. An adapter turns it into the target system's format. Adapters post purchase vouchers or bills only;
none of them create payments.

## Tally Prime / Tally.ERP 9

1. In Tally Prime: F1 (Help) > Settings > Connectivity > Client/Server configuration. Set "TallyPrime acts as"
   to Both or Server and the port to 9000.
2. Create the ledgers the posting names, with exactly these names: `Purchases - Projects` (and one per
   department), `Input CGST`, `Input SGST`, `Input IGST`, `Round Off`, and one ledger per supplier with its
   GSTIN in the ledger's GST details.
3. Post:

```python
from finops.integrations import TallyClient

voucher_id = TallyClient(company="Your Company Name").post_purchase(outcome.posting)
```

`to_tally_xml` builds the `Import Data` envelope. In it, debit amounts are negative with
`ISDEEMEDPOSITIVE` `Yes`, credits positive with `No`, and dates are `YYYYMMDD`. Tally answers with
`CREATED` and `ERRORS` counts; `TallyClient` raises if anything was not created. Use `MockTally` in tests.

For full GST reporting inside Tally the voucher also needs inventory or GST classification details; extend
`to_tally_xml` with `ALLINVENTORYENTRIES.LIST` if you keep stock in Tally.

## Other ERPs

Implement the `ERPAdapter` protocol: one method, `post_purchase(posting) -> str`, idempotent on
(supplier, invoice number) so a retry never creates a second bill.

| ERP | Create a purchase bill with | Idempotency key |
|---|---|---|
| Zoho Books | `POST /books/v3/bills?organization_id=…` with `vendor_id`, `bill_number`, `date`, `line_items` (`account_id`, `rate`, `quantity`, `tax_id`) | `bill_number` per vendor; search `GET /bills?bill_number=` first |
| SAP Business One | Service Layer `POST /b1s/v1/PurchaseInvoices` with `CardCode`, `NumAtCard` (supplier invoice no.), `DocumentLines` linked to the GRPO via `BaseType 20` | `NumAtCard` + `CardCode` |
| Odoo | `account.move` with `move_type='in_invoice'`, `partner_id`, `ref`, `invoice_line_ids` | `ref` + `partner_id` |

Map ledgers to the ERP's accounts and tax codes in the adapter, not in the pipeline. Credentials come from
the environment or a secret manager; never from code or the repository.

## GST portal data (not included)

Checking that a GSTIN is active, or that an invoice appears in your GSTR-2B, needs a GST Suvidha Provider
API. Add it as another check that returns `Finding`s, with BLOCK when the GSTIN is cancelled and REVIEW
when the invoice is not yet in GSTR-2B.
