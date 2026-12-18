"""Benchmark: processing time, extraction accuracy, exception rates, cost per invoice.

Everything is measured against the generator's ground truth, so every number
in the report can be reproduced with the same seed. Cost per invoice is a
model with stated assumptions (see ``CostAssumptions``); the inputs that are
measured (seconds, tokens, how many invoices need a person) and the inputs
that are assumed (salary, cloud price, exchange rate) are reported apart.
"""

from __future__ import annotations

import datetime as dt
import json
import platform
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal

from .extraction.base import Extractor
from .models import ExceptionType, Invoice
from .pipeline import APPipeline
from .synth.generator import Dataset

# USD per million tokens, input and output (Anthropic first-party list prices).
LLM_PRICES_USD: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


@dataclass(frozen=True)
class CostAssumptions:
    """Assumptions, not measurements. Change them to match your business."""

    ap_clerk_inr_per_hour: float = 350.0  # loaded cost of an AP executive in a tier-2 Indian city
    approve_clean_minutes: float = 0.5  # glance and click for an invoice with no findings
    review_minutes: float = 6.0  # read findings, check documents, decide, for "needs_review"
    hold_minutes: float = 8.0  # as above plus sending the vendor draft, for "on_hold"
    manual_entry_minutes: float = 8.0  # baseline: key in and three-way match one invoice by hand
    compute_inr_per_hour: float = 8.0  # one cloud vCPU-hour
    usd_inr: float = 88.0


FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_gstin",
    "buyer_gstin",
    "place_of_supply",
    "po_number",
    "taxable_total",
    "cgst",
    "sgst",
    "igst",
    "grand_total",
    "irn",
)
LINE_FIELDS = ("item_code", "description", "hsn_sac", "qty", "unit_price", "gst_rate", "taxable_value")


def _eq(a: object, b: object) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().lower() == b.strip().lower()
    if isinstance(a, Decimal) and isinstance(b, Decimal):
        return a == b
    return a == b


def compare(truth: Invoice, got: Invoice | None) -> dict[str, bool]:
    """Field-by-field correctness. Line fields are compared position by position."""
    out: dict[str, bool] = {}
    for f in FIELDS:
        out[f] = got is not None and _eq(getattr(truth, f), getattr(got, f))
    out["line_count"] = got is not None and len(truth.lines) == len(got.lines)
    for i, tl in enumerate(truth.lines):
        gl = got.lines[i] if got is not None and i < len(got.lines) else None
        for f in LINE_FIELDS:
            out[f"lines.{f}#{i}"] = gl is not None and _eq(getattr(tl, f), getattr(gl, f))
    return out


@dataclass
class Report:
    meta: dict
    timing_ms: dict
    extraction: dict
    routing: dict
    detection: dict
    per_type: dict
    cost_inr: dict
    assumptions: dict
    llm: dict = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, default=str)


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 2) if d else 0.0


