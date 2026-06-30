"""
sync_to_snowflake.py — incremental EL from Postgres (OLTP) to Snowflake (OLAP).

Reads new rows from Postgres using a loaded_at watermark, then merges them into
Snowflake. Generates no data of its own — it only replicates what load.py wrote.

Run from the repo root:
  python -m oltp.sync_to_snowflake               # incremental (>= watermark + dedup)
  python -m oltp.sync_to_snowflake --full        # ignore watermark, reload everything
  python -m oltp.sync_to_snowflake --tables transactions transaction_events
"""

import argparse
import sys
import time
from typing import Any

import pandas as pd
from dotenv import load_dotenv

try:
    import snowflake.connector
    from snowflake.connector.pandas_tools import write_pandas
except ImportError:
    print(
        "Missing dependency. Install with:\n"
        "  pip install 'snowflake-connector-python[pandas]'",
        file=sys.stderr,
    )
    raise

from oltp.config import LOAD_ORDER, TABLES, sf_settings
from oltp.db import connect_postgres


def _retry(fn, *, retries: int = 3, delay: int = 5, label: str = "") -> Any:
    """Call fn(), retrying up to `retries` times on exception with linear backoff."""
    for attempt in range(retries):
        try:
            return fn()
        except Exception as exc:
            if attempt == retries - 1:
                raise
            wait = delay * (attempt + 1)
            print(f"  [{label}] attempt {attempt + 1}/{retries} failed: {exc}. Retrying in {wait}s...")
            time.sleep(wait)


# ---------------------------------------------------------------------------
# Snowflake helpers
# ---------------------------------------------------------------------------

def ensure_schema(sf, database: str, schema: str) -> None:
    """Create the target database and schema if they do not exist."""
    cur = sf.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS {database}")
    cur.execute(f"CREATE SCHEMA IF NOT EXISTS {database}.{schema}")
    cur.close()


def sf_table_exists(sf, schema: str, table: str) -> bool:
    """Return True if table exists in the current connection's database."""
    cur = sf.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = %s AND table_name = %s",
        (schema.upper(), table.upper()),
    )
    n = cur.fetchone()[0]
    cur.close()
    return n > 0


def get_watermark(sf, database: str, schema: str, table: str):
    """Return MAX(loaded_at) from the destination table, or None if it doesn't exist yet."""
    if not sf_table_exists(sf, schema, table):
        return None
    cur = sf.cursor()
    cur.execute(f"SELECT MAX(loaded_at) FROM {database}.{schema}.{table.upper()}")
    wm = cur.fetchone()[0]
    cur.close()
    return wm


# ---------------------------------------------------------------------------
# Extract from Postgres
# ---------------------------------------------------------------------------

def extract(pg, table: str, watermark, full: bool) -> pd.DataFrame:
    """Pull rows from Postgres: all rows on full load, else only those >= watermark.

    >= (not >) because many rows share the same loaded_at at the boundary; > would
    silently skip them. The resulting overlap is removed by the PK MERGE in load().
    """
    if full or watermark is None:
        sql, params = f"SELECT * FROM raw.{table}", None
    else:
        sql, params = f"SELECT * FROM raw.{table} WHERE loaded_at >= %s", (watermark,)
    with pg.cursor() as cur:
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        data = cur.fetchall()
    return pd.DataFrame(data, columns=cols)


# ---------------------------------------------------------------------------
# Load into Snowflake (idempotent via PK MERGE)
# ---------------------------------------------------------------------------

def load(
    sf,
    df: pd.DataFrame,
    table: str,
    pk: str,
    database: str,
    schema: str,
    full: bool,
) -> int:
    """Write df to Snowflake, merging on pk to keep re-runs idempotent.

    On a full load (or first run) the table is created/replaced directly.
    On an incremental load the delta lands in a staging table first, then a
    MERGE deduplicates boundary rows re-pulled by the >= watermark.

    Returns the number of rows pulled from Postgres.
    """
    if df.empty:
        return 0

    df = df.copy()
    df.columns = [c.upper() for c in df.columns]
    pk_u   = pk.upper()
    target = table.upper()
    cur    = sf.cursor()

    if full or not sf_table_exists(sf, schema, table):
        write_pandas(
            sf, df, target,
            database=database, schema=schema,
            auto_create_table=True, overwrite=full, quote_identifiers=False,
            use_logical_type=True,
        )
        cur.close()
        return len(df)

    # Incremental: land the delta in a temp staging table, then MERGE on PK
    # so re-pulled boundary rows upsert instead of duplicating.
    stage_tbl = f"{target}_STAGE"
    write_pandas(
        sf, df, stage_tbl,
        database=database, schema=schema,
        auto_create_table=True, overwrite=True, quote_identifiers=False,
        use_logical_type=True,
    )

    cols        = list(df.columns)
    set_clause  = ", ".join(f't."{c}" = s."{c}"' for c in cols if c != pk_u)
    insert_cols = ", ".join(f'"{c}"' for c in cols)
    insert_vals = ", ".join(f's."{c}"' for c in cols)

    cur.execute(f"""
        MERGE INTO {database}.{schema}.{target} t
        USING (
            SELECT * FROM (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY "{pk_u}" ORDER BY "LOADED_AT" DESC
                ) rn
                FROM {database}.{schema}.{stage_tbl}
            ) WHERE rn = 1
        ) s
        ON t."{pk_u}" = s."{pk_u}"
        WHEN MATCHED     THEN UPDATE SET {set_clause}
        WHEN NOT MATCHED THEN INSERT ({insert_cols}) VALUES ({insert_vals})
    """)
    cur.execute(f"DROP TABLE IF EXISTS {database}.{schema}.{stage_tbl}")
    cur.close()
    return len(df)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    load_dotenv()  # no-op if .env absent; real env vars take precedence
    ap = argparse.ArgumentParser(description="Incremental EL from Postgres to Snowflake.")
    ap.add_argument("--full", action="store_true",
                    help="ignore watermark and reload every table from scratch")
    ap.add_argument("--tables", nargs="*", default=LOAD_ORDER,
                    help="subset of tables to sync (default: all, in FK-safe order)")
    args = ap.parse_args()

    sf_params = sf_settings()
    database  = sf_params["database"]
    schema    = sf_params["schema"]

    pg = connect_postgres()
    sf = snowflake.connector.connect(**sf_params)
    try:
        ensure_schema(sf, database, schema)

        for table in args.tables:
            if table not in TABLES:
                print(f"  skip unknown table: {table}")
                continue
            pk = TABLES[table]
            wm = None if args.full else get_watermark(sf, database, schema, table)
            df = extract(pg, table, wm, args.full)
            pulled = _retry(
                lambda t=table, d=df, p=pk: load(sf, d, t, p, database, schema, args.full),
                label=table,
            )
            mode = "FULL" if (args.full or wm is None) else f">= {wm}"
            print(f"  {table:<20} {mode:<32} pulled={pulled}")
    finally:
        pg.close()
        sf.close()
    print("sync complete.")


if __name__ == "__main__":
    main()
