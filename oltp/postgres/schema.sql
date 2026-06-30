-- OLTP schema for a cross-border B2B payments platform.
--
-- Event-sourced transaction lifecycle:
--   transactions       — immutable money facts; written once, never updated.
--   transaction_events — append-only status log; one row per status change.
--
-- Current transaction status is derived from the latest event, not stored
-- on the transaction itself. This allows two dbt incremental strategies:
--   APPEND  on transaction_events (new rows only, existing rows never change)
--   MERGE   on a derived current-status model (keyed on transaction_id)
--
-- Partner billing extension:
--   partners       — reseller/referral partners that onboard businesses.
--   payment_batches — groups of transactions submitted as a single operation.

CREATE SCHEMA IF NOT EXISTS raw;
SET search_path TO raw;

-- ---------------------------------------------------------------------------
-- Partners (must precede businesses — businesses FK to partners)
-- ---------------------------------------------------------------------------

-- A partner is a reseller or referral agent that onboards businesses onto
-- the platform and earns a monthly commission on their transaction fees.
-- Not all businesses have a partner (partner_id is nullable on businesses).

CREATE TABLE IF NOT EXISTS partners (
    partner_id      UUID         PRIMARY KEY,
    name            TEXT         NOT NULL,
    tier            TEXT         NOT NULL CHECK (tier IN ('silver', 'gold', 'platinum')),
    commission_rate NUMERIC(5,4) NOT NULL,   -- fraction of fees earned, e.g. 0.2000 = 20 %
    country_code    CHAR(2),
    created_at      TIMESTAMP    NOT NULL,
    loaded_at       TIMESTAMP    NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Reference data
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS currencies (
    currency_code  CHAR(3)        PRIMARY KEY,
    currency_name  TEXT           NOT NULL,
    decimals       SMALLINT       NOT NULL,
    usd_per_unit   NUMERIC(20,8)  NOT NULL,  -- static mid-rate
    loaded_at      TIMESTAMP      NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Core entities
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS businesses (
    business_id    UUID    PRIMARY KEY,
    legal_name     TEXT    NOT NULL,
    industry       TEXT,
    country_code   CHAR(2),
    home_currency  CHAR(3) REFERENCES currencies(currency_code),
    plan_tier      TEXT,                              -- free | standard | premium
    partner_id     UUID    REFERENCES partners(partner_id),  -- NULL = no referral partner
    created_at     TIMESTAMP NOT NULL,
    loaded_at      TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS counterparties (
    counterparty_id  UUID    PRIMARY KEY,
    business_id      UUID    REFERENCES businesses(business_id),
    name             TEXT    NOT NULL,
    country_code     CHAR(2),
    currency_code    CHAR(3) REFERENCES currencies(currency_code),
    relationship     TEXT,   -- supplier | client | contractor
    created_at       TIMESTAMP NOT NULL,
    loaded_at        TIMESTAMP NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Payment batches (must precede transactions — transactions FK to batches)
-- ---------------------------------------------------------------------------

-- A batch groups multiple transactions submitted as one operation.
-- Examples: paying 5 suppliers at once, scheduling next month's payroll.
-- Not every transaction belongs to a batch (batch_id is nullable on transactions).

CREATE TABLE IF NOT EXISTS payment_batches (
    batch_id      UUID      PRIMARY KEY,
    business_id   UUID      NOT NULL REFERENCES businesses(business_id),
    batch_type    TEXT      NOT NULL CHECK (batch_type IN ('immediate', 'scheduled', 'recurring')),
    status        TEXT      NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'failed', 'cancelled')),
    scheduled_at  TIMESTAMP,          -- when the batch was submitted / scheduled to run
    executed_at   TIMESTAMP,          -- when it actually ran (NULL if still pending)
    created_at    TIMESTAMP NOT NULL,
    loaded_at     TIMESTAMP NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Transactions (immutable — no status column)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id   UUID          PRIMARY KEY,
    business_id      UUID          REFERENCES businesses(business_id),
    counterparty_id  UUID          REFERENCES counterparties(counterparty_id),
    batch_id         UUID          REFERENCES payment_batches(batch_id),  -- NULL = standalone
    direction        TEXT,         -- inbound | outbound
    payment_method   TEXT,         -- ach | wire | swift | local_rail
    amount           NUMERIC(20,4),
    currency_code    CHAR(3)       REFERENCES currencies(currency_code),
    amount_usd       NUMERIC(20,2),
    fee_usd          NUMERIC(20,2),
    created_at       TIMESTAMP     NOT NULL,
    loaded_at        TIMESTAMP     NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_transactions_created_at ON transactions (created_at);
CREATE INDEX IF NOT EXISTS ix_transactions_loaded_at  ON transactions (loaded_at);
CREATE INDEX IF NOT EXISTS ix_transactions_batch_id   ON transactions (batch_id);

-- ---------------------------------------------------------------------------
-- Transaction events (append-only status log)
-- ---------------------------------------------------------------------------

-- One row per status transition: created -> in_transit -> settled | failed.
-- seq      : position of this event within its transaction (0-based)
-- event_at : when the status change occurred (business time)
-- loaded_at: when the row was written; used as the CDC watermark

CREATE TABLE IF NOT EXISTS transaction_events (
    event_id        UUID      PRIMARY KEY,
    transaction_id  UUID      REFERENCES transactions(transaction_id),
    status          TEXT      NOT NULL,  -- created | in_transit | settled | failed
    seq             INT       NOT NULL,
    event_at        TIMESTAMP NOT NULL,
    loaded_at       TIMESTAMP NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_transaction_events_loaded_at      ON transaction_events (loaded_at);
CREATE INDEX IF NOT EXISTS ix_transaction_events_transaction_id ON transaction_events (transaction_id);

-- ---------------------------------------------------------------------------
-- Watermark indexes on remaining tables
-- Speeds up incremental sync: WHERE loaded_at >= <watermark>
-- ---------------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS ix_partners_loaded_at       ON partners        (loaded_at);
CREATE INDEX IF NOT EXISTS ix_currencies_loaded_at     ON currencies      (loaded_at);
CREATE INDEX IF NOT EXISTS ix_businesses_loaded_at     ON businesses      (loaded_at);
CREATE INDEX IF NOT EXISTS ix_counterparties_loaded_at ON counterparties  (loaded_at);
CREATE INDEX IF NOT EXISTS ix_payment_batches_loaded_at ON payment_batches (loaded_at);
