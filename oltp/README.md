# OLTP Generator and Replication

This package fills a cross-border B2B payments database in Postgres (`load.py`) and
replicates it incrementally to Snowflake (`sync_to_snowflake.py`). dbt then consumes
the Snowflake raw tables separately.

## Event-sourcing model

Two tables model the state of a payment.

| Table | Behaviour |
|---|---|
| `transactions` | Immutable. One row per payment, written once, with no status column. |
| `transaction_events` | Append-only. One row per status change, never updated. |

A payment's lifecycle is `created`, then `in_transit`, then `settled` or `failed`.
The current status is derived from the latest event of a transaction, not stored on
the transaction row. This keeps both tables append-friendly and maps cleanly to dbt's
incremental strategies.

## CDC watermark

Every table has a `loaded_at` column that defaults to `now()` at insert time. The
replication is stateless, because the watermark lives in the data itself:

1. Read `MAX(loaded_at)` from the Snowflake destination.
2. Extract from Postgres with `WHERE loaded_at >= watermark`.
3. MERGE into Snowflake on the primary key.

The filter uses `>=` rather than `>` because many rows can share the same `loaded_at`
at the boundary. The primary-key MERGE removes the re-pulled duplicates, so every run
is idempotent. `write_pandas` runs with `use_logical_type=True` so timestamps land as
native `TIMESTAMP_NTZ` instead of epoch integers.

## Files

| File | Role |
|---|---|
| `config.py` | Env settings and domain constants (currencies, fees, partners). No I/O. |
| `db.py` | `connect_postgres()`, the shared Postgres connection factory. |
| `domain.py` | Pure data-generation logic. No I/O, fully tested. |
| `load.py` | `backfill` and `simulate-day` CLI. Writes to Postgres only. |
| `sync_to_snowflake.py` | Replication. Reads Postgres, writes Snowflake. |
| `postgres/schema.sql` | DDL for the 7 raw tables, all with `loaded_at`. |

## Configuration

Both scripts auto-load `.env`, and real environment variables take precedence.

```
DATABASE_URL=postgresql://fxpay:fxpay@localhost:5433/fx_payments
SNOWFLAKE_ACCOUNT=...  SNOWFLAKE_USER=...  SNOWFLAKE_PASSWORD=...  SNOWFLAKE_WAREHOUSE=...
# optional: SNOWFLAKE_DATABASE=FX_PAYMENTS  SNOWFLAKE_SCHEMA=RAW  SNOWFLAKE_ROLE=...
```

## Commands

Run these from the repo root.

```bash
python -m oltp.load backfill                 # one-time history load (drops & recreates raw)
python -m oltp.load simulate-day             # advance one day past the latest event
python -m oltp.load simulate-day --date 2024-07-15

python -m oltp.sync_to_snowflake             # incremental sync
python -m oltp.sync_to_snowflake --full      # full reload (first run or schema change)
python -m oltp.sync_to_snowflake --tables transactions transaction_events
```

`simulate-day` takes its date from `MAX(event_at) + 1 day`, so it advances the
simulation's own clock one day at a time, independent of the real calendar date.
