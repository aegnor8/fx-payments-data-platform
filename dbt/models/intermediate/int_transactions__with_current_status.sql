-- Transactions joined to their latest lifecycle event to expose current_status.
-- Shared by fct_transactions and fct_partner_billing_monthly so the window logic
-- lives once. Materialized as a view (no storage).

{{ config(materialized='view') }}

WITH events AS (

    SELECT * FROM {{ ref('stg_transaction_events') }}

),

latest_event_per_transaction AS (

    SELECT
        transaction_id,
        status,
        seq,
        event_at,
        loaded_at   AS event_loaded_at

    FROM events
    QUALIFY ROW_NUMBER() OVER (PARTITION BY transaction_id ORDER BY seq DESC) = 1

),

transactions AS (

    SELECT * FROM {{ ref('stg_transactions') }}

),

final AS (

    SELECT
        t.transaction_id,
        t.business_id,
        t.counterparty_id,
        t.direction,
        t.payment_method,
        t.amount,
        t.currency_code,
        t.amount_usd,
        t.fee_usd,
        t.created_at,
        t.loaded_at,
        l.status        AS current_status,
        l.seq           AS current_seq,
        l.event_at      AS last_event_at,
        l.event_loaded_at

    FROM transactions AS t
    INNER JOIN latest_event_per_transaction AS l
        ON t.transaction_id = l.transaction_id

)

SELECT * FROM final
