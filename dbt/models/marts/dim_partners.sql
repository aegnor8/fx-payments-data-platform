-- Partner dimension, one row per partner (profile attributes only).
-- commission_rate is a fraction (0.2 = 20%); billing metrics live in
-- fct_partner_billing_monthly.

{{ config(materialized='table') }}

WITH partners AS (

    SELECT * FROM {{ ref('stg_partners') }}

),

final AS (

    SELECT
        partner_id,
        name,
        tier,
        commission_rate,
        country_code,
        created_at AS partner_created_at,
        loaded_at

    FROM partners

)

SELECT * FROM final
