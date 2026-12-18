import datetime as dt
import random
from dataclasses import replace
from decimal import Decimal

from finops.gst import gstin_check_char, gstin_problems, is_valid_gstin, validate_invoice_fields
from finops.models import ExceptionType as E
from finops.synth.generator import corrupt_gstin, make_gstin

from .conftest import TODAY, make_invoice


def types(findings):
    return {f.type for f in findings}


def test_generated_gstins_are_valid_and_single_digit_typos_are_caught():
    rng = random.Random(0)
    for _ in range(500):
        g = make_gstin(rng, rng.choice(["23", "27", "08", "29"]), rng.choice("CFP"), "A")
        assert is_valid_gstin(g), g
        assert not is_valid_gstin(corrupt_gstin(rng, g))


def test_check_char_matches_mod36_definition():
    first14 = "23ZZACA1234B1Z"
    total = 0
    for i, ch in enumerate(first14):
        v = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ".index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    assert gstin_check_char(first14) == "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"[(36 - total % 36) % 36]


def test_gstin_structure_errors():
    assert gstin_problems("") == ["GSTIN is missing"]
    assert "structure" in gstin_problems("23ABC")[0]
    assert any("unknown state code" in p for p in gstin_problems("99ZZACA1234B1Z5"))


def test_clean_intra_state_invoice_passes(world):
    assert validate_invoice_fields(make_invoice(world), world["buyer"], TODAY) == []


def test_clean_inter_state_invoice_passes(world):
    inv = make_invoice(world, vendor_idx=1)
    assert inv.igst > 0 and inv.cgst == 0
    assert validate_invoice_fields(inv, world["buyer"], TODAY) == []


def test_igst_on_intra_state_supply_is_wrong_tax_head(world):
    inv = make_invoice(world)
    wrong = replace(inv, cgst=Decimal("0.00"), sgst=Decimal("0.00"), igst=inv.cgst + inv.sgst)
    assert E.TAX_HEAD_WRONG in types(validate_invoice_fields(wrong, world["buyer"], TODAY))


def test_invoice_number_rule_46b(world):
    assert E.INVOICE_NUMBER_INVALID in types(
        validate_invoice_fields(make_invoice(world, number="MALWA/SUPPLY/2026-27/000123"), world["buyer"], TODAY)
    )
    assert E.INVOICE_NUMBER_INVALID in types(validate_invoice_fields(make_invoice(world, number="INV#42"), world["buyer"], TODAY))
    assert not validate_invoice_fields(make_invoice(world, number="MW/26-27/0042"), world["buyer"], TODAY)


def test_rounding_tolerance_and_real_arithmetic_errors(world):
    inv = make_invoice(world)
    assert not validate_invoice_fields(replace(inv, grand_total=inv.grand_total + Decimal("0.40")), world["buyer"], TODAY)
    assert E.ARITHMETIC_MISMATCH in types(validate_invoice_fields(replace(inv, grand_total=inv.grand_total + 500), world["buyer"], TODAY))


def test_unnotified_rate_and_bad_hsn(world):
    inv = make_invoice(world)
    ln = replace(inv.lines[0], gst_rate=Decimal(16), hsn_sac="76A")
    found = types(validate_invoice_fields(replace(inv, lines=(ln, inv.lines[1])), world["buyer"], TODAY))
    assert {E.GST_RATE_INVALID, E.HSN_MISSING} <= found


def test_dates(world):
    future = replace(make_invoice(world), invoice_date=TODAY + dt.timedelta(days=3))
    assert E.INVOICE_DATE_INVALID in types(validate_invoice_fields(future, world["buyer"], TODAY))
    old = replace(make_invoice(world), invoice_date=TODAY - dt.timedelta(days=700))
    assert E.INVOICE_DATE_INVALID in types(validate_invoice_fields(old, world["buyer"], TODAY))


def test_wrong_buyer_gstin(world):
    inv = make_invoice(world, buyer_gstin=make_gstin(random.Random(9), "27", "C", "B"))
    assert E.BUYER_GSTIN_MISMATCH in types(validate_invoice_fields(inv, world["buyer"], TODAY))
