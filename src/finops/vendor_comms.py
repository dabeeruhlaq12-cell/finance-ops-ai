"""Vendor communication drafts.

When an invoice is held, the vendor needs to know exactly what to fix. These
drafts are generated from the findings, one paragraph per issue, in plain
business English. They are drafts: ``status`` is always ``"draft"`` and this
module has no way to send anything. A person reviews and sends from their own
mail client, or an integration with an explicit human "send" step does.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import ExceptionType, Finding, Invoice, Vendor

E = ExceptionType

_ASK: dict[ExceptionType, str] = {
    E.GSTIN_INVALID: "The GSTIN on the invoice does not pass the GSTIN check. Please reissue the invoice with your correct GSTIN.",
    E.GSTIN_VENDOR_MISMATCH: "The GSTIN on the invoice is different from the one we hold for you. Please confirm which registration this supply is from.",
    E.BUYER_GSTIN_MISMATCH: "The invoice is billed to a GSTIN that is not ours. Please reissue it to our GSTIN so the credit shows in our GSTR-2B.",
    E.TAX_HEAD_WRONG: "The tax type does not match the place of supply (CGST + SGST within a state, IGST across states). Please reissue with the correct tax.",
    E.GST_RATE_INVALID: "The GST rate on a line does not match the agreed rate. Please check the rate and reissue if needed.",
    E.ARITHMETIC_MISMATCH: "The totals on the invoice do not add up. Please check the line amounts and totals.",
    E.INVOICE_NUMBER_INVALID: "The invoice number is longer than 16 characters or uses characters GST rules do not allow. Please reissue with a valid number.",
    E.INVOICE_DATE_INVALID: "The invoice date needs a check. Please confirm the date of supply.",
    E.HSN_MISSING: "An HSN/SAC code is missing. Please add it to each line.",
    E.PO_NOT_FOUND: "We could not find the purchase order quoted on the invoice. Please share the correct PO number.",
    E.GRN_MISSING: "We have no goods receipt for this order yet. We will process the invoice once delivery is recorded; please share the delivery challan if delivery is complete.",
    E.QTY_EXCEEDS_RECEIPT: "The quantity billed is more than we have received. Please bill only the delivered quantity, or send a credit note for the difference.",
    E.PRICE_VARIANCE: "A unit price is higher than on our purchase order. Please confirm the PO price or share the approved revision.",
    E.ITEM_NOT_ON_PO: "The invoice includes an item that is not on the purchase order. Please bill it against the correct PO.",
    E.DUPLICATE_EXACT: "We have already received this invoice. No action is needed unless you meant to send a different one.",
    E.DUPLICATE_SUSPECTED: "This looks like an invoice we have already received. Please confirm whether it is a new bill.",
    E.VENDOR_UNKNOWN: "We could not match the supplier details to our vendor records. Please confirm your registered name and GSTIN.",
    E.EXTRACTION_INCOMPLETE: "Some details on the invoice were not readable. Please send a clear digital copy.",
}


@dataclass(frozen=True)
class VendorDraft:
    to: str
    subject: str
    body: str
    status: str = "draft"  # never "sent": sending is a human step outside this library


def draft_for(invoice: Invoice, vendor: Vendor | None, findings: list[Finding], sender: str = "Accounts Payable") -> VendorDraft | None:
    """One email draft listing what the vendor must fix. None when nothing needs the vendor."""
    internal_only = {E.GRN_MISSING} if len(findings) > 1 else set()
    asks = []
    for f in findings:
        text = _ASK.get(f.type)
        if text and f.type not in internal_only and text not in asks:
            asks.append(text)
    if not asks:
        return None
    name = vendor.name if vendor else invoice.supplier_name
    to = vendor.email if vendor else ""
    lines = [
        f"Dear {name} team,",
        "",
        f"We have received invoice {invoice.invoice_number} dated {invoice.invoice_date} for Rs. {invoice.grand_total:,.2f} "
        f"against PO {invoice.po_number or '(not quoted)'}. Before we can process it:",
        "",
    ]
    lines += [f"{i}. {a}" for i, a in enumerate(asks, 1)]
    lines += ["", "Thank you,", sender]
    return VendorDraft(to, f"Invoice {invoice.invoice_number}: information needed before payment", "\n".join(lines))
