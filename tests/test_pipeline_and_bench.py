import json
from types import SimpleNamespace

import pytest

from finops.bench import run_benchmark
from finops.extraction.claude import ClaudeExtractor
from finops.extraction.rules import RuleBasedExtractor
from finops.models import ExceptionType as E
from finops.pipeline import APPipeline
from finops.synth.generator import generate
from finops.vendor_comms import draft_for


def test_generation_is_deterministic():
    a, b = generate(80, seed=3), generate(80, seed=3)
    assert [d.text for d in a.docs] == [d.text for d in b.docs]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_defective_invoice_goes_straight_to_approval(seed):
    ds = generate(300, seed=seed)
    r = run_benchmark(ds, RuleBasedExtractor(), "t")
    assert r.detection["defective_passed_straight_through"] == 0
    assert r.detection["straight_through_with_wrong_key_field"] == 0
    assert r.routing["postings_balanced"]


def test_unseen_layout_is_held_not_paid():
    ds = generate(40, seed=5, layouts=("compact",))
    r = run_benchmark(ds, RuleBasedExtractor(), "t")
    assert r.routing["straight_through_pct"] == 0.0
    assert r.routing["on_hold_pct"] == 100.0


def test_held_invoice_gets_a_draft_that_is_never_sent():
    ds = generate(120, seed=4)
    pipe = APPipeline(ds.buyer.gstin, ds.vendors, ds.pos, ds.grns, RuleBasedExtractor(), ds.today)
    drafts = [o.draft for o in pipe.run((d.doc_id, d.text) for d in ds.docs) if o.draft]
    assert drafts and all(dr.status == "draft" for dr in drafts)
    assert all(dr.body.startswith("Dear ") for dr in drafts)


def test_duplicate_only_draft_mentions_it(world):
    from finops.models import Finding, Severity

    from .conftest import make_invoice

    d = draft_for(make_invoice(world), world["vendors"][0], [Finding(E.DUPLICATE_EXACT, Severity.BLOCK, "")])
    assert "already received" in d.body and d.to == world["vendors"][0].email


class FakeClient:
    """Stands in for anthropic.Anthropic(); no network."""

    def __init__(self, payload, stop="end_turn"):
        self.payload, self.stop, self.calls = payload, stop, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        return SimpleNamespace(
            stop_reason=self.stop,
            usage=SimpleNamespace(input_tokens=900, output_tokens=300),
            content=[SimpleNamespace(type="thinking", text=""), SimpleNamespace(type="text", text=json.dumps(self.payload))],
        )


def _payload(inv):
    return {
        "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat(),
        "supplier_name": inv.supplier_name,
        "supplier_gstin": inv.supplier_gstin,
        "buyer_gstin": inv.buyer_gstin,
        "place_of_supply_code": inv.place_of_supply,
        "po_number": inv.po_number,
        "irn": inv.irn,
        "lines": [
            {
                "item_code": ln.item_code,
                "description": ln.description,
                "hsn_sac": ln.hsn_sac,
                "qty": str(ln.qty),
                "unit_price": str(ln.unit_price),
                "gst_rate": str(ln.gst_rate),
                "taxable_value": str(ln.taxable_value),
            }
            for ln in inv.lines
        ],
        "taxable_total": str(inv.taxable_total),
        "cgst": str(inv.cgst),
        "sgst": str(inv.sgst),
        "igst": str(inv.igst),
        "grand_total": str(inv.grand_total),
    }


def test_claude_extractor_parses_and_counts_tokens():
    from finops.bench import compare

    d = generate(3, seed=2).docs[0]
    client = FakeClient(_payload(d.truth))
    res = ClaudeExtractor(client=client).extract(d.text, d.doc_id)
    assert all(compare(d.truth, res.invoice).values())
    assert (res.input_tokens, res.output_tokens) == (900, 300)
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["output_config"]["format"]["type"] == "json_schema"
    assert d.text in call["messages"][0]["content"]


def test_claude_refusal_becomes_an_exception_not_a_guess():
    ds = generate(3, seed=2)
    pipe = APPipeline(ds.buyer.gstin, ds.vendors, ds.pos, ds.grns, ClaudeExtractor(client=FakeClient({}, stop="refusal")), ds.today)
    out = pipe.process("x", ds.docs[0].text)
    assert out.result.decision == "on_hold"
    assert E.EXTRACTION_INCOMPLETE in out.result.exception_types
