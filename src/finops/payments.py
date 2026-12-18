"""Human authorisation before any financial transaction.

The AI pipeline in this repository never moves money. The furthest it can go
is to put fully approved invoices into a ``PaymentBatch``. Turning a batch into
a bank instruction file needs a ``PaymentAuthorization``: an HMAC signature, by
a named human, over the exact contents of the batch (every payee, invoice and
amount). Change one rupee after signing and release fails.

Controls enforced in ``PaymentDesk.release``:

1. Only invoices whose approval chain finished can be in a batch.
2. The authoriser is a human identity holding the ``payment_authoriser`` role,
   and is not the person who prepared the batch.
3. Batches above ``dual_control_above`` need two different authorisers.
4. The signature must match the batch digest (no edits after signing).
5. No invoice is paid twice, across batches (an idempotency ledger).

The signing key is read from the environment by the deployment that hosts the
authorisation UI. Agent code paths receive a ``PaymentDesk`` without it, so an
agent can prepare a batch but cannot produce a valid signature. The sister
project ``agentcheck`` model-checks the same two invariants (approval before
payment, no double payment) over agent traces.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import io
import json
from dataclasses import dataclass, field
from decimal import Decimal

from .approvals import ApprovalRequest, ApprovalState, Person
from .models import money


class PaymentError(Exception):
    pass


@dataclass(frozen=True)
class PaymentLine:
    doc_id: str
    invoice_number: str
    payee_name: str
    payee_gstin: str
    amount: Decimal
    due_on: dt.date


@dataclass(frozen=True)
class PaymentBatch:
    batch_id: str
    prepared_by: str
    lines: tuple[PaymentLine, ...]

    @property
    def total(self) -> Decimal:
        return money(sum((ln.amount for ln in self.lines), Decimal(0)))

    def digest(self) -> str:
        body = {
            "batch_id": self.batch_id,
            "prepared_by": self.prepared_by,
            "lines": [[ln.doc_id, ln.invoice_number, ln.payee_gstin, str(ln.amount), ln.due_on.isoformat()] for ln in self.lines],
            "total": str(self.total),
        }
        return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class PaymentAuthorization:
    batch_digest: str
    authoriser_id: str
    signed_at: dt.datetime
    signature: str


def _sign(key: bytes, digest: str, user_id: str, at: dt.datetime) -> str:
    return hmac.new(key, f"{digest}|{user_id}|{at.isoformat()}".encode(), hashlib.sha256).hexdigest()


class Signer:
    """Held only by the human-facing authorisation service, never by the agent."""

    def __init__(self, key: bytes) -> None:
        if len(key) < 32:
            raise ValueError("signing key must be at least 32 bytes")
        self._key = key

    def authorise(self, batch: PaymentBatch, person: Person, at: dt.datetime) -> PaymentAuthorization:
        if not person.is_human:
            raise PaymentError(f"{person.user_id} is not a human identity")
        if "payment_authoriser" not in person.roles:
            raise PaymentError(f"{person.user_id} does not hold payment_authoriser")
        d = batch.digest()
        return PaymentAuthorization(d, person.user_id, at, _sign(self._key, d, person.user_id, at))


@dataclass
class PaymentDesk:
    verify_key: bytes
    people: dict[str, Person]
    dual_control_above: Decimal = Decimal("1000000")
    paid: dict[str, str] = field(default_factory=dict)  # doc_id -> batch_id

    def prepare(self, batch_id: str, prepared_by: str, approved: list[tuple[ApprovalRequest, PaymentLine]]) -> PaymentBatch:
        lines = []
        for req, line in approved:
            if req.state is not ApprovalState.APPROVED:
                raise PaymentError(f"{req.doc_id} is {req.state.value}, not approved")
            if req.doc_id in self.paid:
                raise PaymentError(f"{req.doc_id} was already paid in {self.paid[req.doc_id]}")
            lines.append(line)
        return PaymentBatch(batch_id, prepared_by, tuple(lines))

    def release(self, batch: PaymentBatch, auths: list[PaymentAuthorization]) -> str:
        """Verify every control, mark invoices paid, and return a bank instruction CSV."""
        if not auths:
            raise PaymentError("No human authorisation: nothing is released")
        digest = batch.digest()
        signers = set()
        for a in auths:
            person = self.people.get(a.authoriser_id)
            if person is None or not person.is_human or "payment_authoriser" not in person.roles:
                raise PaymentError(f"{a.authoriser_id} cannot authorise payments")
            if a.authoriser_id == batch.prepared_by:
                raise PaymentError("The person who prepared a batch cannot authorise it")
            if a.batch_digest != digest:
                raise PaymentError("Batch changed after it was authorised")
            if not hmac.compare_digest(a.signature, _sign(self.verify_key, digest, a.authoriser_id, a.signed_at)):
                raise PaymentError(f"Signature from {a.authoriser_id} does not verify")
            signers.add(a.authoriser_id)
        if batch.total > self.dual_control_above and len(signers) < 2:
            raise PaymentError(f"Batch total {batch.total} needs two different authorisers")
        seen = set()
        for ln in batch.lines:
            if ln.doc_id in self.paid or ln.doc_id in seen:
                raise PaymentError(f"{ln.doc_id} would be paid twice")
            seen.add(ln.doc_id)
        for ln in batch.lines:
            self.paid[ln.doc_id] = batch.batch_id
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["batch_id", "doc_id", "invoice_number", "payee", "payee_gstin", "amount_inr", "value_date"])
        for ln in batch.lines:
            w.writerow(
                [batch.batch_id, ln.doc_id, ln.invoice_number, ln.payee_name, ln.payee_gstin, f"{ln.amount:.2f}", ln.due_on.isoformat()]
            )
        return buf.getvalue()
