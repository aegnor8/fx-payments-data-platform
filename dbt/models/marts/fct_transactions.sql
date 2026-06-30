-- Transaction-grain fact: one row per transaction with its current_status.
-- Reads the intermediate model; incremental delete+insert keyed on transaction_id
-- so a transaction's row is replaced as its status evolves.

{{ config(
    materialized='incremental',
    unique_key='transaction_id',
    incremental_strategy='delete+insert'
) }}

WITH transactions_with_status AS (

    SELECT * FROM {{ ref('int_transactions__with_current_status') }}

    {% if is_incremental() %}
    WHERE event_loaded_at > (SELECT MAX(event_loaded_at) FROM {{ this }})
    {% endif %}

),

final AS (

    SELECT * FROM transactions_with_status

)

SELECT * FROM final
