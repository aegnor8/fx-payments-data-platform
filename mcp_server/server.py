"""
FX Payments Analytics — MCP Server

A deliberately small Model Context Protocol (MCP) server. It exposes three
curated, read-only tools over the dbt mart tables in Snowflake so an AI agent
can answer the questions that matter most about the payments business.

The MCP pattern in one screen:
  * Each @mcp.tool() function IS a tool the model can call.
  * The function's docstring is the description the model reads to decide when
    to use it; the type-hinted parameters become the tool's input schema.
  * The return value is serialised to JSON and handed back to the model.
  * Every tool runs one parameterised SQL query — no raw SQL from the model.

Run:
  python -m mcp_server.server        # stdio transport (used by the agents)
  mcp dev mcp_server/server.py       # browser inspector — call tools by hand

Env vars (auto-loaded from .env): SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER,
SNOWFLAKE_PASSWORD, SNOWFLAKE_WAREHOUSE, and optional SNOWFLAKE_DATABASE
(default FX_PAYMENTS) and SNOWFLAKE_SCHEMA (default DEV_MARTS).
"""

import logging
import os
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import snowflake.connector
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

load_dotenv()

logging.basicConfig(level=logging.WARNING)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Snowflake — one shared connection per server process
# ---------------------------------------------------------------------------

_conn: snowflake.connector.SnowflakeConnection | None = None


def _get_connection() -> snowflake.connector.SnowflakeConnection:
    """Open the shared Snowflake connection on first use, then reuse it."""
    global _conn
    if _conn is None:
        _conn = snowflake.connector.connect(
            account=os.environ["SNOWFLAKE_ACCOUNT"],
            user=os.environ["SNOWFLAKE_USER"],
            password=os.environ["SNOWFLAKE_PASSWORD"],
            warehouse=os.environ["SNOWFLAKE_WAREHOUSE"],
            database=os.getenv("SNOWFLAKE_DATABASE", "FX_PAYMENTS"),
            schema=os.getenv("SNOWFLAKE_SCHEMA", "DEV_MARTS"),
        )
    return _conn


def _normalise(row: dict) -> dict[str, Any]:
    """Make a row JSON-friendly: Decimal -> float, date/datetime -> ISO string."""
    out: dict[str, Any] = {}
    for k, v in row.items():
        if isinstance(v, Decimal):
            v = float(v)
        elif isinstance(v, (date, datetime)):
            v = v.isoformat()
        out[k.lower()] = v
    return out


def _query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    """Run a parameterised SELECT and return rows as JSON-friendly dicts.

    Reconnects once if the shared connection has dropped.
    """
    global _conn
    for attempt in range(2):
        try:
            with _get_connection().cursor(snowflake.connector.DictCursor) as cur:
                cur.execute(sql, params)
                return [_normalise(r) for r in cur.fetchall()]
        except snowflake.connector.errors.DatabaseError:
            if attempt == 0:
                _conn = None  # force a reconnect on the retry
            else:
                raise


# ---------------------------------------------------------------------------
# MCP server + tools
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "fx-payments-analytics",
    instructions="""
You are a financial analyst with read-only access to the FX Payments warehouse
(Snowflake, schema DEV_MARTS). Three tools cover the business:

  get_transaction_metrics(start_date, end_date)  — headline KPIs for a period.
  get_transactions_by(group_by, start_date, end_date) — the same KPIs broken
        down by 'payment_method', 'currency_code', 'direction' or 'status', to
        see what is driving a number.
  get_partner_billing(month) — monthly fees and commission per partner.

Dates are 'YYYY-MM-DD'; month is 'YYYY-MM'. Leave them empty for all-time.
Compare two periods to find change, then explain what it means.
""",
)


