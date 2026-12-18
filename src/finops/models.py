"""Core domain records for accounts payable.

All money is held as ``decimal.Decimal`` rounded to paise. Nothing here does
I/O; these are plain records that every other module passes around.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum

PAISE = Decimal("0.01")


def money(value: Decimal | int | float | str) -> Decimal:
    """Round any numeric input to paise, half-up, the way Indian invoices round."""
    if isinstance(value, float):
        value = repr(value)
    return Decimal(value).quantize(PAISE, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Vendor:
    vendor_id: str
    name: str
    gstin: str
    state_code: str
    email: str
    msme: bool = False  # MSME vendors must be paid within 45 days (MSMED Act s.15)
    payment_terms_days: int = 30


@dataclass(frozen=True)
class Buyer:
    name: str
    gstin: str
    state_code: str


@dataclass(frozen=True)
class POLine:
    line_no: int
    item_code: str
    description: str
    hsn_sac: str
    qty: Decimal
    unit_price: Decimal
    gst_rate: Decimal  # percent, e.g. Decimal("18")


@dataclass(frozen=True)
class PurchaseOrder:
    po_number: str
    vendor_id: str
    po_date: dt.date
    department: str
    requester: str
    lines: tuple[POLine, ...]

    @property
    def taxable_value(self) -> Decimal:
        return money(sum((ln.qty * ln.unit_price for ln in self.lines), Decimal(0)))


@dataclass(frozen=True)
class GRNLine:
    po_line_no: int
    qty_received: Decimal
    qty_rejected: Decimal = Decimal(0)

    @property
    def qty_accepted(self) -> Decimal:
        return self.qty_received - self.qty_rejected


@dataclass(frozen=True)
class GoodsReceipt:
    grn_number: str
    po_number: str
    received_on: dt.date
    received_by: str
    lines: tuple[GRNLine, ...]


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    hsn_sac: str
    qty: Decimal
    unit_price: Decimal
    gst_rate: Decimal
    taxable_value: Decimal
    item_code: str = ""
    po_line_no: int | None = None


@dataclass(frozen=True)
class Invoice:
    """An invoice as the AP system sees it after extraction.

    Every field may be wrong: it was read from a document. Validation decides
    what to trust.
    """

    invoice_number: str
    invoice_date: dt.date | None
    supplier_name: str
    supplier_gstin: str
    buyer_gstin: str
    place_of_supply: str  # two-digit state code
    po_number: str
    lines: tuple[InvoiceLine, ...]
    taxable_total: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    grand_total: Decimal
    irn: str = ""
    doc_id: str = ""

    @property
    def tax_total(self) -> Decimal:
        return money(self.cgst + self.sgst + self.igst)


class ExceptionType(str, Enum):
    """Why an invoice cannot pass straight through. Values are stable identifiers."""

    EXTRACTION_INCOMPLETE = "extraction_incomplete"
    GSTIN_INVALID = "gstin_invalid"
    GSTIN_VENDOR_MISMATCH = "gstin_vendor_mismatch"
    BUYER_GSTIN_MISMATCH = "buyer_gstin_mismatch"
    TAX_HEAD_WRONG = "tax_head_wrong"
    GST_RATE_INVALID = "gst_rate_invalid"
    ARITHMETIC_MISMATCH = "arithmetic_mismatch"
    INVOICE_NUMBER_INVALID = "invoice_number_invalid"
    INVOICE_DATE_INVALID = "invoice_date_invalid"
    HSN_MISSING = "hsn_missing"
    PO_NOT_FOUND = "po_not_found"
    VENDOR_UNKNOWN = "vendor_unknown"
    GRN_MISSING = "grn_missing"
    QTY_EXCEEDS_RECEIPT = "qty_exceeds_receipt"
    PRICE_VARIANCE = "price_variance"
    ITEM_NOT_ON_PO = "item_not_on_po"
    DUPLICATE_EXACT = "duplicate_exact"
    DUPLICATE_SUSPECTED = "duplicate_suspected"


class Severity(str, Enum):
    BLOCK = "block"  # cannot be paid until resolved
    REVIEW = "review"  # a human must look, may be overridden with a reason


@dataclass(frozen=True)
class Finding:
    type: ExceptionType
    severity: Severity
    message: str
    field: str = ""


@dataclass
class ProcessingResult:
    doc_id: str
    invoice: Invoice | None
    findings: list[Finding] = field(default_factory=list)
    approval_chain: tuple[str, ...] = ()
    decision: str = ""  # "queue_for_approval" | "needs_review" | "rejected"
    seconds: float = 0.0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0

    @property
    def exception_types(self) -> set[ExceptionType]:
        return {f.type for f in self.findings}

    @property
    def blocked(self) -> bool:
        return any(f.severity is Severity.BLOCK for f in self.findings)
