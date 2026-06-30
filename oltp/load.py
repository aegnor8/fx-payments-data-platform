"""
load.py — populate the FX payments Postgres OLTP (source of record only).

This script never touches Snowflake. See sync_to_snowflake.py for the EL step.

Run from the repo root:
  python -m oltp.load backfill [--businesses N]
  python -m oltp.load simulate-day [--date YYYY-MM-DD]
"""

import argparse
import os
import random
import uuid
from datetime import date, datetime, time, timedelta

import psycopg.rows
from dotenv import load_dotenv
from faker import Faker

from oltp.config import (
    BATCH_RATE,
    BATCH_TYPES,
    CCY_BY_COUNTRY,
    COUNTRIES,
    CURRENCIES,
    END_DATE,
    INDUSTRIES,
    N_BUSINESSES,
    N_PARTNERS,
    PARTNER_RATE,
    PARTNER_TIERS,
    PLANS,
    SAME_DAY_TRANSIT_RATE,
    SEED,
    START_DATE,
)
from oltp.db import connect_postgres
from oltp.domain import event_rows, lifecycle_plan, new_transaction_row, next_status

random.seed(SEED)
Faker.seed(SEED)
fake = Faker("en_US")


# ---------------------------------------------------------------------------
# Core insert helper
# ---------------------------------------------------------------------------

def insert(conn: psycopg.Connection, table: str, rows: list[dict]) -> int:
    """Bulk-insert rows into raw.<table>. Returns the number of rows inserted."""
    if not rows:
        return 0
    cols = list(rows[0].keys())
    sql = (
        f"INSERT INTO raw.{table} ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))})"
    )
    with conn.cursor() as cur:
        cur.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
    return len(rows)


# ---------------------------------------------------------------------------
# Backfill helpers
# ---------------------------------------------------------------------------

def _make_partners(n: int) -> list[dict]:
    """Generate n partners: tier is weighted, commission_rate derives from the tier,
    and they onboard before START_DATE."""
    tiers   = list(PARTNER_TIERS.keys())
    weights = [0.50, 0.35, 0.15]  # silver, gold, platinum
    result  = []
    pre_start = datetime.combine(START_DATE - timedelta(days=90), time())
    at_start  = datetime.combine(START_DATE, time())
    for _ in range(n):
        tier = random.choices(tiers, weights=weights)[0]
        result.append({
            "partner_id":      str(uuid.uuid4()),
            "name":            fake.company(),
            "tier":            tier,
            "commission_rate": PARTNER_TIERS[tier],
            "country_code":    random.choice(COUNTRIES),
            "created_at":      fake.date_time_between(
                start_date=pre_start, end_date=at_start
            ),
        })
    return result


def _make_business(created: datetime, partners: list[dict]) -> dict:
    """Generate one business record.

    PARTNER_RATE% of businesses are assigned to a referral partner.
    """
    cc = random.choice(COUNTRIES)
    partner_id = (
        random.choice(partners)["partner_id"]
        if partners and random.random() < PARTNER_RATE
        else None
    )
    return {
        "business_id":   str(uuid.uuid4()),
        "legal_name":    fake.company(),
        "industry":      random.choice(INDUSTRIES),
        "country_code":  cc,
        "home_currency": CCY_BY_COUNTRY[cc],
        "plan_tier":     random.choice(PLANS),
        "partner_id":    partner_id,
        "created_at":    created,
    }


def _make_counterparties(business_id: str, created: datetime) -> list[dict]:
    cps = []
    for _ in range(random.randint(2, 6)):
        ccp = random.choice(COUNTRIES)
        cps.append({
            "counterparty_id": str(uuid.uuid4()),
            "business_id":     business_id,
            "name":            fake.company(),
            "country_code":    ccp,
            "currency_code":   CCY_BY_COUNTRY[ccp],
            "relationship":    random.choice(["supplier", "client", "contractor"]),
            "created_at":      created,
        })
    return cps


def _make_batch(business_id: str, created_at: datetime) -> dict:
    """Generate one payment batch record for a business.

    Most batches are completed; a small fraction fail or stay pending.
    executed_at is set only when the batch has finished running.
    """
    batch_type = random.choices(
        BATCH_TYPES, weights=[0.60, 0.30, 0.10]
    )[0]
    status = random.choices(
        ["completed", "failed", "pending", "processing", "cancelled"],
        weights=[0.80, 0.08, 0.05, 0.04, 0.03],
    )[0]
    executed_at = None
    if status in ("completed", "failed"):
        executed_at = created_at + timedelta(hours=random.uniform(1, 24))
    return {
        "batch_id":     str(uuid.uuid4()),
        "business_id":  business_id,
        "batch_type":   batch_type,
        "status":       status,
        "scheduled_at": created_at,
        "executed_at":  executed_at,
        "created_at":   created_at,
    }


