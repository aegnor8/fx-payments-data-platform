-- Reference currencies, one row per ISO 4217 code. Casts usd_per_unit to a fixed scale.

WITH source AS (

    SELECT * FROM {{ source('oltp', 'currencies') }}

),

renamed AS (

    SELECT
        currency_code,
        currency_name,
        decimals,
        CAST(usd_per_unit AS NUMERIC(20, 8))  AS usd_per_unit,
        loaded_at

    FROM source

)

SELECT * FROM renamed
