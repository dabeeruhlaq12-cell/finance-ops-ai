import random
from decimal import Decimal

import pytest

from finops.bench import compare
from finops.extraction.base import parse_amount, parse_date, repair_gstin
from finops.extraction.rules import RuleBasedExtractor
from finops.synth.generator import generate, make_gstin
from finops.synth.render import LAYOUTS, SEEN_LAYOUTS, inr


def test_indian_grouping():
    assert inr(Decimal("1234567.5")) == "12,34,567.50"
    assert inr(Decimal("999")) == "999.00"
    assert parse_amount("Rs. 12,34,567.50") == Decimal("1234567.50")
    assert parse_amount("1,25O.00") == Decimal("1250.00")  # scanner read 0 as O


def test_dates():
    assert parse_date("05-12-2026").isoformat() == "2026-12-05"
    assert parse_date("5-Dec-26").isoformat() == "2026-12-05"
    assert parse_date("O5/12/2026").isoformat() == "2026-12-05"
    assert parse_date("31-02-2026") is None


def test_gstin_repair_only_when_it_produces_a_valid_gstin():
    rng = random.Random(3)
    swap = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B"})
    repaired = 0
    for _ in range(50):
        g = make_gstin(rng, "23", "C", "A")
        misread = g[:7] + g[7:11].translate(swap) + g[11:]
        if misread != g:
            assert repair_gstin(misread) == (g, True)
            repaired += 1
    assert repaired > 10
    g = make_gstin(random.Random(8), "23", "C", "A")
    assert repair_gstin(g[:12] + "I" + g[13:]) == (g, True)  # entity number 1 read as I; the check digit confirms the fix
    assert repair_gstin("23ZZACA1234B1Z0")[0] == "23ZZACA1234B1Z0"  # still invalid: left alone for validation to report


@pytest.mark.parametrize("layout", SEEN_LAYOUTS)
def test_clean_documents_extract_exactly(layout):
    ds = generate(60, seed=11, scanned_share=0.0, layouts=(layout,))
    ex = RuleBasedExtractor()
    for d in ds.docs:
        got = ex.extract(d.text, d.doc_id)
        assert got.missing == [], (d.doc_id, got.missing)
        bad = [k for k, ok in compare(d.truth, got.invoice).items() if not ok]
        assert bad == [], (d.doc_id, layout, bad)


def test_unseen_layout_is_reported_missing_not_guessed():
    ds = generate(5, seed=11, scanned_share=0.0, layouts=("compact",))
    res = RuleBasedExtractor().extract(ds.docs[0].text, "x")
    assert "supplier_gstin" in res.missing and "lines" in res.missing
    assert "compact" in LAYOUTS
