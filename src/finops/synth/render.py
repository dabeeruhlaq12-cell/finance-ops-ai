"""Render invoices as the plain text an OCR or PDF-to-text step produces.

Three layouts imitate what an Indian AP inbox actually receives: a bordered
table export, a vertical "item block" layout typical of small-vendor billing
apps, and a Tally-style print. ``ocr_noise`` adds the errors a scanner makes
(``0`` read as ``O``, stray spacing, label case changes) at a given rate.
"""

from __future__ import annotations

import random
from decimal import Decimal

from ..gst import STATE_CODES
from ..models import Invoice

_TO_LETTER = {"0": "O", "1": "I", "5": "S", "8": "B"}


def inr(amount: Decimal) -> str:
    """Format with Indian digit grouping: 12,34,567.89."""
    sign = "-" if amount < 0 else ""
    whole, frac = f"{abs(amount):.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}{whole}.{frac}"


def _qty(q: Decimal) -> str:
    return f"{q:f}".rstrip("0").rstrip(".") if "." in f"{q:f}" else f"{q:f}"


def _rate(r: Decimal) -> str:
    return _qty(r)


def render_table(inv: Invoice, supplier_addr: str, buyer_name: str) -> str:
    d = inv.invoice_date
    out = [
        "TAX INVOICE",
        inv.supplier_name,
        supplier_addr,
        f"GSTIN: {inv.supplier_gstin}",
        f"Invoice No: {inv.invoice_number}        Date: {d.strftime('%d-%m-%Y') if d else ''}",
        f"Bill To: {buyer_name}    GSTIN: {inv.buyer_gstin}",
        f"Place of Supply: {inv.place_of_supply} - {STATE_CODES.get(inv.place_of_supply, '')}",
        f"PO Ref: {inv.po_number}",
        "",
        "Sr | Item Code | Description | HSN/SAC | Qty | Rate | GST% | Taxable Value",
    ]
    for i, ln in enumerate(inv.lines, 1):
        out.append(
            f"{i} | {ln.item_code} | {ln.description} | {ln.hsn_sac} | {_qty(ln.qty)} | {inr(ln.unit_price)} | "
            f"{_rate(ln.gst_rate)} | {inr(ln.taxable_value)}"
        )
    out += [
        "",
        f"Taxable Value: {inr(inv.taxable_total)}",
        f"CGST: {inr(inv.cgst)}",
        f"SGST: {inr(inv.sgst)}",
        f"IGST: {inr(inv.igst)}",
        f"Grand Total: Rs. {inr(inv.grand_total)}",
    ]
    if inv.irn:
        out.append(f"IRN: {inv.irn}")
    out.append("This is a computer generated invoice.")
    return "\n".join(out)


def render_blocks(inv: Invoice, supplier_addr: str, buyer_name: str) -> str:
    d = inv.invoice_date
    out = [
        f"{inv.supplier_name.upper()}",
        supplier_addr,
        f"Supplier GSTIN/UIN : {inv.supplier_gstin}",
        "---------------- INVOICE ----------------",
        f"Bill No.  : {inv.invoice_number}",
        f"Dated     : {d.strftime('%d/%m/%Y') if d else ''}",
        f"Buyer's Order No. : {inv.po_number}",
        f"Billed to : {buyer_name}",
        f"Buyer GSTIN : {inv.buyer_gstin}",
        f"State Code (Place of Supply) : {inv.place_of_supply}",
        "",
    ]
    for i, ln in enumerate(inv.lines, 1):
        out.append(f"Item {i}: {ln.item_code} - {ln.description}")
        out.append(
            f"   HSN {ln.hsn_sac}   Qty {_qty(ln.qty)} @ {inr(ln.unit_price)}   GST {_rate(ln.gst_rate)}%   Amount {inr(ln.taxable_value)}"
        )
    out += [
        "",
        f"Sub Total        {inr(inv.taxable_total)}",
    ]
    if inv.igst:
        out.append(f"Add: IGST        {inr(inv.igst)}")
    else:
        out.append(f"Add: CGST        {inr(inv.cgst)}")
        out.append(f"Add: SGST        {inr(inv.sgst)}")
    out.append(f"Invoice Total    {inr(inv.grand_total)}")
    if inv.irn:
        out.append(f"IRN {inv.irn}")
    return "\n".join(out)


