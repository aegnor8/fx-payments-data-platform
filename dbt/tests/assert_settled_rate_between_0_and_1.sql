-- Singular test: settled_rate must be within [0, 1], or NULL.
-- NULL (months with zero transactions, via NULLIF) is excluded by the WHERE.
-- Returns the violating rows; the test fails if any exist.

SELECT
    partner_id,
    month,
    settled_transactions,
    total_transactions,
    settled_rate

FROM {{ ref('fct_partner_billing_monthly') }}

WHERE settled_rate < 0
   OR settled_rate > 1
