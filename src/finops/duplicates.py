"""Duplicate invoice detection.

Duplicates rarely arrive as byte-for-byte copies. The usual ways the same bill
comes back are: re-sent by email after a reminder, re-keyed with a different
separator (``INV-0042`` vs ``INV/42``), misread by OCR (``O`` for ``0``), or
re-issued with a new number for the same amount a few days later.

Three tiers:

* exact: same supplier GSTIN, same invoice number (case and spacing ignored),
  same financial year. GST law makes the number unique per supplier per year,
  so this blocks payment.
* fuzzy number: same supplier, numbers equal after removing separators,
  leading zeros and OCR look-alikes. Review.
* same money: same supplier and same grand total within ``window_days``, or the
  same number and amount under a different GSTIN (a mistyped GSTIN). Review.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal

from .models import ExceptionType, Finding, Invoice, Severity

_CONFUSABLE = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})


def financial_year(d: dt.date | None) -> int:
    """Indian financial year label: FY 2026-27 -> 2026."""
    if d is None:
        return 0
    return d.year if d.month >= 4 else d.year - 1


def exact_key(number: str) -> str:
    return re.sub(r"\s+", "", number.upper())


def fuzzy_key(number: str) -> str:
    s = re.sub(r"[^A-Z0-9]", "", number.upper()).translate(_CONFUSABLE)
    return re.sub(r"(?<![0-9])0+(?=[0-9])", "", s)


@dataclass(frozen=True)
class _Seen:
    doc_id: str
    gstin: str
    number: str
    fy: int
    date: dt.date | None
    total: Decimal


@dataclass
class DuplicateRegistry:
    window_days: int = 10
    _seen: list[_Seen] = field(default_factory=list)

    def check(self, inv: Invoice) -> list[Finding]:
        fy = financial_year(inv.invoice_date)
        ek, fk = exact_key(inv.invoice_number), fuzzy_key(inv.invoice_number)
        for s in self._seen:
            if s.gstin == inv.supplier_gstin and exact_key(s.number) == ek and s.fy == fy:
                return [
                    Finding(
                        ExceptionType.DUPLICATE_EXACT,
                        Severity.BLOCK,
                        f"Invoice {inv.invoice_number} from {inv.supplier_gstin} was already processed as {s.doc_id}",
                        "invoice_number",
                    )
                ]
        hits: list[Finding] = []
        for s in self._seen:
            same_supplier = s.gstin == inv.supplier_gstin
            if same_supplier and fuzzy_key(s.number) == fk and s.fy == fy:
                hits.append(
                    Finding(
                        ExceptionType.DUPLICATE_SUSPECTED,
                        Severity.REVIEW,
                        f"Invoice number {inv.invoice_number} looks like {s.number} ({s.doc_id}) from the same supplier",
                        "invoice_number",
                    )
                )
            elif (
                same_supplier
                and s.total == inv.grand_total
                and s.date
                and inv.invoice_date
                and abs((s.date - inv.invoice_date).days) <= self.window_days
            ):
                hits.append(
                    Finding(
                        ExceptionType.DUPLICATE_SUSPECTED,
                        Severity.REVIEW,
                        f"Same supplier billed the same {inv.grand_total} on {s.date} ({s.doc_id}, no. {s.number})",
                        "grand_total",
                    )
                )
            elif not same_supplier and fuzzy_key(s.number) == fk and s.total == inv.grand_total:
                hits.append(
                    Finding(
                        ExceptionType.DUPLICATE_SUSPECTED,
                        Severity.REVIEW,
                        f"Same number and amount as {s.doc_id} but GSTIN {inv.supplier_gstin} instead of {s.gstin}",
                        "supplier_gstin",
                    )
                )
            if hits:
                break
        return hits

    def register(self, inv: Invoice) -> None:
        self._seen.append(
            _Seen(inv.doc_id, inv.supplier_gstin, inv.invoice_number, financial_year(inv.invoice_date), inv.invoice_date, inv.grand_total)
        )
