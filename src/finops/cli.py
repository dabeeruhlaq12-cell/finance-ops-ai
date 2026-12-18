"""Command line: ``finops generate | bench | demo``."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import sys
from dataclasses import asdict
from pathlib import Path

from .approvals import ApprovalError, ApprovalRequest, Person
from .bench import run_benchmark, to_markdown
from .extraction import RuleBasedExtractor
from .integrations import MockTally
from .payments import PaymentDesk, PaymentError, PaymentLine, Signer
from .pipeline import APPipeline
from .synth import generate
from .synth.render import SEEN_LAYOUTS


def _extractor(name: str, model: str):
    if name == "rules":
        return RuleBasedExtractor()
    from .extraction.claude import ClaudeExtractor

    return ClaudeExtractor(model=model)


def cmd_generate(args: argparse.Namespace) -> int:
    ds = generate(args.n, seed=args.seed)
    out = Path(args.out)
    (out / "invoices").mkdir(parents=True, exist_ok=True)
    with open(out / "labels.jsonl", "w") as f:
        for d in ds.docs:
            (out / "invoices" / f"{d.doc_id}.txt").write_text(d.text)
            f.write(
                json.dumps(
                    {
                        "doc_id": d.doc_id,
                        "layout": d.layout,
                        "scenario": d.scenario,
                        "scanned": d.noisy,
                        "expected": sorted(e.value for e in d.expected),
                        "truth": asdict(d.truth),
                    },
                    default=str,
                )
                + "\n"
            )
    masters = {
        "buyer": asdict(ds.buyer),
        "vendors": [asdict(v) for v in ds.vendors],
        "purchase_orders": [asdict(p) for p in ds.pos.values()],
        "goods_receipts": [asdict(g) for gs in ds.grns.values() for g in gs],
    }
    (out / "masters.json").write_text(json.dumps(masters, indent=1, default=str))
    print(f"Wrote {len(ds.docs)} invoices, {len(ds.pos)} POs and {len(ds.vendors)} vendors to {out}")
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    ext = _extractor(args.extractor, args.model)
    model = args.model if args.extractor == "claude" else ""
    reports = [run_benchmark(generate(args.n, seed=args.seed, layouts=SEEN_LAYOUTS), ext, "Known layouts", llm_model=model)]
    if args.unseen:
        reports.append(
            run_benchmark(generate(args.unseen, seed=args.seed + 1, layouts=("compact",)), ext, "Unseen layout", llm_model=model)
        )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"benchmark-{args.extractor}.json").write_text("[\n" + ",\n".join(r.to_json() for r in reports) + "\n]\n")
    md = to_markdown(reports)
    (out / f"benchmark-{args.extractor}.md").write_text(md + "\n")
    print(md)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """End to end on 40 invoices: process, approve, authorise and release one payment batch."""
    ds = generate(40, seed=args.seed)
    pipe = APPipeline(ds.buyer.gstin, ds.vendors, ds.pos, ds.grns, RuleBasedExtractor(), ds.today)
    outcomes = pipe.run((d.doc_id, d.text) for d in ds.docs)
    tally = MockTally("Acme Event Infra Pvt Ltd")
    for o in outcomes:
        r = o.result
        print(f"{r.doc_id}  {r.decision:<19} {', '.join(sorted(t.value for t in r.exception_types)) or '-'}")
        if o.posting:
            tally.post_purchase(o.posting)
    held = next((o for o in outcomes if o.draft), None)
    if held and held.draft:
        print("\nVendor draft (not sent):\n" + held.draft.body)

    people = {
        "u_asha": Person("u_asha", "Asha (AP)", frozenset({"ap_clerk"})),
        "u_dev": Person("u_dev", "Dev (dept head)", frozenset({"dept_head"})),
        "u_nisha": Person("u_nisha", "Nisha (controller)", frozenset({"finance_controller", "payment_authoriser"})),
        "u_cfo": Person("u_cfo", "Farhan (CFO)", frozenset({"cfo", "payment_authoriser"})),
        "agent": Person("agent", "AP agent", frozenset({"ap_clerk", "payment_authoriser"}), is_human=False),
    }
    now = dt.datetime(2026, 12, 15, 11, 0)
    approved = []
    for o in outcomes:
        r = o.result
        if r.decision != "ready_for_approval" or r.invoice is None:
            continue
        po = ds.pos[r.invoice.po_number]
        req = ApprovalRequest(r.doc_id, r.invoice.grand_total, r.approval_chain, po.requester)
        try:
            req.approve(people["agent"], now)
        except ApprovalError as e:
            if not approved:
                print(f"\nAgent tried to approve {r.doc_id}: refused ({e})")
        for role in r.approval_chain:
            who = next(p for p in people.values() if role in p.roles and p.is_human)
            req.approve(who, now)
        vendor = next(v for v in ds.vendors if v.gstin == r.invoice.supplier_gstin)
        approved.append(
            (
                req,
                PaymentLine(
                    r.doc_id,
                    r.invoice.invoice_number,
                    vendor.name,
                    vendor.gstin,
                    r.invoice.grand_total,
                    max(ds.today, r.invoice.invoice_date + dt.timedelta(days=vendor.payment_terms_days)),
                ),
            )
        )

    key = os.environ.get("FINOPS_SIGNING_KEY", "").encode() or secrets.token_bytes(32)
    desk = PaymentDesk(key, people)
    batch = desk.prepare("PAY-2026-12-15-01", "agent", approved[:5])
    print(f"\nBatch {batch.batch_id}: {len(batch.lines)} invoices, Rs {batch.total:,.2f}, prepared by the agent")
    try:
        desk.release(batch, [])
    except PaymentError as e:
        print(f"Release without a human signature: refused ({e})")
    signer = Signer(key)
    try:
        signer.authorise(batch, people["agent"], now)
    except PaymentError as e:
        print(f"Agent tried to sign: refused ({e})")
    auths = [signer.authorise(batch, people["u_nisha"], now)]
    if batch.total > desk.dual_control_above:
        auths.append(signer.authorise(batch, people["u_cfo"], now))
    csv_text = desk.release(batch, auths)
    print(f"Released after {len(auths)} human signature(s). Bank instruction file:\n{csv_text}")
    try:
        desk.release(batch, auths)
    except PaymentError as e:
        print(f"Releasing the same batch again: refused ({e})")
    print(f"Tally vouchers prepared: {len(tally.received)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="finops", description="Accounts payable automation for Indian businesses")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate", help="write a synthetic labelled dataset to disk")
    g.add_argument("--n", type=int, default=500)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--out", default="data")
    b = sub.add_parser("bench", help="measure time, accuracy, exceptions and cost per invoice")
    b.add_argument("--n", type=int, default=1000)
    b.add_argument("--unseen", type=int, default=300, help="invoices in a layout the rule extractor was not written for (0 to skip)")
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--extractor", choices=["rules", "claude"], default="rules")
    b.add_argument("--model", default="claude-opus-5-5")
    b.add_argument("--out", default="results")
    d = sub.add_parser("demo", help="process, approve and release one payment batch end to end")
    d.add_argument("--seed", type=int, default=7)
    args = p.parse_args(argv)
    return {"generate": cmd_generate, "bench": cmd_bench, "demo": cmd_demo}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
