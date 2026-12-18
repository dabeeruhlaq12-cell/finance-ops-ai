"""Multi-level approval routing and the approval state machine.

Routing is a policy, so it lives in data: amount bands decide the base chain,
and certain findings add a step (a price above PO needs procurement to agree,
any overridden finding needs the finance controller). The workflow enforces
three controls that auditors look for:

* approvals happen in order, one role at a time;
* nobody approves an invoice for a PO they raised (segregation of duties);
* one person cannot fill two steps of the same chain.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum

from .models import ExceptionType, Finding, Severity


@dataclass(frozen=True)
class Person:
    user_id: str
    name: str
    roles: frozenset[str]
    is_human: bool = True  # service and AI identities are never human


@dataclass(frozen=True)
class AmountBand:
    up_to: Decimal | None  # None = no upper limit
    roles: tuple[str, ...]


DEFAULT_BANDS: tuple[AmountBand, ...] = (
    AmountBand(Decimal("50000"), ("ap_clerk",)),
    AmountBand(Decimal("500000"), ("ap_clerk", "dept_head")),
    AmountBand(Decimal("2500000"), ("ap_clerk", "dept_head", "finance_controller")),
    AmountBand(None, ("ap_clerk", "dept_head", "finance_controller", "cfo")),
)


@dataclass(frozen=True)
class ApprovalPolicy:
    bands: tuple[AmountBand, ...] = DEFAULT_BANDS

    def chain_for(self, amount: Decimal, findings: list[Finding]) -> tuple[str, ...]:
        chain = list(next(b.roles for b in self.bands if b.up_to is None or amount <= b.up_to))
        types = {f.type for f in findings}
        if ExceptionType.PRICE_VARIANCE in types and "procurement_head" not in chain:
            chain.insert(min(2, len(chain)), "procurement_head")
        if any(f.severity is Severity.REVIEW for f in findings) and "finance_controller" not in chain:
            chain.append("finance_controller")
        return tuple(chain)


class ApprovalState(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ApprovalError(Exception):
    pass


@dataclass(frozen=True)
class ApprovalStep:
    role: str
    user_id: str
    decision: str
    at: dt.datetime
    comment: str


@dataclass
class ApprovalRequest:
    doc_id: str
    amount: Decimal
    chain: tuple[str, ...]
    po_requester: str
    open_findings: tuple[Finding, ...] = ()
    history: list[ApprovalStep] = field(default_factory=list)
    state: ApprovalState = ApprovalState.PENDING

    @property
    def next_role(self) -> str | None:
        done = sum(1 for s in self.history if s.decision == "approve")
        return self.chain[done] if self.state is ApprovalState.PENDING and done < len(self.chain) else None

    def _check_actor(self, person: Person) -> str:
        if self.state is not ApprovalState.PENDING:
            raise ApprovalError(f"{self.doc_id} is already {self.state.value}")
        role = self.next_role
        if role is None:
            raise ApprovalError(f"{self.doc_id} has no open step")
        if not person.is_human:
            raise ApprovalError(f"{person.user_id} is not a human identity and cannot approve")
        if role not in person.roles:
            raise ApprovalError(f"{person.user_id} does not hold role {role}")
        if person.user_id == self.po_requester:
            raise ApprovalError(f"{person.user_id} raised the PO and cannot approve its invoice")
        if any(s.user_id == person.user_id for s in self.history):
            raise ApprovalError(f"{person.user_id} has already acted on {self.doc_id}")
        return role

    def approve(self, person: Person, at: dt.datetime, comment: str = "") -> None:
        role = self._check_actor(person)
        if self.open_findings and not comment.strip():
            raise ApprovalError("Approving an invoice with open findings needs a written reason")
        self.history.append(ApprovalStep(role, person.user_id, "approve", at, comment))
        if self.next_role is None:
            self.state = ApprovalState.APPROVED

    def reject(self, person: Person, at: dt.datetime, comment: str) -> None:
        role = self._check_actor(person)
        if not comment.strip():
            raise ApprovalError("A rejection needs a reason the vendor can act on")
        self.history.append(ApprovalStep(role, person.user_id, "reject", at, comment))
        self.state = ApprovalState.REJECTED
