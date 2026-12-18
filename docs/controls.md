# Control matrix

Each internal control, the code that enforces it, and the test that would fail if it stopped working.

| Control | Enforced in | Test |
|---|---|---|
| Supplier GSTIN is structurally valid | `gst.gstin_problems` | `test_gst.py::test_generated_gstins_are_valid_and_single_digit_typos_are_caught` |
| Invoice is billed to our GSTIN | `gst.validate_invoice_fields` | `test_gst.py::test_wrong_buyer_gstin` |
| Correct tax head for the place of supply | `gst.validate_invoice_fields` | `test_gst.py::test_igst_on_intra_state_supply_is_wrong_tax_head` |
| Invoice number follows rule 46(b) | `gst.INVOICE_NO_RE` | `test_gst.py::test_invoice_number_rule_46b` |
| Pay only what was ordered and received | `matching.three_way_match` | `test_matching.py` |
| A delivery is billed once | `matching.Ledger` | `test_matching.py::test_cannot_bill_more_than_received_across_invoices` |
| An invoice is processed once | `duplicates.DuplicateRegistry` | `test_duplicates.py` |
| Approvals in order, by role | `approvals.ApprovalRequest` | `test_approvals.py::test_in_order_approval_completes` |
| PO requester cannot approve the invoice | `approvals.ApprovalRequest._check_actor` | `test_approvals.py::test_controls` |
| One person, one step | `approvals.ApprovalRequest._check_actor` | `test_approvals.py::test_controls` |
| Software identities cannot approve | `approvals.Person.is_human` | `test_approvals.py::test_controls` |
| Overrides need a written reason | `approvals.ApprovalRequest.approve` | `test_approvals.py::test_override_needs_reason_and_reject_needs_reason` |
| Only approved invoices can be batched | `payments.PaymentDesk.prepare` | `test_payments.py::test_unapproved_invoice_cannot_be_batched` |
| No release without a human signature | `payments.PaymentDesk.release` | `test_payments.py::test_nothing_moves_without_a_human_signature` |
| Signature covers every payee and amount | `payments.PaymentBatch.digest` | `test_payments.py::test_tampered_batch_and_forged_signature_fail` |
| Preparer cannot authorise | `payments.PaymentDesk.release` | `test_payments.py::test_preparer_cannot_authorise_and_large_batches_need_two` |
| Two signers above ₹10 lakh | `payments.PaymentDesk.dual_control_above` | same test |
| No double payment | `payments.PaymentDesk.paid` | `test_payments.py::test_no_double_payment` |
| Vendor emails are drafts only | `vendor_comms.VendorDraft.status` | `test_pipeline_and_bench.py::test_held_invoice_gets_a_draft_that_is_never_sent` |
| Vouchers balance | `integrations.Posting.balanced` | `test_integrations.py` |
| No defective invoice reaches approval unflagged | whole pipeline | `test_pipeline_and_bench.py::test_no_defective_invoice_goes_straight_to_approval` |
| Unreadable invoices fail closed | `pipeline.APPipeline.process` | `test_pipeline_and_bench.py::test_unseen_layout_is_held_not_paid` |
