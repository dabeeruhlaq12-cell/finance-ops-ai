"""Indian GST field validation.

What is checked, and where each rule comes from:

* GSTIN structure and check digit. A GSTIN is 15 characters: a two-digit state
  code, the holder's 10-character PAN, an entity number, the letter ``Z`` by
  default, and a check character computed with a mod-36 weighted sum (the
  algorithm GSTN publishes for client-side validation).
* Tax head. Supplier state equal to place of supply means an intra-state
  supply, taxed as CGST + SGST in equal halves; otherwise IGST (IGST Act s.7/8).
  SEZ and export cases are out of scope and are flagged for review if seen.
* Invoice number. At most 16 characters of letters, digits, ``-`` and ``/``
  (CGST Rules, rule 46(b)).
* HSN/SAC. Digits only, 4, 6 or 8 long; SAC codes start with ``99``.
* GST rate. Must be one of the configured slabs. Rates change (the September
  2025 rationalisation moved most goods to 5% and 18%, with 40% for a short
  list), so the slab set is configuration, not code.
* IRN. If present, the e-invoice reference number is 64 hex characters.

These are format and arithmetic checks. They cannot tell whether a GSTIN is
active on the GST portal or whether the supplier filed its return; those need
a GSP API call, which ``integrations`` describes but does not make.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal

from .models import ExceptionType, Finding, Invoice, Severity, money

CHARSET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "29": "Karnataka",
    "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
    "97": "Other Territory",
}  # fmt: skip

GSTIN_RE = re.compile(r"^(\d{2})([A-Z]{5}\d{4}[A-Z])([1-9A-Z])Z([0-9A-Z])$")
INVOICE_NO_RE = re.compile(r"^[A-Za-z0-9/-]{1,16}$")
IRN_RE = re.compile(r"^[0-9a-f]{64}$")


def gstin_check_char(first14: str) -> str:
    """Compute the 15th (check) character of a GSTIN from its first 14."""
    total = 0
    for i, ch in enumerate(first14):
        product = CHARSET.index(ch) * (1 if i % 2 == 0 else 2)
        total += product // 36 + product % 36
    return CHARSET[(36 - total % 36) % 36]


def gstin_problems(gstin: str) -> list[str]:
    """Return human-readable problems with a GSTIN, or an empty list if it is well formed."""
    g = (gstin or "").strip().upper()
    if not g:
        return ["GSTIN is missing"]
    m = GSTIN_RE.match(g)
    if not m:
        return [f"GSTIN {g!r} does not have the 15-character GSTIN structure"]
    problems = []
    if m.group(1) not in STATE_CODES:
        problems.append(f"GSTIN {g} starts with unknown state code {m.group(1)}")
    if any(c not in CHARSET for c in g[:14]):
        problems.append(f"GSTIN {g} has characters outside 0-9 and A-Z")
    elif gstin_check_char(g[:14]) != g[14]:
        problems.append(f"GSTIN {g} fails its check digit")
    return problems


def is_valid_gstin(gstin: str) -> bool:
    return not gstin_problems(gstin)


@dataclass(frozen=True)
class GstRules:
    valid_rates: frozenset[Decimal] = field(
        default_factory=lambda: frozenset(Decimal(r) for r in ("0", "0.1", "0.25", "1.5", "3", "5", "12", "18", "28", "40"))
    )
    rupee_tolerance: Decimal = Decimal("1.00")  # invoices may round off to the nearest rupee
    max_invoice_age_days: int = 540  # older than this and input tax credit is likely time-barred


def expected_tax(inv: Invoice) -> tuple[Decimal, Decimal, Decimal]:
    """CGST, SGST, IGST the invoice should carry, given its own lines and place of supply."""
    tax = money(sum((ln.taxable_value * ln.gst_rate / 100 for ln in inv.lines), Decimal(0)))
    if inv.supplier_gstin[:2] == inv.place_of_supply:
        half = money(tax / 2)
        return half, money(tax - half), Decimal("0.00")
    return Decimal("0.00"), Decimal("0.00"), tax


def validate_invoice_fields(inv: Invoice, buyer_gstin: str, today: dt.date, rules: GstRules | None = None) -> list[Finding]:
    """All GST and arithmetic checks on one extracted invoice."""
    rules = rules or GstRules()
    tol = rules.rupee_tolerance
    out: list[Finding] = []

    def add(t: ExceptionType, sev: Severity, msg: str, fld: str = "") -> None:
        out.append(Finding(t, sev, msg, fld))

    for p in gstin_problems(inv.supplier_gstin):
        add(ExceptionType.GSTIN_INVALID, Severity.BLOCK, p, "supplier_gstin")
    if inv.buyer_gstin.strip().upper() != buyer_gstin:
        add(
            ExceptionType.BUYER_GSTIN_MISMATCH,
            Severity.BLOCK,
            f"Invoice is billed to GSTIN {inv.buyer_gstin or '(blank)'}, not ours ({buyer_gstin}); ITC would be lost",
            "buyer_gstin",
        )

    if not INVOICE_NO_RE.match(inv.invoice_number or ""):
        add(
            ExceptionType.INVOICE_NUMBER_INVALID,
            Severity.BLOCK,
            f"Invoice number {inv.invoice_number!r} breaks rule 46(b): up to 16 letters, digits, '-' or '/'",
            "invoice_number",
        )

    if inv.invoice_date is None:
        add(ExceptionType.INVOICE_DATE_INVALID, Severity.BLOCK, "Invoice date is missing", "invoice_date")
    elif inv.invoice_date > today:
        add(ExceptionType.INVOICE_DATE_INVALID, Severity.BLOCK, f"Invoice is dated {inv.invoice_date}, in the future", "invoice_date")
    elif (today - inv.invoice_date).days > rules.max_invoice_age_days:
        add(
            ExceptionType.INVOICE_DATE_INVALID,
            Severity.REVIEW,
            f"Invoice is {(today - inv.invoice_date).days} days old; check whether ITC is still claimable",
            "invoice_date",
        )

    if inv.irn and not IRN_RE.match(inv.irn):
        add(ExceptionType.EXTRACTION_INCOMPLETE, Severity.REVIEW, "IRN present but not 64 hex characters", "irn")

    for i, ln in enumerate(inv.lines, 1):
        code = ln.hsn_sac.strip()
        if not (code.isdigit() and len(code) in (4, 6, 8)):
            add(
                ExceptionType.HSN_MISSING,
                Severity.REVIEW,
                f"Line {i}: HSN/SAC {code or '(blank)'} is missing or malformed",
                f"lines[{i}].hsn_sac",
            )
        if ln.gst_rate not in rules.valid_rates:
            add(
                ExceptionType.GST_RATE_INVALID,
                Severity.BLOCK,
                f"Line {i}: GST rate {ln.gst_rate}% is not a notified slab",
                f"lines[{i}].gst_rate",
            )
        if abs(money(ln.qty * ln.unit_price) - ln.taxable_value) > tol:
            add(
                ExceptionType.ARITHMETIC_MISMATCH,
                Severity.BLOCK,
                f"Line {i}: {ln.qty} x {ln.unit_price} is not {ln.taxable_value}",
                f"lines[{i}].taxable_value",
            )

    line_sum = money(sum((ln.taxable_value for ln in inv.lines), Decimal(0)))
    if abs(line_sum - inv.taxable_total) > tol:
        add(
            ExceptionType.ARITHMETIC_MISMATCH,
            Severity.BLOCK,
            f"Lines add to {line_sum}, invoice says taxable {inv.taxable_total}",
            "taxable_total",
        )

    if not inv.supplier_gstin[:2].isdigit() or inv.place_of_supply not in STATE_CODES:
        add(
            ExceptionType.TAX_HEAD_WRONG,
            Severity.REVIEW,
            f"Place of supply {inv.place_of_supply!r} is not a known state code",
            "place_of_supply",
        )
    else:
        e_cgst, e_sgst, e_igst = expected_tax(inv)
        intra = inv.supplier_gstin[:2] == inv.place_of_supply
        charged_intra = inv.cgst + inv.sgst > 0
        charged_inter = inv.igst > 0
        if (intra and charged_inter) or (not intra and charged_intra):
            want = "CGST + SGST" if intra else "IGST"
            add(
                ExceptionType.TAX_HEAD_WRONG,
                Severity.BLOCK,
                f"Supplier state {inv.supplier_gstin[:2]} and place of supply {inv.place_of_supply} call for {want}",
                "tax",
            )
        elif abs(inv.cgst - e_cgst) > tol or abs(inv.sgst - e_sgst) > tol or abs(inv.igst - e_igst) > tol:
            add(
                ExceptionType.ARITHMETIC_MISMATCH,
                Severity.BLOCK,
                f"Tax charged {inv.tax_total} does not match {money(e_cgst + e_sgst + e_igst)} from line rates",
                "tax",
            )

    if abs(inv.taxable_total + inv.tax_total - inv.grand_total) > tol:
        add(
            ExceptionType.ARITHMETIC_MISMATCH,
            Severity.BLOCK,
            f"Taxable {inv.taxable_total} + tax {inv.tax_total} is not grand total {inv.grand_total}",
            "grand_total",
        )
    return out
