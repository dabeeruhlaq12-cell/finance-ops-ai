import datetime as dt
from decimal import Decimal

import pytest

from finops.approvals import ApprovalError, ApprovalPolicy, ApprovalRequest, ApprovalState, Person
from finops.models import ExceptionType as E
from finops.models import Finding, Severity

NOW = dt.datetime(2026, 12, 15, 10, 0)
CLERK = Person("u_asha", "Asha", frozenset({"ap_clerk"}))
CLERK2 = Person("u_ravi", "Ravi", frozenset({"ap_clerk", "dept_head"}))
HEAD = Person("u_dev", "Dev", frozenset({"dept_head"}))
AGENT = Person("bot", "AP agent", frozenset({"ap_clerk", "dept_head"}), is_human=False)


def test_chain_grows_with_amount_and_findings():
    p = ApprovalPolicy()
    assert p.chain_for(Decimal(40000), []) == ("ap_clerk",)
    assert p.chain_for(Decimal(300000), []) == ("ap_clerk", "dept_head")
    assert p.chain_for(Decimal(3000000), [])[-1] == "cfo"
    pv = [Finding(E.PRICE_VARIANCE, Severity.REVIEW, "")]
    assert p.chain_for(Decimal(300000), pv) == ("ap_clerk", "dept_head", "procurement_head", "finance_controller")


def test_in_order_approval_completes():
    r = ApprovalRequest("D1", Decimal(300000), ("ap_clerk", "dept_head"), po_requester="u_rhea")
    r.approve(CLERK, NOW)
    assert r.next_role == "dept_head"
    r.approve(HEAD, NOW)
    assert r.state is ApprovalState.APPROVED


def test_controls():
    r = ApprovalRequest("D1", Decimal(300000), ("ap_clerk", "dept_head"), po_requester="u_dev")
    with pytest.raises(ApprovalError, match="not a human"):
        r.approve(AGENT, NOW)
    with pytest.raises(ApprovalError, match="does not hold"):
        r.approve(HEAD, NOW)
    r.approve(CLERK2, NOW)
    with pytest.raises(ApprovalError, match="already acted"):
        r.approve(CLERK2, NOW)
    with pytest.raises(ApprovalError, match="raised the PO"):
        r.approve(HEAD, NOW)


def test_override_needs_reason_and_reject_needs_reason():
    f = (Finding(E.PRICE_VARIANCE, Severity.REVIEW, "+4%"),)
    r = ApprovalRequest("D1", Decimal(1000), ("ap_clerk",), "u_x", open_findings=f)
    with pytest.raises(ApprovalError, match="reason"):
        r.approve(CLERK, NOW)
    r.approve(CLERK, NOW, "Rate revision approved by procurement on 2 Dec")
    assert r.state is ApprovalState.APPROVED
    r2 = ApprovalRequest("D2", Decimal(1000), ("ap_clerk",), "u_x")
    with pytest.raises(ApprovalError):
        r2.reject(CLERK, NOW, "  ")
    r2.reject(CLERK, NOW, "Wrong PO")
    assert r2.state is ApprovalState.REJECTED
    with pytest.raises(ApprovalError):
        r2.approve(CLERK2, NOW)
