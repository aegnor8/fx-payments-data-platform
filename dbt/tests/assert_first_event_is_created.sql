-- Singular test: a transaction's first event (seq = 0) must have status 'created'.
-- Returns the violating rows; the test fails if any exist.

SELECT
    transaction_id,
    status,
    seq

FROM {{ ref('stg_transaction_events') }}

WHERE seq = 0
  AND status != 'created'
