"""The AP pipeline: document in, decision out.

    text --> extract --> GST checks --> 3-way match --> duplicate check --> route
                                                                            |
              on_hold (blocking findings) + vendor draft  <-----------------+
              needs_review (review findings) + longer approval chain  <-----+
              ready_for_approval (clean) + base approval chain  <-----------+

Nothing here approves or pays. ``ready_for_approval`` means a person still has
to approve it in ``approvals``, and a different person still has to authorise
payment in ``payments``.
"""

from __future__ import annotations

import datetime as dt
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from .approvals import ApprovalPolicy
from .duplicates import DuplicateRegistry
from .extraction.base import Extractor
from .gst import GstRules, validate_invoice_fields
from .integrations.base import Posting, posting_for
from .matching import Ledger, MatchTolerance, three_way_match
from .models import ExceptionType, Finding, GoodsReceipt, ProcessingResult, PurchaseOrder, Severity, Vendor
from .vendor_comms import VendorDraft, draft_for

# A letter O, I or l sitting inside a run of digits is almost always a scanner misreading 0 or 1.
MISREAD = re.compile(r"(?<=\d)[OIl](?=\d)|(?<=[-/])[OIl](?=\d)|(?<=\d)[OIl](?=[-/]|$)")

CRITICAL_FIELDS = {"supplier_gstin", "invoice_number", "invoice_date", "po_number", "lines", "grand_total"}


@dataclass
class Outcome:
    result: ProcessingResult
    draft: VendorDraft | None = None
    posting: Posting | None = None


@dataclass
class APPipeline:
    buyer_gstin: str
    vendors: list[Vendor]
    pos: dict[str, PurchaseOrder]
    grns: dict[str, list[GoodsReceipt]]
    extractor: Extractor
    today: dt.date
    policy: ApprovalPolicy = field(default_factory=ApprovalPolicy)
    tolerance: MatchTolerance = field(default_factory=MatchTolerance)
    gst_rules: GstRules = field(default_factory=GstRules)
    duplicates: DuplicateRegistry = field(default_factory=DuplicateRegistry)
    ledger: Ledger = field(default_factory=Ledger)

    def __post_init__(self) -> None:
        self._by_gstin = {v.gstin: v for v in self.vendors}
        self._by_id = {v.vendor_id: v for v in self.vendors}

    def process(self, doc_id: str, text: str) -> Outcome:
        t0 = time.perf_counter()
        ex = self.extractor.extract(text, doc_id)
        res = ProcessingResult(doc_id, ex.invoice, llm_input_tokens=ex.input_tokens, llm_output_tokens=ex.output_tokens)
        inv = ex.invoice
        crit = [m for m in ex.missing if m in CRITICAL_FIELDS or m.startswith("model stopped")]
        if inv is None or crit:
            res.findings.append(
                Finding(ExceptionType.EXTRACTION_INCOMPLETE, Severity.BLOCK, f"Could not read: {', '.join(crit or ex.missing)}")
            )
        if inv is not None and not crit:
            if MISREAD.search(inv.invoice_number):
                res.findings.append(
                    Finding(
                        ExceptionType.EXTRACTION_INCOMPLETE,
                        Severity.REVIEW,
                        f"Invoice number {inv.invoice_number} has a letter inside a number; check it against the paper copy",
                        "invoice_number",
                    )
                )
            res.findings += validate_invoice_fields(inv, self.buyer_gstin, self.today, self.gst_rules)
            match = three_way_match(inv, self.pos, self.grns, self._by_gstin, self._by_id, self.ledger, self.tolerance)
            res.findings += match.findings
            res.findings += self.duplicates.check(inv)

        draft = posting = None
        if res.blocked:
            res.decision = "on_hold"
        else:
            res.decision = "needs_review" if res.findings else "ready_for_approval"
        if inv is not None and not crit:
            res.approval_chain = self.policy.chain_for(inv.grand_total, res.findings)
            vendor = self._by_gstin.get(inv.supplier_gstin)
            draft = draft_for(inv, vendor, res.findings) if res.findings else None
            if not res.blocked:
                self.ledger.record(inv.po_number, match.matched)
                posting = posting_for(inv, self.pos.get(inv.po_number))
            if ExceptionType.DUPLICATE_EXACT not in res.exception_types:
                self.duplicates.register(inv)
        res.seconds = time.perf_counter() - t0
        return Outcome(res, draft, posting)

    def run(self, docs: Iterable[tuple[str, str]]) -> list[Outcome]:
        return [self.process(doc_id, text) for doc_id, text in docs]
