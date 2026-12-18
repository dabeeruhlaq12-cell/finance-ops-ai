"""Deterministic extractor for text invoices.

This is the baseline every model-based extractor has to beat: no network, no
cost, fully reproducible. It knows the label vocabulary Indian invoices use
("Bill No.", "Dated", "Buyer's Order No.", "GSTIN/UIN") rather than one fixed
template, and it repairs the scanner errors that can be repaired from
structure alone (a GSTIN position that must be a digit, an amount that must be
numeric). It does not guess: a field it cannot find is reported missing.
"""

from __future__ import annotations

import re
from decimal import Decimal

from ..gst import STATE_CODES
from ..models import Invoice, InvoiceLine, money
from .base import ExtractionResult, parse_amount, parse_date, parse_decimal, repair_digits, repair_gstin

_GSTIN_TOKEN = re.compile(r"\b([A-Z0-9]{15})\b")
_NUM = r"([0-9OISB,]+\.[0-9OISB]{2})"
_STATE_BY_NAME = {v.lower(): k for k, v in STATE_CODES.items()}


def _after(label: str, text: str) -> str | None:
    m = re.search(label + r"\s*[:.]?\s*:?\s*(\S[^\n]*)", text, re.I)
    return m.group(1).strip() if m else None


class RuleBasedExtractor:
    name = "rules"

    def extract(self, text: str, doc_id: str) -> ExtractionResult:
        missing: list[str] = []
        repaired: list[str] = []
        lines_txt = [ln.rstrip() for ln in text.split("\n")]

        gstins = []
        for ln in lines_txt:
            if "gstin" in ln.lower():
                for tok in _GSTIN_TOKEN.findall(ln.upper()):
                    fixed, changed = repair_gstin(tok)
                    gstins.append(fixed)
                    if changed:
                        repaired.append("gstin")
        supplier_gstin = gstins[0] if gstins else ""
        buyer_gstin = gstins[1] if len(gstins) > 1 else ""
        if not supplier_gstin:
            missing.append("supplier_gstin")
        if not buyer_gstin:
            missing.append("buyer_gstin")

        number = ""
        m = re.search(r"(?:invoice\s*no\.?|bill\s*no\.?)\s*:?\s*:?\s*([A-Za-z0-9/\-]+)", text, re.I)
        if m:
            number = m.group(1).upper()
        else:
            missing.append("invoice_number")

        date_raw = _after(r"(?:\bdate\b|\bdated\b)", text)
        inv_date = parse_date(date_raw) if date_raw else None
        if inv_date is None:
            missing.append("invoice_date")

        po_raw = _after(r"(?:po\s*ref|buyer'?s\s*order\s*no\.?)", text) or ""
        po_number = ""
        pm = re.search(r"P[O0]-?\s*([0-9OISB]{4})-([0-9OISB]+)", po_raw.upper())
        if pm:
            po_number = f"PO-{repair_digits(pm.group(1))}-{repair_digits(pm.group(2))}"
        else:
            missing.append("po_number")

        pos_code = ""
        for ln in lines_txt:
            if "place of supply" in ln.lower():
                codes = re.findall(r"(?<![0-9A-Z])([0-9OI]{2})(?![0-9A-Z])", ln.upper())
                codes = [repair_digits(c) for c in codes if repair_digits(c) in STATE_CODES]
                if codes:
                    pos_code = codes[-1] if "code" in ln.lower() else codes[0]
                else:
                    for name, code in _STATE_BY_NAME.items():
                        if name in ln.lower():
                            pos_code = code
                break
        if not pos_code:
            missing.append("place_of_supply")

        items = self._lines(lines_txt)
        if not items:
            missing.append("lines")

        taxable = self._total(lines_txt, [r"^taxable value\s*:", r"^sub total", r"^\s*total\s"])
        cgst = self._total(lines_txt, [r"^cgst\s*:", r"^add:\s*cgst", r"^\s*cgst\s"]) or Decimal("0.00")
        sgst = self._total(lines_txt, [r"^sgst\s*:", r"^add:\s*sgst", r"^\s*sgst\s"]) or Decimal("0.00")
        igst = self._total(lines_txt, [r"^igst\s*:", r"^add:\s*igst", r"^\s*igst\s"]) or Decimal("0.00")
        grand = self._total(lines_txt, [r"^grand total", r"^invoice total", r"amount chargeable"])
        if taxable is None:
            missing.append("taxable_total")
            taxable = money(sum((i.taxable_value for i in items), Decimal(0)))
        if grand is None:
            missing.append("grand_total")
            grand = money(taxable + cgst + sgst + igst)

        irn = ""
        im = re.search(r"\bIRN\b\s*:?\s*([0-9a-fA-F]{64})", text)
        if im:
            irn = im.group(1).lower()

        supplier_name = next((ln.strip() for ln in lines_txt if ln.strip() and "invoice" not in ln.lower()), "")
        inv = Invoice(
            number,
            inv_date,
            supplier_name,
            supplier_gstin,
            buyer_gstin,
            pos_code,
            po_number,
            tuple(items),
            taxable,
            cgst,
            sgst,
            igst,
            grand,
            irn,
            doc_id,
        )
        return ExtractionResult(inv, missing, repaired)

    @staticmethod
    def _total(lines: list[str], patterns: list[str]) -> Decimal | None:
        for ln in lines:
            if "|" in ln:
                continue
            low = ln.lower()
            if any(re.search(p, low) for p in patterns):
                nums = re.findall(_NUM, ln.upper())
                if nums:
                    return parse_amount(nums[-1])
        return None

    @staticmethod
    def _lines(lines: list[str]) -> list[InvoiceLine]:
        out: list[InvoiceLine] = []
        # Layout 1: pipe table
        for ln in lines:
            cells = [c.strip() for c in ln.split("|")]
            if len(cells) == 8 and cells[0].isdigit():
                _, code, desc, hsn, qty, rate, gst, amt = cells
                out.append(_mk(desc, hsn, qty, rate, gst, amt, code))
        if out:
            return out
        # Layout 2: item blocks
        for i, ln in enumerate(lines):
            m = re.match(r"\s*item\s*\d+\s*:\s*(\S+)\s+-\s+(.*)$", ln, re.I)
            if m and i + 1 < len(lines):
                d = re.search(r"hsn\s+(\S+)\s+qty\s+(\S+)\s*@\s*(\S+)\s+gst\s+(\S+?)%\s+amount\s+(\S+)", lines[i + 1], re.I)
                if d:
                    out.append(_mk(m.group(2), d.group(1), d.group(2), d.group(3), d.group(4), d.group(5), m.group(1)))
        if out:
            return out
        # Layout 3: Tally-style columns separated by two or more spaces
        for ln in lines:
            cols = re.split(r"\s{2,}", ln.strip())
            if len(cols) == 7 and re.fullmatch(r"[0-9OI]{1,3}", cols[0]):
                _, desc, hsn, gst, qty, rate, amt = cols
                code = ""
                cm = re.search(r"\(([^)]+)\)\s*$", desc)
                if cm:
                    code, desc = cm.group(1), desc[: cm.start()].strip()
                out.append(_mk(desc, hsn, qty.split()[0], rate, gst.replace("%", ""), amt, code))
        return out


def _mk(desc: str, hsn: str, qty: str, rate: str, gst: str, amt: str, code: str) -> InvoiceLine:
    return InvoiceLine(
        description=desc.strip(),
        hsn_sac=repair_digits(hsn.strip()),
        qty=parse_decimal(qty) or Decimal(0),
        unit_price=parse_amount(rate) or Decimal("0.00"),
        gst_rate=parse_decimal(gst) or Decimal(0),
        taxable_value=parse_amount(amt) or Decimal("0.00"),
        item_code=code.strip().upper(),
    )
