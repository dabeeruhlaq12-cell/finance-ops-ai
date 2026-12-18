"""Synthetic but realistic AP data for an Indian buyer.

Everything here is invented. The buyer is "Acme Event Infra Pvt Ltd". Every
vendor GSTIN has a valid structure and check digit, but the embedded PAN
starts with ``ZZ`` so it cannot belong to a real taxpayer. Items, HSN/SAC
codes and price levels are plausible for an events and infrastructure company;
GST rates are illustrative and follow the 5% and 18% slabs.

Each document carries a label: the scenario that produced it, the exception
types that must be raised (``expected``) and types that are acceptable side
effects of the same defect (``allowed``). The benchmark scores the pipeline
against these labels.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import random
import string
from dataclasses import dataclass, field, replace
from decimal import Decimal

from ..gst import gstin_check_char
from ..models import (
    Buyer,
    ExceptionType,
    GoodsReceipt,
    GRNLine,
    Invoice,
    InvoiceLine,
    POLine,
    PurchaseOrder,
    Vendor,
    money,
)
from .render import LAYOUTS, SEEN_LAYOUTS, ocr_noise

E = ExceptionType

CATALOG: list[tuple[str, str, str, int, int, str]] = [
    # item_code, description, hsn/sac, low price, high price, gst rate
    ("ALU-TUBE-6M", "Aluminium tube 6m 50mm", "7608", 1100, 1600, "18"),
    ("ALU-BEAM-300", "Aluminium truss beam 300mm x 3m", "7610", 5200, 7800, "18"),
    ("TARP-PVC-650", "PVC tarpaulin 650 GSM per sq m", "3921", 95, 160, "18"),
    ("FAB-CANOPY-W", "White canopy fabric per sq m", "6306", 140, 260, "5"),
    ("LED-PNL-P39", "LED wall panel P3.9 500x500", "8528", 14500, 21000, "18"),
    ("LED-PAR-54", "LED PAR light 54x3W", "9405", 2100, 3400, "18"),
    ("CBL-4C-16", "Copper armoured cable 4C 16 sq mm per m", "8544", 410, 620, "18"),
    ("PLY-18-BWP", "BWP plywood 18mm 8x4", "4412", 2600, 3900, "18"),
    ("CEM-OPC-53", "OPC 53 grade cement 50kg bag", "2523", 340, 420, "18"),
    ("STL-PLATE-6", "MS base plate 6mm", "7308", 210, 340, "18"),
    ("PPR-A4-75", "A4 copier paper 75 GSM ream", "4802", 230, 310, "18"),
    ("SVC-GENSET-125", "125 kVA DG set hire per day", "997314", 7500, 11500, "18"),
    ("SVC-SECURITY", "Event security guard per shift", "998525", 850, 1300, "18"),
    ("SVC-HOUSEKEEP", "Housekeeping staff per shift", "998533", 650, 950, "18"),
    ("SVC-TRUCK-32FT", "32 ft truck freight per trip", "996511", 18000, 42000, "5"),
    ("SVC-PRINT-FLEX", "Flex printing per sq ft", "998912", 9, 18, "18"),
]

VENDOR_WORDS_A = [
    "Kshitij",
    "Vindhya",
    "Mahi",
    "Satpura",
    "Aravali",
    "Malwa",
    "Tapti",
    "Chambal",
    "Nimar",
    "Konkan",
    "Deccan",
    "Sahyadri",
    "Gir",
    "Thar",
    "Kaveri",
    "Betwa",
]
VENDOR_WORDS_B = [
    "Industrial Supplies",
    "Metal Works",
    "Event Rentals",
    "Power Hire",
    "Fabrics",
    "Logistics",
    "Electricals",
    "Print House",
    "Facility Services",
    "Building Materials",
    "Security Services",
    "Traders",
]
VENDOR_STATES = [
    ("23", "Indore"),
    ("23", "Bhopal"),
    ("23", "Ujjain"),
    ("27", "Pune"),
    ("24", "Ahmedabad"),
    ("08", "Jaipur"),
    ("07", "New Delhi"),
    ("29", "Bengaluru"),
]
BUYER = Buyer("Acme Event Infra Pvt Ltd", "", "23")
DEPARTMENTS = ["projects", "operations", "admin", "marketing"]
REQUESTERS = {"projects": "u_rhea", "operations": "u_kabir", "admin": "u_meera", "marketing": "u_arjun"}

SCENARIO_WEIGHTS: list[tuple[str, float]] = [
    ("clean", 0.55),
    ("price_variance", 0.05),
    ("short_receipt", 0.05),
    ("missing_grn", 0.04),
    ("wrong_tax_head", 0.03),
    ("bad_gstin", 0.03),
    ("arithmetic_error", 0.03),
    ("wrong_buyer_gstin", 0.02),
    ("invalid_rate", 0.02),
    ("item_not_on_po", 0.03),
    ("future_date", 0.02),
    ("bad_invoice_no", 0.02),
    ("missing_po", 0.02),
    ("duplicate_exact", 0.05),
    ("duplicate_fuzzy", 0.04),
]

EXPECTED: dict[str, tuple[set[ExceptionType], set[ExceptionType]]] = {
    "clean": (set(), set()),
    "price_variance": ({E.PRICE_VARIANCE}, set()),
    "short_receipt": ({E.QTY_EXCEEDS_RECEIPT}, set()),
    "missing_grn": ({E.GRN_MISSING}, set()),
    "wrong_tax_head": ({E.TAX_HEAD_WRONG}, {E.ARITHMETIC_MISMATCH}),
    "bad_gstin": ({E.GSTIN_INVALID}, {E.VENDOR_UNKNOWN, E.GSTIN_VENDOR_MISMATCH}),
    "arithmetic_error": ({E.ARITHMETIC_MISMATCH}, set()),
    "wrong_buyer_gstin": ({E.BUYER_GSTIN_MISMATCH}, set()),
    "invalid_rate": ({E.GST_RATE_INVALID}, set()),
    "item_not_on_po": ({E.ITEM_NOT_ON_PO}, set()),
    "future_date": ({E.INVOICE_DATE_INVALID}, set()),
    "bad_invoice_no": ({E.INVOICE_NUMBER_INVALID}, set()),
    "missing_po": ({E.PO_NOT_FOUND}, set()),
    "duplicate_exact": ({E.DUPLICATE_EXACT}, {E.QTY_EXCEEDS_RECEIPT}),
    "duplicate_fuzzy": ({E.DUPLICATE_SUSPECTED}, {E.QTY_EXCEEDS_RECEIPT}),
}


@dataclass
class Document:
    doc_id: str
    text: str
    layout: str
    truth: Invoice
    scenario: str
    expected: set[ExceptionType]
    allowed: set[ExceptionType]
    noisy: bool = False


@dataclass
class Dataset:
    buyer: Buyer
    vendors: list[Vendor]
    pos: dict[str, PurchaseOrder]
    grns: dict[str, list[GoodsReceipt]]
    docs: list[Document]
    today: dt.date
    addresses: dict[str, str] = field(default_factory=dict)


def make_gstin(rng: random.Random, state: str, entity_type: str, name_initial: str) -> str:
    pan = (
        "ZZ"
        + rng.choice(string.ascii_uppercase)
        + entity_type
        + name_initial
        + f"{rng.randrange(10000):04d}"
        + rng.choice(string.ascii_uppercase)
    )
    first14 = f"{state}{pan}1Z"
    return first14 + gstin_check_char(first14)


def corrupt_gstin(rng: random.Random, gstin: str) -> str:
    """Change one digit of the PAN's number part to another digit: structure stays valid, the check digit fails."""
    pos = rng.randrange(7, 11)
    new = rng.choice([d for d in "0123456789" if d != gstin[pos]])
    return gstin[:pos] + new + gstin[pos + 1 :]


