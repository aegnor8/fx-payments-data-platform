-- Transactions, one row each. Casts monetary columns to fixed scale. batch_id is
-- NULL for standalone (non-batched) transactions.

WITH source AS (

    SELECT * FROM {{ source('oltp', 'transactions') }}

),

renamed AS (

    SELECT
        transaction_id,
        business_id,
        counterparty_id,
        direction,
        payment_method,
        CAST(amount AS NUMERIC(20, 4))      AS amount,
        currency_code,
        CAST(amount_usd AS NUMERIC(20, 2))  AS amount_usd,
        CAST(fee_usd AS NUMERIC(20, 2))     AS fee_usd,
        batch_id,
        created_at,
        loaded_at

    FROM source

)

SELECT * FROM renamed