def backfill(conn: psycopg.Connection, n_businesses: int) -> None:
    """Drop and recreate the schema, then generate a full history through END_DATE.

    Transactions whose lifecycle hasn't reached a terminal state by END_DATE are
    left pending so simulate-day has something to advance.
    """
    conn.execute("DROP SCHEMA IF EXISTS raw CASCADE")
    conn.commit()
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "postgres", "schema.sql")) as f:
        conn.execute(f.read())
    conn.commit()

    insert(conn, "currencies", [
        {"currency_code": c[0], "currency_name": c[1], "decimals": c[2], "usd_per_unit": c[3]}
        for c in CURRENCIES
    ])

    partners = _make_partners(N_PARTNERS)
    insert(conn, "partners", partners)

    end_dt = datetime.combine(END_DATE, time(23, 59, 59))
    businesses, counterparties = [], []
    batches, transactions, events = [], [], []
    pending = 0

    for _ in range(n_businesses):
        created = fake.date_time_between(
            start_date=datetime.combine(START_DATE, time()),
            end_date=datetime.combine(END_DATE - timedelta(days=20), time()),
        )
        biz = _make_business(created, partners)
        businesses.append(biz)

        cps = _make_counterparties(biz["business_id"], created)
        counterparties.extend(cps)

        # Generate 0–3 payment batches for this business.
        # Each batch groups 2–5 transactions submitted together.
        n_batches = random.randint(0, 3)
        for _ in range(n_batches):
            batch_ts = fake.date_time_between(
                start_date=created,
                end_date=end_dt - timedelta(days=5),
            )
            batch = _make_batch(biz["business_id"], batch_ts)
            batches.append(batch)
            for _ in range(random.randint(2, 5)):
                cp  = random.choice(cps)
                txn = new_transaction_row(biz, cp, batch_ts, batch_id=batch["batch_id"])
                transactions.append(txn)
                plan     = lifecycle_plan(txn["payment_method"], batch_ts)
                realized = [(s, w) for s, w in plan if w <= end_dt]
                if len(realized) < len(plan):
                    pending += 1
                events.extend(event_rows(txn["transaction_id"], realized))

        # Generate standalone transactions (no batch).
        for _ in range(random.randint(5, 35)):
            cp  = random.choice(cps)
            ts  = fake.date_time_between(start_date=created, end_date=end_dt)
            txn = new_transaction_row(biz, cp, ts)
            transactions.append(txn)
            plan     = lifecycle_plan(txn["payment_method"], ts)
            realized = [(s, w) for s, w in plan if w <= end_dt]
            if len(realized) < len(plan):
                pending += 1
            events.extend(event_rows(txn["transaction_id"], realized))

    # Insert in FK-safe order.
    insert(conn, "businesses", businesses)
    insert(conn, "counterparties", counterparties)
    insert(conn, "payment_batches", batches)
    insert(conn, "transactions", transactions)
    insert(conn, "transaction_events", events)
    conn.commit()

    n_batch_txns = sum(1 for t in transactions if t["batch_id"] is not None)
    print(
        f"backfill: {len(partners)} partners, {len(businesses)} businesses, "
        f"{len(counterparties)} counterparties, {len(batches)} batches, "
        f"{len(transactions)} transactions ({n_batch_txns} in batches), "
        f"{len(events)} events ({pending} left pending)."
    )


# ---------------------------------------------------------------------------
# Simulate-day helpers
# ---------------------------------------------------------------------------

def _new_txn(biz: dict, cp: dict, ts: datetime, day_end: datetime,
             batch_id: str | None = None) -> tuple[dict, list[dict]]:
    """Build one transaction plus its same-day events (created, sometimes in_transit)."""
    txn = new_transaction_row(biz, cp, ts, batch_id=batch_id)
    plan = [("created", ts)]
    if random.random() < SAME_DAY_TRANSIT_RATE:
        in_transit = ts + timedelta(hours=random.uniform(1, 6))
        if in_transit <= day_end:
            plan.append(("in_transit", in_transit))
    return txn, event_rows(txn["transaction_id"], plan)


