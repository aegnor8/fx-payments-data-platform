-- Counterparties (suppliers, clients, contractors), one row each.

WITH source AS (

    SELECT * FROM {{ source('oltp', 'counterparties') }}

),

renamed AS (

    SELECT
        counterparty_id,
        business_id,
        name,
        country_code,
        currency_code,
        relationship,
        created_at,
        loaded_at

    FROM source

)

SELECT * FROM renamed
