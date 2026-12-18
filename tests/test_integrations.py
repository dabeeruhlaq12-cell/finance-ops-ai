from dataclasses import replace
from decimal import Decimal
from xml.etree import ElementTree as ET

from finops.integrations import InMemoryERP, MockTally, parse_tally_response, posting_for, to_tally_xml

from .conftest import make_invoice


def test_posting_balances_including_round_off(world):
    inv = make_invoice(world)
    p = posting_for(inv, world["pos"]["PO-2026-1001"])
    assert p.balanced()
    rounded = replace(inv, grand_total=inv.grand_total + Decimal("0.30"))
    p2 = posting_for(rounded, None)
    assert p2.balanced() and any(e.ledger == "Round Off" for e in p2.entries)


def test_tally_xml_sign_convention(world):
    p = posting_for(make_invoice(world, vendor_idx=1), None)
    root = ET.fromstring(to_tally_xml(p, "Acme Event Infra Pvt Ltd"))
    assert root.findtext(".//TALLYREQUEST") == "Import Data"
    entries = root.findall(".//ALLLEDGERENTRIES.LIST")
    party = next(e for e in entries if e.findtext("LEDGERNAME") == p.party)
    assert party.findtext("ISDEEMEDPOSITIVE") == "No" and float(party.findtext("AMOUNT")) > 0
    assert abs(sum(float(e.findtext("AMOUNT")) for e in entries)) < 0.005
    assert any(e.findtext("LEDGERNAME") == "Input IGST" for e in entries)


def test_tally_response_and_mock(world):
    assert parse_tally_response("<RESPONSE><CREATED>1</CREATED><ERRORS>0</ERRORS></RESPONSE>") == (1, 0)
    t = MockTally("Acme")
    t.post_purchase(posting_for(make_invoice(world), None))
    assert len(t.received) == 1


def test_erp_is_idempotent_per_invoice(world):
    erp = InMemoryERP()
    p = posting_for(make_invoice(world), None)
    assert erp.post_purchase(p) == erp.post_purchase(p)
    assert len(erp.vouchers) == 1
