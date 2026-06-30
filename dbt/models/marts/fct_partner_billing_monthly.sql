-- Monthly partner billing fact, one row per (partner, month).
-- commission_earned_usd = total_fees_usd × commission_rate.
-- Incremental delete+insert on (partner_id, month): each run finds the months with
-- new events via the event_loaded_at watermark, then recomputes those months in full
-- from all their transactions (so a replaced month is never left partial).

{{ config(
    materialized='incremental',
    unique_key=['partner_id', 'month'],
    incremental_strategy='delete+insert'
) }}

WITH source AS (

    SELECT * FROM {{ ref('int_transactions__with_current_status') }}

),

{% if is_incremental() %}

-- Step 1: which (partner_id, month) pairs have new or changed events since last run?
-- event_loaded_at is persisted on this table (see monthly_summary below) so the
-- watermark column actually exists in {{ this }} on incremental runs.
affected AS (

    SELECT DISTINCT
        b.partner_id,
        DATE_TRUNC('month', s.created_at) AS month

    FROM source AS s
    INNER JOIN {{ ref('stg_businesses') }} AS b
        ON s.business_id = b.business_id
    WHERE b.partner_id IS NOT NULL
      AND s.event_loaded_at > (SELECT MAX(event_loaded_at) FROM {{ this }})

),

-- Step 2: recompute using ALL transactions in the affected (partner, month) pairs.
transactions AS (

    SELECT s.*
    FROM source AS s
    INNER JOIN {{ ref('stg_businesses') }} AS b
        ON s.business_id = b.business_id
    INNER JOIN affected AS a
        ON  b.partner_id                        = a.partner_id
        AND DATE_TRUNC('month', s.created_at)   = a.month

),

{% else %}

transactions AS (SELECT * FROM source),

{% endif %}

-- Join transactions to their business's partner.
-- Businesses without a partner are excluded (WHERE partner_id IS NOT NULL).
partner_transactions AS (

    SELECT
        b.partner_id,
        p.commission_rate,
        t.created_at,
        t.amount_usd,
        t.fee_usd,
        t.current_status,
        t.event_loaded_at

    FROM transactions AS t
    INNER JOIN {{ ref('stg_businesses') }} AS b
        ON t.business_id = b.business_id
    INNER JOIN {{ ref('stg_partners') }} AS p
        ON b.partner_id = p.partner_id
    WHERE b.partner_id IS NOT NULL

),

monthly_summary AS (

    SELECT
        partner_id,
        DATE_TRUNC('month', created_at)                                     AS month,
        COUNT(*)                                                             AS total_transactions,
        SUM(amount_usd)                                                      AS total_volume_usd,
        SUM(fee_usd)                                                         AS total_fees_usd,
        SUM(CASE WHEN current_status = 'settled'                  THEN 1 ELSE 0 END) AS settled_transactions,
        SUM(CASE WHEN current_status = 'failed'                   THEN 1 ELSE 0 END) AS failed_transactions,
        SUM(CASE WHEN current_status IN ('created', 'in_transit') THEN 1 ELSE 0 END) AS pending_transactions,
        -- All rows for a given partner share the same commission_rate;
        -- MAX() is just an aggregate-safe way to carry it through the GROUP BY.
        MAX(commission_rate)                                                 AS commission_rate,
        -- Persist the high-water mark so the next incremental run can reference it
        -- via (SELECT MAX(event_loaded_at) FROM {{ this }}).
        MAX(event_loaded_at)                                                 AS event_loaded_at

    FROM partner_transactions
    GROUP BY partner_id, DATE_TRUNC('month', created_at)

),

final AS (

    SELECT
        partner_id,
        month,
        total_transactions,
        total_volume_usd,
        total_fees_usd,
        settled_transactions,
        failed_transactions,
        pending_transactions,
        commission_rate,
        ROUND(total_fees_usd * commission_rate, 2)                        AS commission_earned_usd,
        ROUND(settled_transactions / NULLIF(total_transactions, 0), 4)    AS settled_rate,
        event_loaded_at

    FROM monthly_summary

)

SELECT * FROM final
