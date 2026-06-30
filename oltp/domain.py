"""
domain.py — pure data-generation functions for the FX payments OLTP.

No database or filesystem access. All randomness comes from the caller's
random state (seeded in load.py at startup).
"""

import random
import uuid
from datetime import datetime, timedelta
from typing import Any

from oltp.config import DEC, FAIL_RATE, FLAT_FEE, METHODS, PLAN_FEE, SETTLE_HOURS, USD


def new_transaction_row(
    biz: dict[str, Any],
    cp: dict[str, Any],
    created_at: datetime,
    batch_id: str | None = None,
) -> dict[str, Any]:
    """Return a dict representing one new transaction (not yet inserted).

    batch_id is optional. None means this is a standalone transaction.
    """
    ccy = cp["currency_code"]
    amount = round(random.uniform(200, 80_000), DEC[ccy])
    method = random.choice(METHODS)
    amount_usd = amount * USD[ccy]
    fee_rate = PLAN_FEE[biz["plan_tier"]]
    return {
        "transaction_id":  str(uuid.uuid4()),
        "business_id":     biz["business_id"],
        "counterparty_id": cp["counterparty_id"],
        "batch_id":        batch_id,
        "direction":       random.choices(["outbound", "inbound"], weights=[6, 4])[0],
        "payment_method":  method,
        "amount":          amount,
        "currency_code":   ccy,
        "amount_usd":      round(amount_usd, 2),
        "fee_usd":         round(amount_usd * fee_rate + FLAT_FEE[method], 2),
        "created_at":      created_at,
    }


def lifecycle_plan(
    method: str,
    created_at: datetime,
) -> list[tuple[str, datetime]]:
    """Return the full intended event timeline for a transaction.

    Returns (status, event_at) pairs across the full lifecycle. FAIL_RATE of
    transactions fail at in_transit; the rest settle. Times are spread using
    SETTLE_HOURS so events naturally land on later calendar days.
    """
    lo, hi = SETTLE_HOURS[method]
    t1 = created_at + timedelta(hours=random.uniform(lo * 0.3, hi * 0.3))
    t2 = t1 + timedelta(hours=random.uniform(lo, hi))
    terminal = "failed" if random.random() < FAIL_RATE else "settled"
    return [("created", created_at), ("in_transit", t1), (terminal, t2)]


def event_rows(
    txn_id: str,
    plan: list[tuple[str, datetime]],
) -> list[dict[str, Any]]:
    """Convert a lifecycle plan into insertable transaction_events rows."""
    return [
        {
            "event_id":       str(uuid.uuid4()),
            "transaction_id": txn_id,
            "status":         status,
            "seq":            i,
            "event_at":       when,
        }
        for i, (status, when) in enumerate(plan)
    ]


def next_status(current: str) -> str:
    """Return the next lifecycle status after `current`.

    created -> in_transit always. in_transit -> failed at FAIL_RATE, else settled.
    """
    if current == "created":
        return "in_transit"
    return "failed" if random.random() < FAIL_RATE else "settled"
