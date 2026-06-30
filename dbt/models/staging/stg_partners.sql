-- Referral partners, one row each. commission_rate is a fraction (0.2000 = 20%).

WITH source AS (

    SELECT * FROM {{ source('oltp', 'partners') }}

),

renamed AS (

    SELECT
        partner_id,
        name,
        tier,
        CAST(commission_rate AS NUMERIC(5, 4)) AS commission_rate,
        country_code,
        created_at,
        loaded_at

    FROM source

)

SELECT * FROM renamed
