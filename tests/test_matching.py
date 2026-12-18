from dataclasses import replace
from decimal import Decimal

from finops.matching import Ledger, three_way_match
from finops.models import ExceptionType as E
from finops.models import InvoiceLine

from .conftest import make_invoice


def run(world, inv, ledger=None):
    by_gstin = {v.gstin: v for v in world["vendors"]}
    by_id = {v.vendor_id: v for v in world["vendors"]}
    return three_way_match(inv, world["pos"], world["grns"], by_gstin, by_id, ledger or Ledger())


def types(out):
    return {f.type for f in out.findings}


def test_clean_match(world):
    out = run(world, make_invoice(world))
    assert out.findings == []
    assert out.matched == [(1, Decimal(40)), (2, Decimal(2))]


def test_price_above_tolerance_flagged_and_within_tolerance_not(world):
    inv = make_invoice(world)
    small = replace(inv.lines[0], unit_price=Decimal("1260.00"))  # +0.8%
    big = replace(inv.lines[0], unit_price=Decimal("1350.00"))  # +8%
    assert not types(run(world, replace(inv, lines=(small, inv.lines[1]))))
    assert E.PRICE_VARIANCE in types(run(world, replace(inv, lines=(big, inv.lines[1]))))


def test_cannot_bill_more_than_received_across_invoices(world):
    ledger = Ledger()
    first = run(world, make_invoice(world), ledger)
    ledger.record("PO-2026-1001", first.matched)
    second = run(world, make_invoice(world, number="INV-0043"), ledger)
    assert E.QTY_EXCEEDS_RECEIPT in types(second)


def test_missing_grn_unknown_item_and_unknown_po(world):
    w = dict(world, grns={})
    assert E.GRN_MISSING in types(run(w, make_invoice(world)))
    extra = InvoiceLine("LED wall panel", "8528", Decimal(1), Decimal("15000"), Decimal(18), Decimal("15000.00"), "LED-PNL-P39")
    inv = make_invoice(world)
    assert E.ITEM_NOT_ON_PO in types(run(world, replace(inv, lines=(*inv.lines, extra))))
    assert E.PO_NOT_FOUND in types(run(world, replace(inv, po_number="PO-2026-9999")))


def test_invoice_from_a_vendor_other_than_the_po_vendor(world):
    out = run(world, make_invoice(world, vendor_idx=1))
    assert E.GSTIN_VENDOR_MISMATCH in types(out)


def test_line_matched_by_description_when_code_missing(world):
    inv = make_invoice(world)
    no_code = tuple(replace(ln, item_code="") for ln in inv.lines)
    assert run(world, replace(inv, lines=no_code)).findings == []