def _invoice_from_lines(
    number: str,
    date: dt.date,
    vendor: Vendor,
    buyer_gstin: str,
    pos: str,
    po_number: str,
    lines: list[InvoiceLine],
    force_head: str | None = None,
) -> Invoice:
    taxable = money(sum((ln.taxable_value for ln in lines), Decimal(0)))
    tax = money(sum((ln.taxable_value * ln.gst_rate / 100 for ln in lines), Decimal(0)))
    intra = vendor.state_code == pos
    head = force_head or ("intra" if intra else "inter")
    if head == "intra":
        cgst = money(tax / 2)
        sgst, igst = money(tax - cgst), Decimal("0.00")
    else:
        cgst = sgst = Decimal("0.00")
        igst = tax
    grand = money(taxable + tax)
    return Invoice(number, date, vendor.name, vendor.gstin, buyer_gstin, pos, po_number, tuple(lines), taxable, cgst, sgst, igst, grand)


def _number_format(rng: random.Random, vendor_idx: int, seq: int, prefix: str) -> str:
    style = vendor_idx % 4
    if style == 0:
        return f"INV-{seq:04d}"
    if style == 1:
        return f"{prefix}/26-27/{seq}"
    if style == 2:
        return f"T-2026-{seq:04d}"
    return f"{seq:04d}/2026-27"


