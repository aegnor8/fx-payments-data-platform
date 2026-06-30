-- Transaction lifecycle events, one row each. Append-only: rows are never updated.
-- loaded_at is the watermark the incremental marts use to find new rows.

WITH source AS (

    SELECT * FROM {{ source('oltp', 'transaction_events') }}

),

renamed AS (

    SELECT
        event_id,
        transaction_id,
        status,
        seq,
        event_at,
        loaded_at

    FROM source

)

SELECT * FROM renamed
