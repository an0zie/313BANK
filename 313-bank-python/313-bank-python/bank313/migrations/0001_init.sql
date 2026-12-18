-- 313 BANK: initial schema.
-- The ledger rules are enforced HERE, in the database, not only in the Python code:
--   * ledger entries can never be changed or deleted (append-only)
--   * a ledger transaction can only be posted when its debits equal its credits
--   * posted transactions can never be changed again

CREATE TABLE users (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name               TEXT        NOT NULL,
    email              TEXT        NOT NULL,
    password_hash      TEXT        NOT NULL,
    role               TEXT        NOT NULL DEFAULT 'USER'
                       CHECK (role IN ('USER', 'ADMIN')),
    status             TEXT        NOT NULL DEFAULT 'PENDING_VERIFICATION'
                       CHECK (status IN ('PENDING_VERIFICATION', 'ACTIVE', 'SUSPENDED', 'RESTRICTED')),
    auth_version       INTEGER     NOT NULL DEFAULT 0,
    preferred_currency TEXT        NOT NULL DEFAULT 'EUR',
    email_verified_at  TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX users_email_lower_idx ON users (lower(email));

CREATE TABLE wallets (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id   UUID        NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
    currency   TEXT        NOT NULL
               CHECK (currency IN ('EUR', 'USD', 'GBP', 'NGN', 'CHF', 'CAD', 'HUF')),
    status     TEXT        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'FROZEN', 'CLOSED')),
    is_primary BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (owner_id, currency)
);

CREATE TABLE ledger_transactions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    type            TEXT        NOT NULL CHECK (type IN ('FUNDING', 'TRANSFER', 'FEE', 'REVERSAL')),
    status          TEXT        NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'POSTED', 'FAILED')),
    initiator_id    UUID        NOT NULL REFERENCES users (id),
    idempotency_key TEXT        NOT NULL,
    request_hash    TEXT        NOT NULL,
    reference       TEXT        NOT NULL UNIQUE,
    description     TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    posted_at       TIMESTAMPTZ,
    UNIQUE (initiator_id, idempotency_key)
);

CREATE TABLE ledger_entries (
    id             BIGSERIAL PRIMARY KEY,
    transaction_id UUID   NOT NULL REFERENCES ledger_transactions (id) ON DELETE RESTRICT,
    wallet_id      UUID   NOT NULL REFERENCES wallets (id) ON DELETE RESTRICT,
    direction      TEXT   NOT NULL CHECK (direction IN ('DEBIT', 'CREDIT')),
    amount_minor   BIGINT NOT NULL CHECK (amount_minor > 0),
    currency       TEXT   NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ledger_entries_wallet_idx ON ledger_entries (wallet_id, id);
CREATE INDEX ledger_entries_tx_idx ON ledger_entries (transaction_id);

CREATE TABLE auth_tokens (
    id          BIGSERIAL PRIMARY KEY,
    user_id     UUID        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    purpose     TEXT        NOT NULL CHECK (purpose IN ('VERIFY_EMAIL', 'RESET_PASSWORD')),
    token_hash  TEXT        NOT NULL UNIQUE,
    expires_at  TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE audit_events (
    id          BIGSERIAL PRIMARY KEY,
    actor_id    UUID REFERENCES users (id) ON DELETE SET NULL,
    action      TEXT        NOT NULL,
    entity_type TEXT        NOT NULL,
    entity_id   TEXT,
    ip          TEXT,
    metadata    JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX audit_events_created_idx ON audit_events (created_at DESC);

CREATE TABLE notifications (
    id         BIGSERIAL PRIMARY KEY,
    user_id    UUID        NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    title      TEXT        NOT NULL,
    body       TEXT        NOT NULL,
    read_at    TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX notifications_user_idx ON notifications (user_id, id DESC);

-- ---------------------------------------------------------------- ledger rules

CREATE FUNCTION ledger_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed: the ledger is append-only', TG_OP, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER ledger_entries_append_only
    BEFORE UPDATE OR DELETE ON ledger_entries
    FOR EACH ROW EXECUTE FUNCTION ledger_append_only();

CREATE TRIGGER ledger_transactions_no_delete
    BEFORE DELETE ON ledger_transactions
    FOR EACH ROW EXECUTE FUNCTION ledger_append_only();

-- Entries may only be added while their transaction is still PENDING.
CREATE FUNCTION ledger_entry_requires_pending() RETURNS trigger AS $$
DECLARE parent_status TEXT;
BEGIN
    SELECT status INTO parent_status FROM ledger_transactions WHERE id = NEW.transaction_id;
    IF parent_status IS DISTINCT FROM 'PENDING' THEN
        RAISE EXCEPTION 'entries can only be added to a PENDING ledger transaction';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER ledger_entries_pending_only
    BEFORE INSERT ON ledger_entries
    FOR EACH ROW EXECUTE FUNCTION ledger_entry_requires_pending();

-- A transaction can be posted only if it is balanced; once posted it is frozen.
CREATE FUNCTION ledger_transaction_rules() RETURNS trigger AS $$
DECLARE
    debits BIGINT; credits BIGINT; entry_count INTEGER; currency_count INTEGER;
BEGIN
    IF OLD.status <> 'PENDING' THEN
        RAISE EXCEPTION 'a % ledger transaction can no longer be changed', OLD.status;
    END IF;
    IF NEW.status = 'POSTED' THEN
        SELECT COALESCE(SUM(amount_minor) FILTER (WHERE direction = 'DEBIT'), 0),
               COALESCE(SUM(amount_minor) FILTER (WHERE direction = 'CREDIT'), 0),
               COUNT(*), COUNT(DISTINCT currency)
          INTO debits, credits, entry_count, currency_count
          FROM ledger_entries WHERE transaction_id = NEW.id;
        IF entry_count < 2 OR debits <> credits OR currency_count <> 1 THEN
            RAISE EXCEPTION 'ledger transaction % is not balanced (debits %, credits %)',
                NEW.id, debits, credits;
        END IF;
        NEW.posted_at := now();
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER ledger_transactions_rules
    BEFORE UPDATE ON ledger_transactions
    FOR EACH ROW EXECUTE FUNCTION ledger_transaction_rules();

-- The internal account that "pays" for demo funding. It cannot log in (the
-- password hash is not a valid hash) and its status is RESTRICTED.
INSERT INTO users (id, name, email, password_hash, role, status)
VALUES ('00000000-0000-0000-0000-0000000003a1', '313 Simulation Clearing',
        'simulation-clearing@313.internal', '!', 'ADMIN', 'RESTRICTED');
