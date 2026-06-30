# FX Payments MCP Server

A small [MCP (Model Context Protocol)](https://modelcontextprotocol.io) server that
exposes the dbt marts in Snowflake as three curated, read-only tools for a DeepSeek
agent. It is intentionally minimal so the MCP mechanics are easy to follow: each tool
is one Python function running one parameterised SQL query.

```mermaid
flowchart TD
    A[chatbot.py, interactive] --> S[server.py]
    B[daily_report.py, autonomous] --> S
    S -->|snowflake-connector-python| M[Snowflake DEV_MARTS]
```

## The MCP pattern

Everything lives in `server.py`:

* Each `@mcp.tool()` function is a tool the model can call.
* The function's docstring is the description the model reads to decide when to use it.
* The type-hinted parameters become the tool's input schema.
* The return value is serialised to JSON and handed back to the model.

The model never writes SQL. It only picks a tool and its arguments.

## Tools

| Tool | What it returns |
|---|---|
| `get_transaction_metrics(start_date, end_date)` | Headline KPIs for a date range: volume, fees, settled/failed/pending counts, settled and failed rates. |
| `get_transactions_by(group_by, start_date, end_date)` | The same KPIs split by `payment_method`, `currency_code`, `direction`, or `status`. |
| `get_partner_billing(month)` | Monthly fees and commission per partner, with the partner name. |

Dates are `'YYYY-MM-DD'` and `month` is `'YYYY-MM'`. Leaving them empty means all-time.
Comparing two periods, such as last month against the month before, is how the agents
find change.

## The two agents

Both agents connect to this server and run the same tool-calling loop in
`agents/_runtime.py`. They differ only in who drives the conversation.

| Agent | Mode | Output |
|---|---|---|
| `chatbot.py` | Interactive, a human asks questions | Answers in a REPL |
| `daily_report.py` | Autonomous, no human prompt | Three daily insights for a manager, saved to `reports/YYYY-MM-DD.md` |

```bash
python -m mcp_server.agents.chatbot          # interactive Q&A
python -m mcp_server.agents.daily_report     # autonomous report to reports/
python -m mcp_server.agents.daily_report --print
```

Override the model with `--model deepseek-v4-flash` or the `$MODEL` env var. The
default is `deepseek-v4-pro`.

## Example questions for the chatbot

What the tools can answer:

* Payment performance over a period, with `get_transaction_metrics`.
* The same numbers split by payment method, currency, direction, or status, with
  `get_transactions_by`.
* Fees and commission per partner per month, with `get_partner_billing`.

Five simple questions to test it:

1. What was our total payment volume and fees last month?
2. Which payment method has the highest failure rate?
3. Which currencies do we process the most volume in?
4. How much commission do we owe each partner this month?
5. Do we process more inbound or outbound payment volume?

## Running the server on its own

```bash
python -m mcp_server.server      # stdio transport, used by the agents
mcp dev mcp_server/server.py     # browser inspector, call tools without an LLM
```

## Prerequisites

1. Snowflake credentials, the same ones used by `oltp/sync_to_snowflake.py`.
2. dbt has been run at least once, so the marts exist.
3. `DEEPSEEK_API_KEY` set in `.env`.
4. Dependencies installed with `pip install -r requirements.txt`.

Environment keys: `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_PASSWORD`,
`SNOWFLAKE_WAREHOUSE`. Optional: `SNOWFLAKE_DATABASE` (default `FX_PAYMENTS`) and
`SNOWFLAKE_SCHEMA` (default `DEV_MARTS`, use `MARTS` in production).

## Marts the tools read

| Table | Grain | Used for |
|---|---|---|
| `fct_transactions` | one row per transaction | both transaction tools (volume, fees, status) |
| `fct_partner_billing_monthly` | one row per partner and month | partner billing |
| `dim_partners` | one row per partner | the partner name and tier in the billing tool |
