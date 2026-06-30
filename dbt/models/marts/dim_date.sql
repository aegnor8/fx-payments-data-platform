-- Calendar date spine, one row per day, spanning the first transaction date through
-- the last event date. Provides conformed year/quarter/month/weekday attributes.

{{ config(materialized='table') }}

WITH bounds AS (

    -- Earliest transaction date through the latest event date.
    SELECT
        DATE_TRUNC('day', MIN(created_at)) AS start_date,
        DATE_TRUNC('day', MAX(event_at))   AS end_date
    FROM (
        SELECT created_at, created_at AS event_at FROM {{ ref('stg_transactions') }}
        UNION ALL
        SELECT event_at  AS created_at, event_at  FROM {{ ref('stg_transaction_events') }}
    )

),

date_spine AS (

    -- Generate an upper bound of days from start_date; trimmed below.
    SELECT
        DATEADD('day', seq4(), (SELECT start_date FROM bounds))::DATE AS date_day
    FROM TABLE(GENERATOR(ROWCOUNT => 36500))

),

bounded AS (

    -- Trim to the real end date.
    SELECT date_day
    FROM date_spine
    WHERE date_day <= (SELECT end_date FROM bounds)

),

final AS (

    SELECT
        TO_NUMBER(TO_CHAR(date_day, 'YYYYMMDD'))    AS date_key,

        date_day,

        YEAR(date_day)                              AS year,
        QUARTER(date_day)                           AS quarter,
        MONTH(date_day)                             AS month,
        MONTHNAME(date_day)                         AS month_name,
        DAY(date_day)                               AS day_of_month,
        DAYOFWEEKISO(date_day)                      AS day_of_week,    -- 1 = Mon, 7 = Sun
        DAYNAME(date_day)                           AS day_name,
        WEEKOFYEAR(date_day)                        AS week_of_year,

        DATE_TRUNC('month',   date_day)             AS first_day_of_month,
        DATE_TRUNC('quarter', date_day)             AS first_day_of_quarter,

        DAYOFWEEKISO(date_day) >= 6                 AS is_weekend

    FROM bounded

)

SELECT * FROM final
