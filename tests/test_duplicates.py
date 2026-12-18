import datetime as dt
from dataclasses import replace

from finops.duplicates import DuplicateRegistry, financial_year, fuzzy_key
from finops.models import ExceptionType as E

from .conftest import make_invoice


def test_financial_year():
    assert financial_year(dt.date(2026, 3, 31)) == 2025
    assert financial_year(dt.date(2026, 4, 1)) == 2026


def test_fuzzy_key_variants_collapse():
    assert fuzzy_key("INV-0042") == fuzzy_key("INV/42") == fuzzy_key("inv 0042") == fuzzy_key("INV-OO42")


def test_exact_and_suspected(world):
    reg = DuplicateRegistry()
    inv = make_invoice(world)
    assert reg.check(inv) == []
    reg.register(inv)
    assert {f.type for f in reg.check(replace(inv, doc_id="T2"))} == {E.DUPLICATE_EXACT}
    assert {f.type for f in reg.check(replace(inv, invoice_number="INV/42", doc_id="T3"))} == {E.DUPLICATE_SUSPECTED}


def test_same_amount_shortly_after_is_suspected_but_next_year_is_not(world):
    reg = DuplicateRegistry()
    inv = make_invoice(world)
    reg.register(inv)
    renumbered = replace(inv, invoice_number="INV-0050", invoice_date=inv.invoice_date + dt.timedelta(days=4))
    assert {f.type for f in reg.check(renumbered)} == {E.DUPLICATE_SUSPECTED}
    next_fy = replace(inv, invoice_date=dt.date(2027, 5, 2))
    assert reg.check(next_fy) == []