def _create_today(conn: psycopg.Connection, on_date: date) -> tuple[int, int, int]:
    """Create new transactions (some grouped into a batch) for on_date.

    Returns (n_transactions, n_events, n_batches).
    """
    now_base = datetime.combine(on_date, time(9, 0))
    day_end  = datetime.combine(on_date, time(23, 59, 59))
    new_batches, new_txns, new_events = [], [], []

    with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute("SELECT business_id, plan_tier FROM raw.businesses ORDER BY random() LIMIT 15")
        for b in cur.fetchall():
            cur.execute(
                "SELECT counterparty_id, currency_code FROM raw.counterparties WHERE business_id = %s",
                (b["business_id"],),
            )
            cps = cur.fetchall()
            if not cps:
                continue
            biz = {"business_id": b["business_id"], "plan_tier": b["plan_tier"]}

            if random.random() < BATCH_RATE:
                # One batch groups several transactions sharing its timestamp.
                ts = now_base + timedelta(minutes=random.randint(0, 300))
                batch = _make_batch(b["business_id"], ts)
                new_batches.append(batch)
                for _ in range(random.randint(2, 4)):
                    txn, events = _new_txn(biz, random.choice(cps), ts, day_end, batch["batch_id"])
                    new_txns.append(txn)
                    new_events.extend(events)
            else:
                # Standalone transactions, each with its own timestamp.
                for _ in range(random.randint(1, 4)):
                    ts = now_base + timedelta(minutes=random.randint(0, 600))
                    txn, events = _new_txn(biz, random.choice(cps), ts, day_end)
                    new_txns.append(txn)
                    new_events.extend(events)

    insert(conn, "payment_batches", new_batches)
    insert(conn, "transactions", new_txns)
    insert(conn, "transaction_events", new_events)
    return len(new_txns), len(new_events), len(new_batches)


def _advance_pending(conn: psycopg.Connection, on_date: date) -> int:
    """Append the next lifecycle event for a sample of pending transactions.

    Returns the number of events appended.
    """
    now_base = datetime.combine(on_date, time(9, 0))
    day_end  = datetime.combine(on_date, time(23, 59, 59))

    with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        cur.execute("""
            WITH last_evt AS (
                SELECT DISTINCT ON (transaction_id)
                       transaction_id, status, seq, event_at
                FROM raw.transaction_events
                ORDER BY transaction_id, seq DESC
            )
            SELECT transaction_id, status, seq, event_at
            FROM last_evt
            WHERE status IN ('created', 'in_transit')
            ORDER BY random()
            LIMIT 200
        """)
        pending = cur.fetchall()

    adv_events: list[dict] = []
    for r in pending:
        earliest = max(r["event_at"] + timedelta(hours=1), now_base)
        if earliest > day_end:
            continue
        span = int((day_end - earliest).total_seconds())
        when = earliest + timedelta(seconds=random.randint(0, span))
        adv_events.append({
            "event_id":       str(uuid.uuid4()),
            "transaction_id": r["transaction_id"],
            "status":         next_status(r["status"]),
            "seq":            r["seq"] + 1,
            "event_at":       when,
        })

    return insert(conn, "transaction_events", adv_events)


def simulate_day(conn: psycopg.Connection, on_date: date) -> None:
    """Append one business day of activity — new transactions and event advances.

    Nothing is ever updated; only new rows are inserted (append-only model).
    """
    n_txns, n_init, n_batches = _create_today(conn, on_date)
    n_adv = _advance_pending(conn, on_date)
    conn.commit()
    print(
        f"simulate-day {on_date}: +{n_batches} batches, +{n_txns} transactions, "
        f"+{n_init} initial events, "
        f"+{n_adv} advances (append-only, nothing updated)."
    )


def next_business_date(conn: psycopg.Connection) -> date:
    """Return the day after the most recent event already in the OLTP."""
    with conn.cursor() as cur:
        cur.execute("SELECT MAX(event_at) FROM raw.transaction_events")
        last = cur.fetchone()[0]
    if last is None:
        return END_DATE + timedelta(days=1)
    return last.date() + timedelta(days=1)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    load_dotenv()  # no-op if .env absent; real env vars take precedence
    ap = argparse.ArgumentParser(description="Populate the FX payments OLTP.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    bf = sub.add_parser("backfill", help="one-time historical load (drops and recreates schema)")
    bf.add_argument("--businesses", type=int, default=N_BUSINESSES,
                    help=f"number of businesses to generate (default: {N_BUSINESSES})")
    bf.add_argument("--yes", "-y", action="store_true",
                    help="skip the confirmation prompt")

    sd = sub.add_parser("simulate-day", help="append one business day of activity")
    sd.add_argument("--date", type=str, default=None,
                    help="date to simulate (YYYY-MM-DD); defaults to the day after last event")

    args = ap.parse_args()
    conn = connect_postgres()
    try:
        if args.cmd == "backfill":
            if not args.yes:
                answer = input(
                    "WARNING: backfill will DROP and recreate the entire raw schema.\n"
                    "Continue? [y/N] "
                )
                if answer.strip().lower() != "y":
                    print("Aborted.")
                    return
            backfill(conn, args.businesses)
        else:
            on_date = (
                datetime.strptime(args.date, "%Y-%m-%d").date()
                if args.date
                else next_business_date(conn)
            )
            simulate_day(conn, on_date)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
