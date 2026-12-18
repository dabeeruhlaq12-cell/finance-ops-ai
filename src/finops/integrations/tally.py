"""Tally Prime / Tally.ERP 9 integration over Tally's XML-over-HTTP interface.

Tally listens on ``http://localhost:9000`` when "Enable ODBC/HTTP" is on
(F1 > Settings > Connectivity in Tally Prime). Posting an ``Import Data``
envelope with ``REPORTNAME`` ``Vouchers`` creates vouchers; Tally replies with
``<CREATED>``/``<ERRORS>`` counts. Conventions in that XML that trip people up:

* Debits carry a negative ``AMOUNT`` and ``ISDEEMEDPOSITIVE`` ``Yes``; credits
  are positive with ``No``.
* Dates are ``YYYYMMDD``.
* Every ledger named must already exist in the company, with exactly that name.

``to_tally_xml`` is pure and unit-tested. ``TallyClient`` is the thin HTTP
wrapper; it is not exercised in CI because it needs a running Tally.
"""

from __future__ import annotations

import urllib.request
from xml.etree import ElementTree as ET

from .base import Posting


def to_tally_xml(posting: Posting, company: str) -> str:
    env = ET.Element("ENVELOPE")
    hdr = ET.SubElement(env, "HEADER")
    ET.SubElement(hdr, "TALLYREQUEST").text = "Import Data"
    body = ET.SubElement(ET.SubElement(env, "BODY"), "IMPORTDATA")
    desc = ET.SubElement(body, "REQUESTDESC")
    ET.SubElement(desc, "REPORTNAME").text = "Vouchers"
    ET.SubElement(ET.SubElement(desc, "STATICVARIABLES"), "SVCURRENTCOMPANY").text = company
    msg = ET.SubElement(ET.SubElement(body, "REQUESTDATA"), "TALLYMESSAGE", {"xmlns:UDF": "TallyUDF"})
    v = ET.SubElement(msg, "VOUCHER", {"VCHTYPE": posting.voucher_type, "ACTION": "Create"})
    ET.SubElement(v, "DATE").text = posting.voucher_date
    ET.SubElement(v, "VOUCHERTYPENAME").text = posting.voucher_type
    ET.SubElement(v, "REFERENCE").text = posting.reference
    ET.SubElement(v, "PARTYLEDGERNAME").text = posting.party
    ET.SubElement(v, "NARRATION").text = posting.narration
    for e in posting.entries:
        le = ET.SubElement(v, "ALLLEDGERENTRIES.LIST")
        ET.SubElement(le, "LEDGERNAME").text = e.ledger
        is_debit = e.debit > 0
        ET.SubElement(le, "ISDEEMEDPOSITIVE").text = "Yes" if is_debit else "No"
        ET.SubElement(le, "AMOUNT").text = f"{-e.debit:.2f}" if is_debit else f"{e.credit:.2f}"
    return ET.tostring(env, encoding="unicode")


def parse_tally_response(xml_text: str) -> tuple[int, int]:
    """Return (created, errors) from Tally's import response."""
    root = ET.fromstring(xml_text)

    def num(tag: str) -> int:
        el = root.find(f".//{tag}")
        return int(el.text) if el is not None and el.text and el.text.strip().isdigit() else 0

    return num("CREATED"), num("ERRORS")


class TallyClient:
    def __init__(self, company: str, url: str = "http://localhost:9000", timeout: float = 15.0) -> None:
        self.company, self.url, self.timeout = company, url, timeout

    def post_purchase(self, posting: Posting) -> str:
        if not posting.balanced():
            raise ValueError("unbalanced posting")
        data = to_tally_xml(posting, self.company).encode("utf-8")
        req = urllib.request.Request(self.url, data=data, headers={"Content-Type": "text/xml"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            created, errors = parse_tally_response(resp.read().decode("utf-8", "replace"))
        if errors or not created:
            raise RuntimeError(f"Tally rejected voucher {posting.reference}: created={created} errors={errors}")
        return f"TALLY:{posting.party}:{posting.reference}"


class MockTally:
    """Accepts envelopes like Tally does and checks they balance. For tests and demos."""

    def __init__(self, company: str) -> None:
        self.company = company
        self.received: list[str] = []

    def post_purchase(self, posting: Posting) -> str:
        xml_text = to_tally_xml(posting, self.company)
        root = ET.fromstring(xml_text)
        total = sum(float(a.text or 0) for a in root.iter("AMOUNT"))
        if abs(total) > 0.005:
            raise ValueError(f"voucher does not balance: {total}")
        self.received.append(xml_text)
        return f"TALLY:{posting.party}:{posting.reference}"