def _fuzz_number(rng: random.Random, number: str) -> str:
    choices = []
    if "-" in number:
        choices.append(number.replace("-", "/"))
    if "/" in number:
        choices.append(number.replace("/", "-"))
    choices.append(number.replace("-", "").replace("/", ""))
    stripped = "".join(ch for ch in number)
    for tok in ("-0", "/0"):
        if tok in stripped:
            choices.append(stripped.replace(tok, tok[0], 1))
    if "0" in number:
        choices.append(number.replace("0", "O", 1))
    return rng.choice([c for c in choices if c != number])


def generate(
    n_invoices: int = 500,
    seed: int = 7,
    scanned_share: float = 0.2,
    ocr_line_rate: float = 0.06,
    irn_share: float = 0.4,
    today: dt.date = dt.date(2026, 12, 15),
    layouts: tuple[str, ...] = SEEN_LAYOUTS,
) -> Dataset:
    """Build a vendor master, POs, GRNs and ``n_invoices`` labelled invoice documents."""
    rng = random.Random(seed)
    buyer = replace(BUYER, gstin=make_gstin(rng, "23", "C", "A"))
    vendors: list[Vendor] = []
    addresses: dict[str, str] = {}
    used_names = set()
    for i in range(14):
        while True:
            name = f"{rng.choice(VENDOR_WORDS_A)} {rng.choice(VENDOR_WORDS_B)}"
            if name not in used_names:
                used_names.add(name)
                break
        state, city = VENDOR_STATES[i % len(VENDOR_STATES)]
        etype = rng.choice("CFP")
        suffix = {"C": " Pvt Ltd", "F": "", "P": ""}[etype]
        v = Vendor(
            f"V{100 + i}",
            name + suffix,
            make_gstin(rng, state, etype, name[0]),
            state,
            f"accounts@{name.split()[0].lower()}-example.in",
            msme=rng.random() < 0.6,
            payment_terms_days=rng.choice([15, 30, 45]),
        )
        vendors.append(v)
        addresses[v.vendor_id] = f"Plot {rng.randint(2, 240)}, Industrial Area, {city}"
    vendor_items = {v.vendor_id: rng.sample(CATALOG, 4) for v in vendors}

    pos: dict[str, PurchaseOrder] = {}
    grns: dict[str, list[GoodsReceipt]] = {}
    docs: list[Document] = []
    clean_pool: list[Document] = []
    seq_by_vendor = {v.vendor_id: rng.randint(30, 400) for v in vendors}
    names, weights = zip(*SCENARIO_WEIGHTS, strict=True)
    issued: set[tuple[str, str]] = set()

    for n in range(n_invoices):
        scenario = rng.choices(names, weights)[0]
        if scenario.startswith("duplicate") and not clean_pool:
            scenario = "clean"
        doc_id = f"DOC-{n + 1:05d}"
        layout = rng.choice(layouts)

        if scenario.startswith("duplicate"):
            src = rng.choice(clean_pool)
            truth = replace(src.truth, doc_id=doc_id)
            if scenario == "duplicate_fuzzy":
                for _ in range(10):
                    fuzzed = _fuzz_number(rng, truth.invoice_number)
                    if (truth.supplier_gstin, fuzzed) not in issued:
                        break
                else:
                    scenario, fuzzed = "duplicate_exact", truth.invoice_number
                truth = replace(truth, invoice_number=fuzzed)
            vendor = next(v for v in vendors if v.gstin == truth.supplier_gstin)
        else:
            vendor = rng.choice(vendors)
            dept = rng.choice(DEPARTMENTS)
            po_date = today - dt.timedelta(days=rng.randint(20, 120))
            items = rng.sample(vendor_items[vendor.vendor_id], rng.randint(1, 3))
            po_lines = []
            for ln_no, (code, desc, hsn, lo, hi, rate) in enumerate(items, 1):
                qty = Decimal(rng.choice([1, 2, 4, 5, 10, 12, 20, 25, 40, 50, 100, 150]))
                price = money(Decimal(rng.randint(lo * 100, hi * 100)) / 100)
                po_lines.append(POLine(ln_no, code, desc, hsn, qty, price, Decimal(rate)))
            po_number = f"PO-2026-{len(pos) + 1001}"
            po = PurchaseOrder(po_number, vendor.vendor_id, po_date, dept, REQUESTERS[dept], tuple(po_lines))
            pos[po_number] = po

            partial = rng.random() < 0.15
            received = {
                pl.line_no: (money(pl.qty * Decimal("0.6")).to_integral_value() if partial and pl.qty >= 5 else pl.qty) for pl in po_lines
            }
            grn_date = po_date + dt.timedelta(days=rng.randint(3, 15))
            grn_lines = [GRNLine(pl.line_no, received[pl.line_no]) for pl in po_lines]
            if scenario == "short_receipt":
                victim = rng.choice(grn_lines)
                q = victim.qty_received
                if q >= 2:
                    cut = max(Decimal(1), (q * Decimal(rng.choice(["0.2", "0.3", "0.5"]))).to_integral_value())
                    short = GRNLine(victim.po_line_no, q - cut)
                else:
                    short = GRNLine(victim.po_line_no, q, qty_rejected=Decimal(1))  # received, but failed inspection
                grn_lines = [short if g is victim else g for g in grn_lines]
            if scenario != "missing_grn":
                grns[po_number] = [GoodsReceipt(f"GRN-{len(grns) + 5001}", po_number, grn_date, "u_store", tuple(grn_lines))]

            inv_date = min(today, grn_date + dt.timedelta(days=rng.randint(0, 10)))
            lines = []
            for pl in po_lines:
                qty = received[pl.line_no]
                price = pl.unit_price
                lines.append(InvoiceLine(pl.description, pl.hsn_sac, qty, price, pl.gst_rate, money(qty * price), pl.item_code))
            if scenario == "price_variance":
                k = rng.randrange(len(lines))
                ln = lines[k]
                newp = money(ln.unit_price * (1 + Decimal(rng.randint(3, 12)) / 100))
                if newp - ln.unit_price <= max(ln.unit_price / 100, Decimal(1)):  # keep the defect above the default tolerance
                    newp = money(ln.unit_price + 2)
                lines[k] = replace(ln, unit_price=newp, taxable_value=money(ln.qty * newp))
            if scenario == "invalid_rate":
                k = rng.randrange(len(lines))
                lines[k] = replace(lines[k], gst_rate=Decimal(rng.choice(["15", "16", "20"])))
            if scenario == "item_not_on_po":
                extra = rng.choice([c for c in CATALOG if c[0] not in {pl.item_code for pl in po_lines}])
                price = money(Decimal(rng.randint(extra[3] * 100, extra[4] * 100)) / 100)
                q = Decimal(rng.choice([2, 5, 10]))
                lines.append(InvoiceLine(extra[1], extra[2], q, price, Decimal(extra[5]), money(q * price), extra[0]))

            seq_by_vendor[vendor.vendor_id] += rng.randint(1, 6)
            number = _number_format(
                rng, vendors.index(vendor), seq_by_vendor[vendor.vendor_id], "".join(w[0] for w in vendor.name.split()[:2]).upper()
            )
            if scenario == "bad_invoice_no":
                number = f"{vendor.name.split()[0].upper()}/SUPPLY/2026-27/{seq_by_vendor[vendor.vendor_id]:06d}"
            pos_code = BUYER.state_code
            force = None
            if scenario == "wrong_tax_head":
                force = "inter" if vendor.state_code == pos_code else "intra"
            buyer_gstin = buyer.gstin
            if scenario == "wrong_buyer_gstin":
                buyer_gstin = make_gstin(rng, rng.choice(["27", "24", "08"]), "C", "A")
            truth = _invoice_from_lines(number, inv_date, vendor, buyer_gstin, pos_code, po_number, lines, force)
            if scenario == "bad_gstin":
                truth = replace(truth, supplier_gstin=corrupt_gstin(rng, vendor.gstin))
            if scenario == "arithmetic_error":
                truth = replace(truth, grand_total=money(truth.grand_total + rng.randint(100, 900)))
            if scenario == "future_date":
                truth = replace(truth, invoice_date=today + dt.timedelta(days=rng.randint(5, 40)))
            if scenario == "missing_po":
                truth = replace(truth, po_number=f"PO-2026-{rng.randint(9000, 9999)}")
            if rng.random() < irn_share:
                truth = replace(truth, irn=hashlib.sha256(f"{truth.supplier_gstin}{truth.invoice_number}".encode()).hexdigest())
            truth = replace(truth, doc_id=doc_id)

        text = LAYOUTS[layout](truth, addresses[vendor.vendor_id], buyer.name)
        noisy = rng.random() < scanned_share  # a scanned paper bill rather than a born-digital PDF
        if noisy:
            text = ocr_noise(text, rng, ocr_line_rate)
        issued.add((truth.supplier_gstin, truth.invoice_number))
        exp, allowed = EXPECTED[scenario]
        doc = Document(doc_id, text, layout, truth, scenario, set(exp), set(allowed), noisy)
        docs.append(doc)
        if scenario == "clean":
            clean_pool.append(doc)

    return Dataset(buyer, vendors, pos, grns, docs, today, addresses)
