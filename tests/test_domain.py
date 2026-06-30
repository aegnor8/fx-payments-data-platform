"""
Unit tests for oltp/domain.py — pure functions, no I/O, no database.

Run with:
  pytest tests/test_domain.py -v
"""

import random
import uuid
from datetime import datetime

from oltp.domain import event_rows, lifecycle_plan, new_transaction_row, next_status

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

BUSINESS = {
    "business_id": str(uuid.uuid4()),
    "plan_tier":   "standard",
}

COUNTERPARTY = {
    "counterparty_id": str(uuid.uuid4()),
    "currency_code":   "EUR",
}

CREATED_AT = datetime(2024, 3, 15, 9, 0, 0)


# ---------------------------------------------------------------------------
# new_transaction_row
# ---------------------------------------------------------------------------

class TestNewTransactionRow:
    def test_required_keys_present(self):
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)
        expected = {
            "transaction_id", "business_id", "counterparty_id", "batch_id",
            "direction", "payment_method", "amount", "currency_code",
            "amount_usd", "fee_usd", "created_at",
        }
        assert expected == set(row.keys())

    def test_batch_id_none_by_default(self):
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)
        assert row["batch_id"] is None

    def test_batch_id_propagated(self):
        bid = str(uuid.uuid4())
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT, batch_id=bid)
        assert row["batch_id"] == bid

    def test_currency_matches_counterparty(self):
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)
        assert row["currency_code"] == COUNTERPARTY["currency_code"]

    def test_amounts_positive(self):
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)
        assert row["amount"] > 0
        assert row["amount_usd"] > 0
        assert row["fee_usd"] > 0

    def test_direction_valid(self):
        directions = {
            new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)["direction"]
            for _ in range(50)
        }
        assert directions <= {"inbound", "outbound"}

    def test_payment_method_valid(self):
        valid = {"ach", "wire", "swift", "local_rail"}
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)
        assert row["payment_method"] in valid

    def test_created_at_preserved(self):
        row = new_transaction_row(BUSINESS, COUNTERPARTY, CREATED_AT)
        assert row["created_at"] == CREATED_AT


# ---------------------------------------------------------------------------
# lifecycle_plan
# ---------------------------------------------------------------------------

class TestLifecyclePlan:
    def test_starts_with_created(self):
        plan = lifecycle_plan("ach", CREATED_AT)
        assert plan[0] == ("created", CREATED_AT)

    def test_second_event_is_in_transit(self):
        plan = lifecycle_plan("wire", CREATED_AT)
        assert plan[1][0] == "in_transit"

    def test_terminal_event_is_settled_or_failed(self):
        for method in ("ach", "wire", "swift", "local_rail"):
            plan = lifecycle_plan(method, CREATED_AT)
            assert plan[-1][0] in ("settled", "failed")

    def test_events_are_chronological(self):
        plan = lifecycle_plan("swift", CREATED_AT)
        times = [t for _, t in plan]
        assert times == sorted(times)

    def test_in_transit_after_created(self):
        plan = lifecycle_plan("local_rail", CREATED_AT)
        assert plan[1][1] > plan[0][1]

    def test_terminal_after_in_transit(self):
        plan = lifecycle_plan("ach", CREATED_AT)
        assert plan[2][1] > plan[1][1]


# ---------------------------------------------------------------------------
# event_rows
# ---------------------------------------------------------------------------

class TestEventRows:
    def test_row_count_matches_plan(self):
        plan = lifecycle_plan("ach", CREATED_AT)
        rows = event_rows("txn-123", plan)
        assert len(rows) == len(plan)

    def test_seq_is_zero_based(self):
        plan = [("created", CREATED_AT)]
        rows = event_rows("txn-123", plan)
        assert rows[0]["seq"] == 0

    def test_seq_increments(self):
        plan = lifecycle_plan("wire", CREATED_AT)
        rows = event_rows("txn-123", plan)
        seqs = [r["seq"] for r in rows]
        assert seqs == list(range(len(plan)))

    def test_transaction_id_propagated(self):
        plan = lifecycle_plan("ach", CREATED_AT)
        rows = event_rows("txn-abc", plan)
        assert all(r["transaction_id"] == "txn-abc" for r in rows)

    def test_each_row_has_unique_event_id(self):
        plan = lifecycle_plan("ach", CREATED_AT)
        rows = event_rows("txn-123", plan)
        ids = [r["event_id"] for r in rows]
        assert len(ids) == len(set(ids))


# ---------------------------------------------------------------------------
# next_status
# ---------------------------------------------------------------------------

class TestNextStatus:
    def test_created_always_goes_to_in_transit(self):
        for _ in range(20):
            assert next_status("created") == "in_transit"

    def test_in_transit_goes_to_settled_or_failed(self):
        results = {next_status("in_transit") for _ in range(100)}
        assert results <= {"settled", "failed"}

    def test_in_transit_mostly_settles(self):
        random.seed(0)
        outcomes = [next_status("in_transit") for _ in range(1000)]
        settled_rate = outcomes.count("settled") / len(outcomes)
        # FAIL_RATE = 0.05, so settled rate should be ~0.95
        assert 0.88 < settled_rate < 1.0