def render_tally(inv: Invoice, supplier_addr: str, buyer_name: str) -> str:
    d = inv.invoice_date
    out = [
        "Tax Invoice",
        f"{inv.supplier_name}",
        supplier_addr,
        f"GSTIN/UIN: {inv.supplier_gstin}",
        f"Invoice No.: {inv.invoice_number}",
        f"Dated: {d.strftime('%d-%b-%y') if d else ''}",
        f"Buyer's Order No.: {inv.po_number}",
        f"Buyer (Bill to): {buyer_name}",
        f"GSTIN/UIN: {inv.buyer_gstin}",
        f"Place of Supply: {STATE_CODES.get(inv.place_of_supply, '')}, Code : {inv.place_of_supply}",
        "",
        "Sl  Description of Goods  HSN/SAC  GST Rate  Quantity  Rate  Amount",
    ]
    for i, ln in enumerate(inv.lines, 1):
        out.append(
            f"{i}  {ln.description} ({ln.item_code})  {ln.hsn_sac}  {_rate(ln.gst_rate)} %  {_qty(ln.qty)} Nos  "
            f"{inr(ln.unit_price)}  {inr(ln.taxable_value)}"
        )
    out.append(f"    Total  {inr(inv.taxable_total)}")
    if inv.igst:
        out.append(f"    IGST  {inr(inv.igst)}")
    else:
        out.append(f"    CGST  {inr(inv.cgst)}")
        out.append(f"    SGST  {inr(inv.sgst)}")
    out.append(f"    Amount Chargeable (in words): INR {inr(inv.grand_total)} Only")
    if inv.irn:
        out.append(f"IRN: {inv.irn}")
    out.append("E. & O.E")
    return "\n".join(out)


def render_compact(inv: Invoice, supplier_addr: str, buyer_name: str) -> str:
    """A layout the rule-based extractor was not written for. Used as a held-out test."""
    d = inv.invoice_date
    out = [
        "INVOICE",
        f"From: {inv.supplier_name}  |  GST No. {inv.supplier_gstin}",
        f"To: {buyer_name}  |  GST No. {inv.buyer_gstin}",
        f"Inv # {inv.invoice_number}   Inv Date {d.strftime('%d %b %Y') if d else ''}   Our Ref {inv.po_number}",
        f"Supply State: {STATE_CODES.get(inv.place_of_supply, '')}",
        "Code / Particulars / HSN / Qty / Price / Tax / Value",
    ]
    for ln in inv.lines:
        out.append(
            f"{ln.item_code} / {ln.description} / {ln.hsn_sac} / {_qty(ln.qty)} / {inr(ln.unit_price)} / {_rate(ln.gst_rate)}% / {inr(ln.taxable_value)}"
        )
    out.append(f"Net {inr(inv.taxable_total)}   Tax {inr(inv.tax_total)}   Payable {inr(inv.grand_total)}")
    return "\n".join(out)


LAYOUTS = {"table": render_table, "blocks": render_blocks, "tally": render_tally, "compact": render_compact}
SEEN_LAYOUTS = ("table", "blocks", "tally")


def ocr_noise(text: str, rng: random.Random, rate: float) -> str:
    """Corrupt roughly ``rate`` of lines the way a scanner does. Labels and values both suffer."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if not line or rng.random() >= rate:
            continue
        kind = rng.choice(("digit_letter", "spacing", "case"))
        if kind == "digit_letter":
            spots = [j for j, ch in enumerate(line) if ch in _TO_LETTER]
            if spots:
                j = rng.choice(spots)
                line = line[:j] + _TO_LETTER[line[j]] + line[j + 1 :]
        elif kind == "spacing":
            line = line.replace(": ", " :  ", 1).replace("  ", "   ", 1)
        else:
            line = line.lower() if rng.random() < 0.5 else line.upper()
        lines[i] = line
    return "\n".join(lines)
