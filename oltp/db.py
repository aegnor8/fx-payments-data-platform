"""
db.py — shared Postgres connection factory.

Both load.py and sync_to_snowflake.py import connect_postgres() from here
so connection logic is defined exactly once.
"""

import psycopg

from oltp.config import pg_settings


def connect_postgres(autocommit: bool = False) -> psycopg.Connection:
    """Open a Postgres connection using DATABASE_URL from the environment."""
    return psycopg.connect(pg_settings()["conninfo"], autocommit=autocommit)
