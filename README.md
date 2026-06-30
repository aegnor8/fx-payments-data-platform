# Cross-Border B2B Payments Analytics Platform

An end-to-end analytics stack for a fictional cross-border B2B payments company. It
covers the whole path from an operational database to an AI agent that answers
business questions in plain English.

Businesses on the platform send international payments to their counterparties, and
referral partners earn monthly commissions on the fees. The project simulates this
world in Postgres, replicates it to Snowflake, models it with dbt, and serves the
result to a DeepSeek agent through an MCP server.

## Architecture

```mermaid
flowchart TD
    A[Postgres OLTP<br/>source of record] -->|sync_to_snowflake.py<br/>loaded_at watermark + PK MERGE| B[Snowflake RAW]
    B -->|dbt: staging to intermediate to marts| C[Snowflake DEV_MARTS<br/>star schema: 5 dims + 2 facts]
    C -->|MCP server: 3 read-only tools| D[DeepSeek agents]
    D --> E[chatbot, interactive Q&A]
    D --> F[daily_report, autonomous]
```

Postgres is the source of record and nothing is fabricated in the warehouse.
`load.py` writes only to Postgres, `sync_to_snowflake.py` only replicates, and the two
agents are registered as dbt exposures so `dbt docs` shows the full lineage from raw
data to the AI layer.

## The three stages

**1. OLTP and replication (`oltp/`).** A Python generator fills a Postgres database
with partners, businesses, counterparties, payment batches, transactions, and an
append-only event log. A second script replicates new rows into Snowflake using a
`loaded_at` watermark.

**2. Transformations (`dbt/`).** dbt turns the raw Snowflake tables into a tested star
schema (staging, intermediate, marts) of 5 dimensions and 2 fact tables.

**3. AI access (`mcp_server/`).** An MCP server exposes the marts as three read-only
tools. Two DeepSeek agents use them: an interactive chatbot and an autonomous daily
report.

## Stack

| Layer | Technology | Role |
|---|---|---|
| OLTP | Postgres, Python | Event-sourced payments ledger (source of record) |
| Replication | Python, snowflake-connector | Incremental load (CDC watermark, PK MERGE) |
| Warehouse | Snowflake | Raw landing zone, then analytics marts |
| Transforms | dbt | staging, intermediate, marts (incremental) |
| AI | MCP server, DeepSeek | Natural-language questions over the marts |

## Repository layout

```
fx-payments-platform/
├── oltp/                     data generator + replication to Snowflake
│   ├── load.py               backfill + simulate-day CLI (Postgres only)
│   ├── sync_to_snowflake.py  incremental replication
│   └── postgres/schema.sql   7 raw tables, all with loaded_at
├── dbt/                      staging, intermediate, marts (star schema)
│   └── models/
│       ├── staging/          6 views (stg_*), one per source table
│       ├── intermediate/     int_transactions__with_current_status
│       └── marts/            5 dim_* + 2 fct_*
├── mcp_server/               MCP server (3 tools) + DeepSeek agents
│   └── agents/               chatbot.py, daily_report.py
└── tests/                    pytest for the data-generation logic
```

`daily_report.py` writes its Markdown reports to `reports/`, created on first run.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d                 # Postgres 16 on port 5433
cp .env.example .env                 # fill in SNOWFLAKE_* and DEEPSEEK_API_KEY
set -a; source .env; set +a          # load env vars (dbt does not read .env)
```

## First build

Run once, in order:

```bash
python -m oltp.load backfill              # generate history in Postgres
python -m oltp.sync_to_snowflake --full   # full load into Snowflake RAW
cd dbt && dbt build && cd ..              # build + test all 14 models
```

`dbt build` creates the 6 staging views, 1 intermediate view, and 7 marts (5
dimensions, 2 facts), then runs the data tests.

## Daily update

```bash
python -m oltp.load simulate-day      # append one business day to Postgres
python -m oltp.sync_to_snowflake      # incremental sync (new rows only)
cd dbt && dbt run && cd ..            # refresh the marts
```

`simulate-day` advances one day past the latest event already in Postgres, not the
real calendar date. After changing a model's SQL, rebuild it with
`dbt run --full-refresh`.

## Querying the data with AI

Set `DEEPSEEK_API_KEY` and `MODEL` (for example `deepseek-v4-pro`) in `.env`, then:

```bash
python -m mcp_server.agents.chatbot        # interactive Q&A
python -m mcp_server.agents.daily_report   # autonomous report to reports/YYYY-MM-DD.md
```

Example chatbot questions:

1. What was our total payment volume and fees last month?
2. Which payment method has the highest failure rate?
3. Which currencies do we process the most volume in?

See [`mcp_server/README.md`](mcp_server/README.md) for the full list.

## Tests

```bash
pytest tests/ -v   # 22 tests for the data-generation logic in oltp/domain.py
```

## Production notes

This is a portfolio project. A production version would add orchestration
(Airflow, Dagster, or Prefect) for the daily cycle, alerting on failed `dbt test`
runs, scheduled `dbt source freshness`, secrets in a vault, and HTTP transport with
connection pooling for the MCP server.

## Component docs

| Component | README |
|---|---|
| OLTP and replication | [`oltp/README.md`](oltp/README.md) |
| dbt analytics layer | [`dbt/README.md`](dbt/README.md) |
| MCP server and agents | [`mcp_server/README.md`](mcp_server/README.md) |
