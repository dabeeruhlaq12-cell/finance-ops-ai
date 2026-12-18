import datetime as dt
from dataclasses import replace
from decimal import Decimal

import pytest

from finops.approvals import ApprovalRequest, Person
from finops.payments import PaymentDesk, PaymentError, PaymentLine, Signer

KEY = b"k" * 32
NOW = dt.datetime(2026, 12, 15, 12, 0)
PEOPLE = {
    "u_nisha": Person("u_nisha", "Nisha", frozenset({"payment_authoriser"})),
    "u_cfo": Person("u_cfo", "Farhan", frozenset({"payment_authoriser"})),
    "u_asha": Person("u_asha", "Asha", frozenset({"ap_clerk"})),
    "agent": Person("agent", "AP agent", frozenset({"payment_authoriser"}), is_human=False),
}


def approved(doc_id, amount):
    req = ApprovalRequest(doc_id, Decimal(amount), ("ap_clerk",), "u_x")
    req.approve(PEOPLE["u_asha"], NOW)
    return req, PaymentLine(doc_id, f"INV-{doc_id}", "Malwa Metal Works", "23ZZFCM0001A1ZX", Decimal(amount), dt.date(2026, 12, 20))


def desk():
    return PaymentDesk(KEY, PEOPLE)


def test_nothing_moves_without_a_human_signature():
    d = desk()
    batch = d.prepare("B1", "agent", [approved("D1", "1000")])
    with pytest.raises(PaymentError, match="No human"):
        d.release(batch, [])
    with pytest.raises(PaymentError, match="not a human"):
        Signer(KEY).authorise(batch, PEOPLE["agent"], NOW)
    csv_text = d.release(batch, [Signer(KEY).authorise(batch, PEOPLE["u_nisha"], NOW)])
    assert "D1" in csv_text and "1000.00" in csv_text


def test_unapproved_invoice_cannot_be_batched():
    req, line = approved("D1", "1000")
    pending = ApprovalRequest("D2", Decimal(5), ("ap_clerk",), "u_x")
    with pytest.raises(PaymentError, match="not approved"):
        desk().prepare("B1", "agent", [(req, line), (pending, replace(line, doc_id="D2"))])


def test_tampered_batch_and_forged_signature_fail():
    d = desk()
    batch = d.prepare("B1", "agent", [approved("D1", "1000")])
    auth = Signer(KEY).authorise(batch, PEOPLE["u_nisha"], NOW)
    tampered = replace(batch, lines=(replace(batch.lines[0], amount=Decimal("1001.00")),))
    with pytest.raises(PaymentError, match="changed after"):
        d.release(tampered, [auth])
    forged = Signer(b"x" * 32).authorise(batch, PEOPLE["u_nisha"], NOW)
    with pytest.raises(PaymentError, match="does not verify"):
        d.release(batch, [forged])


def test_preparer_cannot_authorise_and_large_batches_need_two():
    d = desk()
    batch = d.prepare("B1", "u_nisha", [approved("D1", "1000")])
    with pytest.raises(PaymentError, match="prepared"):
        d.release(batch, [Signer(KEY).authorise(batch, PEOPLE["u_nisha"], NOW)])
    big = d.prepare("B2", "agent", [approved("D2", "1500000")])
    one = Signer(KEY).authorise(big, PEOPLE["u_nisha"], NOW)
    with pytest.raises(PaymentError, match="two different"):
        d.release(big, [one, one])
    d.release(big, [one, Signer(KEY).authorise(big, PEOPLE["u_cfo"], NOW)])


def test_no_double_payment():
    d = desk()
    item = approved("D1", "1000")
    batch = d.prepare("B1", "agent", [item])
    auth = Signer(KEY).authorise(batch, PEOPLE["u_nisha"], NOW)
    d.release(batch, [auth])
    with pytest.raises(PaymentError, match="paid twice"):
        d.release(batch, [auth])
    with pytest.raises(PaymentError, match="already paid"):
        d.prepare("B2", "agent", [item])
    twice = d.prepare("B3", "agent", [approved("D9", "10")])
    twice = replace(twice, lines=twice.lines * 2)
    with pytest.raises(PaymentError, match="paid twice"):
        d.release(twice, [Signer(KEY).authorise(twice, PEOPLE["u_nisha"], NOW)])


def test_short_keys_rejected():
    with pytest.raises(ValueError):
        Signer(b"short")
