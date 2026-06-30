-- Businesses, one row each. partner_id is NULL when there is no referral partner.

WITH source AS (

    SELECT * FROM {{ source('oltp', 'businesses') }}

),

renamed AS (

    SELECT
        business_id,
        legal_name,
        industry,
        country_code,
        home_currency,
        plan_tier,
        partner_id,
        created_at,
        loaded_at

    FROM source

)

SELECT * FROM renamed
