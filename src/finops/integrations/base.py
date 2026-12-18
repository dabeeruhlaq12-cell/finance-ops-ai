"""Accounting posting and the ERP adapter interface.

A ``Posting`` is the double-entry form of an accepted purchase invoice:
debit purchases (or expense) and input tax, credit the vendor. Adapters turn
that into whatever the target system imports. Postings are only produced for
invoices with no blocking findings, and an adapter never creates a payment.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from ..models import Invoice, PurchaseOrder, money


@dataclass(frozen=True)
class Entry:
    ledger: str
    debit: Decimal = Decimal("0.00")
    credit: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class Posting:
    voucher_type: str
    voucher_date: str  # YYYYMMDD
    reference: str  # supplier invoice number
    party: str
    narration: str
    entries: tuple[Entry, ...]

    def balanced(self) -> bool:
        return sum(e.debit for e in self.entries) == sum(e.credit for e in self.entries)


def posting_for(inv: Invoice, po: PurchaseOrder | None, purchase_ledger: str = "Purchases") -> Posting:
    entries = [Entry(purchase_ledger if po is None else f"Purchases - {po.department.title()}", debit=inv.taxable_total)]
    for ledger, amt in (("Input CGST", inv.cgst), ("Input SGST", inv.sgst), ("Input IGST", inv.igst)):
        if amt:
            entries.append(Entry(ledger, debit=amt))
    diff = money(inv.grand_total - inv.taxable_total - inv.tax_total)
    if diff:
        entries.append(Entry("Round Off", debit=diff) if diff > 0 else Entry("Round Off", credit=-diff))
    entries.append(Entry(inv.supplier_name, credit=inv.grand_total))
    date = inv.invoice_date.strftime("%Y%m%d") if inv.invoice_date else ""
    return Posting("Purchase", date, inv.invoice_number, inv.supplier_name, f"Against PO {inv.po_number}; {inv.doc_id}", tuple(entries))


class ERPAdapter(Protocol):
    """What the pipeline needs from an ERP. Implementations: ``InMemoryERP`` (tests), ``TallyAdapter``.

    See docs/integrations.md for Zoho Books, SAP Business One and Odoo wiring.
    """

    def post_purchase(self, posting: Posting) -> str:
        """Create a purchase voucher/bill. Returns the ERP's id. Must be idempotent on (party, reference)."""
        ...


class InMemoryERP:
    def __init__(self) -> None:
        self.vouchers: dict[tuple[str, str], Posting] = {}

    def post_purchase(self, posting: Posting) -> str:
        if not posting.balanced():
            raise ValueError("unbalanced posting")
        key = (posting.party, posting.reference)
        self.vouchers.setdefault(key, posting)
        return "MEM-" + hashlib.sha256("|".join(key).encode()).hexdigest()[:10]
