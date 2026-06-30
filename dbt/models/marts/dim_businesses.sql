-- Business dimension, one row per business (entity attributes only).

{{ config(materialized='table') }}

WITH businesses AS (

    SELECT * FROM {{ ref('stg_businesses') }}

),

final AS (

    SELECT
        business_id,
        legal_name,
        industry,
        country_code,
        home_currency,
        plan_tier,
        partner_id,
        created_at AS business_created_at,
        loaded_at

    FROM businesses

)

SELECT * FROM final
