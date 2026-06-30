# dbt Analytics Layer

This project reads the raw tables replicated into Snowflake (`FX_PAYMENTS.RAW.*`) and
builds a tested star schema that the MCP server and its agents query.

## Layers

The project has three layers: staging, intermediate, and marts.

| Layer | Models | Materialization | Lands in |
|---|---|---|---|
| staging | 6 views (`stg_*`) | view | `FX_PAYMENTS.DEV_STAGING` |
| intermediate | 1 view (`int_transactions__with_current_status`) | view | `FX_PAYMENTS.DEV_INTERMEDIATE` |
| marts | 7 tables (5 `dim_*`, 2 `fct_*`) | table / incremental | `FX_PAYMENTS.DEV_MARTS` |

**Staging** does one-to-one cleanup and type casting, one model per source table.

**Intermediate** holds the shared logic that collapses the event log into one current
status per transaction.

**Marts** are the star schema:

* Dimensions (`dim_businesses`, `dim_partners`, `dim_counterparties`,
  `dim_currencies`, `dim_date`) hold entity attributes only, with no pre-aggregated
  totals.
* Facts (`fct_transactions`, `fct_partner_billing_monthly`) carry the measures, and
  consumers aggregate from them.

Schema suffixes (`DEV_STAGING`, and so on) are applied by a `generate_schema_name`
macro. A production target uses the unsuffixed `MARTS`.

## dbt features used

**Incremental models.** Both facts are incremental (`delete+insert`), so daily runs
process only changed rows. Rebuild from scratch with `dbt run --full-refresh`.

**Data tests.** Generic tests (`unique`, `not_null`, `accepted_values`,
`relationships`) plus custom singular tests in `tests/`.

**Source freshness.** `sources.yml` declares `loaded_at_field` and freshness
thresholds, so `dbt source freshness` flags a warehouse that has fallen behind the
sync.

**Exposures.** `exposures.yml` registers the AI consumers (the chatbot and the daily
report) as DAG nodes, so `dbt docs` renders the lineage from raw data to the AI layer.

## Running it

```bash
pip install dbt-snowflake
set -a; source ../.env; set +a       # dbt does not read .env automatically
dbt debug                            # verify the connection
dbt build                            # run + test all models
dbt run --full-refresh               # rebuild incremental models from scratch
dbt source freshness                 # check that RAW is fresh
dbt docs generate && dbt docs serve  # explore the DAG, including the AI exposures
```