def run_benchmark(
    ds: Dataset, extractor: Extractor, label: str = "", assumptions: CostAssumptions | None = None, llm_model: str = ""
) -> Report:
    a = assumptions or CostAssumptions()
    pipe = APPipeline(ds.buyer.gstin, ds.vendors, ds.pos, ds.grns, extractor, ds.today)
    outcomes = [pipe.process(d.doc_id, d.text) for d in ds.docs]
    n = len(ds.docs)

    secs = [o.result.seconds for o in outcomes]
    q = statistics.quantiles(secs, n=100) if n > 1 else secs * 99
    timing = {
        "mean": round(1000 * statistics.fmean(secs), 3),
        "p50": round(1000 * statistics.median(secs), 3),
        "p95": round(1000 * q[94], 3),
        "max": round(1000 * max(secs), 3),
        "throughput_per_sec": round(n / sum(secs), 1) if sum(secs) else 0.0,
    }

    field_ok: Counter[str] = Counter()
    field_n: Counter[str] = Counter()
    docs_all_ok = docs_header_ok = 0
    for d, o in zip(ds.docs, outcomes, strict=True):
        cmp = compare(d.truth, o.result.invoice)
        for k, ok in cmp.items():
            key = k.split("#")[0]
            field_n[key] += 1
            field_ok[key] += ok
        docs_all_ok += all(cmp.values())
        docs_header_ok += all(cmp[f] for f in FIELDS)
    total_fields = sum(field_n.values())
    extraction = {
        "field_accuracy_pct": _pct(sum(field_ok.values()), total_fields),
        "documents_fully_correct_pct": _pct(docs_all_ok, n),
        "documents_header_correct_pct": _pct(docs_header_ok, n),
        "per_field_pct": {k: _pct(field_ok[k], field_n[k]) for k in sorted(field_n)},
        "scanned_docs": sum(d.noisy for d in ds.docs),
    }

    decisions = Counter(o.result.decision for o in outcomes)
    with_findings = sum(1 for o in outcomes if o.result.findings)
    routing = {
        "exception_rate_pct": _pct(with_findings, n),
        "straight_through_pct": _pct(decisions["ready_for_approval"], n),
        "needs_review_pct": _pct(decisions["needs_review"], n),
        "on_hold_pct": _pct(decisions["on_hold"], n),
        "vendor_drafts": sum(1 for o in outcomes if o.draft),
        "postings_balanced": all(o.posting.balanced() for o in outcomes if o.posting),
    }

    per_scenario: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    clean_n = clean_flagged = defective_n = unsafe_pass = silent_value_errors = 0
    for d, o in zip(ds.docs, outcomes, strict=True):
        got = o.result.exception_types
        per_scenario[d.scenario][1] += 1
        if d.scenario == "clean":
            clean_n += 1
            clean_flagged += bool(got)
        else:
            defective_n += 1
            per_scenario[d.scenario][0] += d.expected <= got
            unsafe_pass += o.result.decision == "ready_for_approval"
        if o.result.decision == "ready_for_approval":
            inv = o.result.invoice
            if inv is None or any(
                not _eq(getattr(d.truth, f), getattr(inv, f)) for f in ("supplier_gstin", "grand_total", "po_number", "invoice_number")
            ):
                silent_value_errors += 1
    detection = {
        "defective_docs": defective_n,
        "defects_caught_pct": _pct(sum(v[0] for v in per_scenario.values()), defective_n),
        "defective_passed_straight_through": unsafe_pass,
        "clean_docs": clean_n,
        "clean_docs_flagged_pct": _pct(clean_flagged, clean_n),
        "straight_through_with_wrong_key_field": silent_value_errors,
        "recall_by_scenario_pct": {s: _pct(v[0], v[1]) for s, v in sorted(per_scenario.items()) if s != "clean"},
    }

    tp: Counter[ExceptionType] = Counter()
    fp: Counter[ExceptionType] = Counter()
    fn: Counter[ExceptionType] = Counter()
    for d, o in zip(ds.docs, outcomes, strict=True):
        got = o.result.exception_types
        ok = d.expected | d.allowed
        for t in got:
            (tp if t in ok else fp)[t] += 1
        for t in d.expected - got:
            fn[t] += 1
    per_type = {
        t.value: {
            "tp": tp[t],
            "fp": fp[t],
            "fn": fn[t],
            "precision_pct": _pct(tp[t], tp[t] + fp[t]),
            "recall_pct": _pct(tp[t], tp[t] + fn[t]),
        }
        for t in ExceptionType
        if tp[t] + fp[t] + fn[t]
    }

    in_tok = sum(o.result.llm_input_tokens for o in outcomes)
    out_tok = sum(o.result.llm_output_tokens for o in outcomes)
    llm_inr = 0.0
    if llm_model and (in_tok or out_tok):
        pin, pout = LLM_PRICES_USD.get(llm_model, (0.0, 0.0))
        llm_inr = (in_tok * pin + out_tok * pout) / 1e6 * a.usd_inr
    compute_inr = sum(secs) / 3600 * a.compute_inr_per_hour
    human_min = (
        decisions["ready_for_approval"] * a.approve_clean_minutes
        + decisions["needs_review"] * a.review_minutes
        + decisions["on_hold"] * a.hold_minutes
    )
    human_inr = human_min / 60 * a.ap_clerk_inr_per_hour
    per = (compute_inr + llm_inr + human_inr) / n
    manual = a.manual_entry_minutes / 60 * a.ap_clerk_inr_per_hour
    cost = {
        "per_invoice_total": round(per, 2),
        "per_invoice_compute": round(compute_inr / n, 5),
        "per_invoice_llm": round(llm_inr / n, 3),
        "per_invoice_human": round(human_inr / n, 2),
        "human_minutes_per_invoice": round(human_min / n, 2),
        "manual_baseline_per_invoice": round(manual, 2),
    }
    llm = {"model": llm_model, "input_tokens": in_tok, "output_tokens": out_tok} if llm_model else {}
    meta = {
        "label": label,
        "extractor": extractor.name,
        "invoices": n,
        "generated_for": ds.today.isoformat(),
        "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "scenarios": dict(Counter(d.scenario for d in ds.docs).most_common()),
    }
    return Report(meta, timing, extraction, routing, detection, per_type, cost, asdict(a), llm)


def to_markdown(reports: list[Report]) -> str:
    """A compact results table for the README."""
    rows = [
        ("Invoices", lambda r: str(r.meta["invoices"])),
        ("Processing time per invoice, p50 / p95", lambda r: f"{r.timing_ms['p50']} / {r.timing_ms['p95']} ms"),
        ("Extraction field accuracy", lambda r: f"{r.extraction['field_accuracy_pct']}%"),
        ("Invoices extracted with every field correct", lambda r: f"{r.extraction['documents_fully_correct_pct']}%"),
        ("Exception rate (any finding)", lambda r: f"{r.routing['exception_rate_pct']}%"),
        ("Straight-through to approval", lambda r: f"{r.routing['straight_through_pct']}%"),
        ("Planted defects caught", lambda r: f"{r.detection['defects_caught_pct']}%"),
        ("Defective invoices passed straight through", lambda r: str(r.detection["defective_passed_straight_through"])),
        ("Straight-through invoices with a misread key field", lambda r: str(r.detection["straight_through_with_wrong_key_field"])),
        ("Clean invoices wrongly flagged", lambda r: f"{r.detection['clean_docs_flagged_pct']}%"),
        ("Cost per invoice (model, see assumptions)", lambda r: f"Rs {r.cost_inr['per_invoice_total']}"),
        ("Manual baseline per invoice (assumed)", lambda r: f"Rs {r.cost_inr['manual_baseline_per_invoice']}"),
    ]
    head = "| Metric | " + " | ".join(r.meta["label"] for r in reports) + " |"
    sep = "|---|" + "---|" * len(reports)
    body = [f"| {name} | " + " | ".join(fn(r) for r in reports) + " |" for name, fn in rows]
    return "\n".join([head, sep, *body])
