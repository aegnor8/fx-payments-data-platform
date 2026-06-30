-- Counterparty dimension, one row per counterparty (entity attributes only).

{{ config(materialized='table') }}

WITH counterparties AS (

    SELECT * FROM {{ ref('stg_counterparties') }}

),

final AS (

    SELECT
        counterparty_id,
        business_id,
        name,
        country_code,
        currency_code,
        relationship,
        created_at AS counterparty_created_at,
        loaded_at

    FROM counterparties

)

SELECT * FROM final
