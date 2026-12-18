import datetime as dt
from decimal import Decimal

import pytest

from finops.models import GoodsReceipt, GRNLine, Invoice, InvoiceLine, POLine, PurchaseOrder, Vendor, money
from finops.synth.generator import make_gstin

TODAY = dt.date(2026, 12, 15)


@pytest.fixture
def world():
    import random

    rng = random.Random(1)
    buyer = make_gstin(rng, "23", "C", "A")
    v_mp = Vendor("V1", "Malwa Metal Works", make_gstin(rng, "23", "F", "M"), "23", "a@example.in")
    v_mh = Vendor("V2", "Konkan Fabrics", make_gstin(rng, "27", "C", "K"), "27", "b@example.in")
    po = PurchaseOrder(
        "PO-2026-1001",
        "V1",
        dt.date(2026, 11, 1),
        "projects",
        "u_rhea",
        (
            POLine(1, "ALU-TUBE-6M", "Aluminium tube 6m 50mm", "7608", Decimal(40), Decimal("1250.00"), Decimal(18)),
            POLine(2, "SVC-TRUCK-32FT", "32 ft truck freight per trip", "996511", Decimal(2), Decimal("21000.00"), Decimal(5)),
        ),
    )
    grn = GoodsReceipt("GRN-1", "PO-2026-1001", dt.date(2026, 11, 10), "u_store", (GRNLine(1, Decimal(40)), GRNLine(2, Decimal(2))))
    return {"buyer": buyer, "vendors": [v_mp, v_mh], "pos": {po.po_number: po}, "grns": {po.po_number: [grn]}}


def make_invoice(world, number="INV-0042", vendor_idx=0, pos="23", lines=None, **over) -> Invoice:
    v = world["vendors"][vendor_idx]
    lines = lines or [
        InvoiceLine("Aluminium tube 6m 50mm", "7608", Decimal(40), Decimal("1250.00"), Decimal(18), Decimal("50000.00"), "ALU-TUBE-6M"),
        InvoiceLine(
            "32 ft truck freight per trip", "996511", Decimal(2), Decimal("21000.00"), Decimal(5), Decimal("42000.00"), "SVC-TRUCK-32FT"
        ),
    ]
    taxable = money(sum(ln.taxable_value for ln in lines))
    tax = money(sum(ln.taxable_value * ln.gst_rate / 100 for ln in lines))
    if v.state_code == pos:
        cgst, sgst, igst = money(tax / 2), money(tax - money(tax / 2)), Decimal("0.00")
    else:
        cgst, sgst, igst = Decimal("0.00"), Decimal("0.00"), tax
    inv = Invoice(
        number,
        dt.date(2026, 11, 12),
        v.name,
        v.gstin,
        world["buyer"],
        pos,
        "PO-2026-1001",
        tuple(lines),
        taxable,
        cgst,
        sgst,
        igst,
        money(taxable + tax),
        doc_id="T1",
    )
    from dataclasses import replace

    return replace(inv, **over)