@mcp.tool()
def get_transaction_metrics(start_date: str = "", end_date: str = "") -> dict[str, Any]:
    """
    Headline payment KPIs for a date range (inclusive). The single most useful
    snapshot of the business: volume, fees, and how payments are settling.

    Args:
        start_date: 'YYYY-MM-DD' lower bound on created_at. Empty = no lower bound.
        end_date:   'YYYY-MM-DD' upper bound on created_at. Empty = no upper bound.

    Returns total_transactions, total_volume_usd, total_fees_usd, settled, failed,
    pending, settled_rate, failed_rate. Call it for two periods to measure change.
    """
    where, params = _date_filter(start_date, end_date)
    rows = _query(
        f"""
        SELECT
            COUNT(*)                                                              AS total_transactions,
            COALESCE(SUM(amount_usd), 0)                                          AS total_volume_usd,
            COALESCE(SUM(fee_usd), 0)                                             AS total_fees_usd,
            SUM(IFF(current_status = 'settled', 1, 0))                            AS settled,
            SUM(IFF(current_status = 'failed', 1, 0))                             AS failed,
            SUM(IFF(current_status IN ('created', 'in_transit'), 1, 0))           AS pending,
            ROUND(SUM(IFF(current_status = 'settled', 1, 0)) / NULLIF(COUNT(*), 0), 4) AS settled_rate,
            ROUND(SUM(IFF(current_status = 'failed', 1, 0)) / NULLIF(COUNT(*), 0), 4)  AS failed_rate
        FROM fct_transactions
        {where}
        """,
        params,
    )
    return rows[0] if rows else {}


# Whitelist of columns get_transactions_by may group on. Mapping the public name
# to the real column keeps the model's input safe — no raw column names reach SQL.
_GROUP_COLUMNS = {
    "payment_method": "payment_method",
    "currency_code":  "currency_code",
    "direction":      "direction",
    "status":         "current_status",
}


@mcp.tool()
def get_transactions_by(
    group_by: str,
    start_date: str = "",
    end_date: str = "",
) -> list[dict[str, Any]]:
    """
    The same KPIs as get_transaction_metrics, broken down by one attribute — use
    it to find which segment is driving a change (e.g. a payment method failing).

    Args:
        group_by:   One of 'payment_method', 'currency_code', 'direction', 'status'.
        start_date: 'YYYY-MM-DD' lower bound on created_at. Empty = no lower bound.
        end_date:   'YYYY-MM-DD' upper bound on created_at. Empty = no upper bound.

    Returns one row per group (sorted by volume) with group_value,
    total_transactions, total_volume_usd, total_fees_usd, failed_rate.
    """
    column = _GROUP_COLUMNS.get(group_by)
    if column is None:
        raise ValueError(f"group_by must be one of {sorted(_GROUP_COLUMNS)}, got {group_by!r}")

    where, params = _date_filter(start_date, end_date)
    return _query(
        f"""
        SELECT
            {column}                                                             AS group_value,
            COUNT(*)                                                             AS total_transactions,
            COALESCE(SUM(amount_usd), 0)                                         AS total_volume_usd,
            COALESCE(SUM(fee_usd), 0)                                            AS total_fees_usd,
            ROUND(SUM(IFF(current_status = 'failed', 1, 0)) / NULLIF(COUNT(*), 0), 4) AS failed_rate
        FROM fct_transactions
        {where}
        GROUP BY {column}
        ORDER BY total_volume_usd DESC
        """,
        params,
    )


@mcp.tool()
def get_partner_billing(month: str = "") -> list[dict[str, Any]]:
    """
    Monthly billing per partner: the fees their referred businesses generated and
    the commission owed. Joins the billing fact to the partner's name.

    Args:
        month: 'YYYY-MM' to filter one month. Empty = every month, newest first.

    Returns partner_name, tier, month, total_transactions, total_fees_usd,
    commission_earned_usd, settled_rate (sorted by month then commission).
    """
    where, params = "", ()
    if month:
        where = "WHERE b.month = %s"
        params = (f"{month}-01",)

    return _query(
        f"""
        SELECT
            p.name                  AS partner_name,
            p.tier,
            b.month,
            b.total_transactions,
            b.total_fees_usd,
            b.commission_earned_usd,
            b.settled_rate
        FROM fct_partner_billing_monthly b
        JOIN dim_partners p ON b.partner_id = p.partner_id
        {where}
        ORDER BY b.month DESC, b.commission_earned_usd DESC
        """,
        params,
    )


def _date_filter(start_date: str, end_date: str) -> tuple[str, tuple]:
    """Build a WHERE clause on created_at from optional 'YYYY-MM-DD' bounds."""
    conditions, params = [], []
    if start_date:
        conditions.append("CAST(created_at AS DATE) >= %s")
        params.append(start_date)
    if end_date:
        conditions.append("CAST(created_at AS DATE) <= %s")
        params.append(end_date)
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    return where, tuple(params)


if __name__ == "__main__":
    mcp.run()
