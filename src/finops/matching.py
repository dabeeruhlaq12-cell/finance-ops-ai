"""Three-way match: purchase order, goods receipt (GRN) and invoice.

The rule a controller would state: pay for what we ordered, at the price we
agreed, and only for what we actually received and have not already paid for.

Each invoice line is tied to a PO line by item code, falling back to an exact
match on normalised description. Quantities are checked against accepted GRN
quantity minus quantity already billed on earlier invoices, so two invoices
for one delivery cannot both pass.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from .models import (
    ExceptionType,
    Finding,
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    POLine,
    PurchaseOrder,
    Severity,
    Vendor,
)


@dataclass(frozen=True)
class MatchTolerance:
    price_pct: Decimal = Decimal("1.0")  # unit price may exceed PO by this percent
    price_abs: Decimal = Decimal("1.00")  # or by this many rupees, whichever is larger
    qty: Decimal = Decimal("0")  # no over-billing on quantity by default


@dataclass
class Ledger:
    """Quantity already billed per (PO, line). The AP system's memory between invoices."""

    billed: dict[tuple[str, int], Decimal] = field(default_factory=lambda: defaultdict(Decimal))

    def record(self, po_number: str, matched: Iterable[tuple[int, Decimal]]) -> None:
        for line_no, qty in matched:
            self.billed[(po_number, line_no)] += qty


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _find_po_line(inv_line: InvoiceLine, po: PurchaseOrder) -> POLine | None:
    if inv_line.item_code:
        for pl in po.lines:
            if pl.item_code == inv_line.item_code:
                return pl
    key = _norm(inv_line.description)
    for pl in po.lines:
        if _norm(pl.description) == key:
            return pl
    return None


@dataclass
class MatchOutcome:
    findings: list[Finding]
    matched: list[tuple[int, Decimal]]  # (po_line_no, qty) to record once the invoice is accepted


def three_way_match(
    inv: Invoice,
    pos: Mapping[str, PurchaseOrder],
    grns_by_po: Mapping[str, list[GoodsReceipt]],
    vendors_by_gstin: Mapping[str, Vendor],
    vendors_by_id: Mapping[str, Vendor],
    ledger: Ledger,
    tol: MatchTolerance | None = None,
) -> MatchOutcome:
    tol = tol or MatchTolerance()
    out: list[Finding] = []
    matched: list[tuple[int, Decimal]] = []

    vendor = vendors_by_gstin.get(inv.supplier_gstin)
    if vendor is None:
        out.append(
            Finding(
                ExceptionType.VENDOR_UNKNOWN, Severity.BLOCK, f"No vendor in the master has GSTIN {inv.supplier_gstin}", "supplier_gstin"
            )
        )

    po = pos.get(inv.po_number)
    if po is None:
        out.append(Finding(ExceptionType.PO_NOT_FOUND, Severity.BLOCK, f"PO {inv.po_number or '(blank)'} not found", "po_number"))
        return MatchOutcome(out, matched)

    po_vendor = vendors_by_id.get(po.vendor_id)
    if po_vendor is not None and po_vendor.gstin != inv.supplier_gstin:
        out.append(
            Finding(
                ExceptionType.GSTIN_VENDOR_MISMATCH,
                Severity.BLOCK,
                f"PO {po.po_number} was raised on {po_vendor.name} ({po_vendor.gstin}), invoice is from {inv.supplier_gstin}",
                "supplier_gstin",
            )
        )

    accepted: dict[int, Decimal] = defaultdict(Decimal)
    grns = grns_by_po.get(po.po_number, [])
    for grn in grns:
        for gl in grn.lines:
            accepted[gl.po_line_no] += gl.qty_accepted
    if not grns:
        out.append(
            Finding(
                ExceptionType.GRN_MISSING,
                Severity.BLOCK,
                f"No goods receipt or service entry is recorded against PO {po.po_number}",
                "po_number",
            )
        )

    for i, il in enumerate(inv.lines, 1):
        pl = _find_po_line(il, po)
        if pl is None:
            out.append(
                Finding(
                    ExceptionType.ITEM_NOT_ON_PO, Severity.BLOCK, f"Line {i} ({il.description}) is not on PO {po.po_number}", f"lines[{i}]"
                )
            )
            continue
        if grns:
            open_qty = accepted[pl.line_no] - ledger.billed[(po.po_number, pl.line_no)]
            if il.qty > open_qty + tol.qty:
                out.append(
                    Finding(
                        ExceptionType.QTY_EXCEEDS_RECEIPT,
                        Severity.BLOCK,
                        f"Line {i} bills {il.qty} of {pl.item_code}; received and not yet billed: {max(open_qty, Decimal(0))}",
                        f"lines[{i}].qty",
                    )
                )
        allowed = max(pl.unit_price * tol.price_pct / 100, tol.price_abs)
        if il.unit_price - pl.unit_price > allowed:
            pct = (il.unit_price - pl.unit_price) / pl.unit_price * 100 if pl.unit_price else Decimal(0)
            out.append(
                Finding(
                    ExceptionType.PRICE_VARIANCE,
                    Severity.REVIEW,
                    f"Line {i} {pl.item_code}: invoiced at {il.unit_price}, PO price {pl.unit_price} (+{pct:.1f}%)",
                    f"lines[{i}].unit_price",
                )
            )
        if il.gst_rate != pl.gst_rate:
            out.append(
                Finding(
                    ExceptionType.GST_RATE_INVALID,
                    Severity.REVIEW,
                    f"Line {i} {pl.item_code}: GST {il.gst_rate}% on invoice, {pl.gst_rate}% on PO",
                    f"lines[{i}].gst_rate",
                )
            )
        matched.append((pl.line_no, il.qty))
    return MatchOutcome(out, matched)
