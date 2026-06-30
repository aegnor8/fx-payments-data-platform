-- Conformed currency dimension, one row per ISO 4217 code (static attributes only).

{{ config(materialized='table') }}

WITH currencies AS (

    SELECT * FROM {{ ref('stg_currencies') }}

),

final AS (

    SELECT
        currency_code,
        currency_name,
        decimals,
        usd_per_unit,
        loaded_at

    FROM currencies

)

SELECT * FROM final
