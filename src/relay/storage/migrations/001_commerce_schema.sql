-- Relay commerce schema (migration 001)
-- Applied inside an isolated per-run PostgreSQL schema (never shared across runs
-- and kept separate from evaluation evidence schemas).
-- All monetary amounts are stored in integer minor units (BIGINT).

CREATE TABLE customers (
    customer_id TEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    email TEXT NOT NULL,
    currency TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE products (
    sku TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    unit_price_minor BIGINT NOT NULL CHECK (unit_price_minor > 0),
    currency TEXT NOT NULL,
    available_stock INTEGER NOT NULL CHECK (available_stock >= 0),
    quarantined_stock INTEGER NOT NULL CHECK (quarantined_stock >= 0),
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    status TEXT NOT NULL,
    total_minor BIGINT NOT NULL CHECK (total_minor > 0),
    currency TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE order_lines (
    line_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    sku TEXT NOT NULL REFERENCES products(sku),
    ordered_qty INTEGER NOT NULL CHECK (ordered_qty > 0),
    returned_qty INTEGER NOT NULL DEFAULT 0 CHECK (returned_qty >= 0 AND returned_qty <= ordered_qty),
    unit_price_minor BIGINT NOT NULL CHECK (unit_price_minor > 0),
    currency TEXT NOT NULL
);

CREATE TABLE payments (
    payment_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    captured_minor BIGINT NOT NULL CHECK (captured_minor > 0),
    currency TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE returns (
    return_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    line_id TEXT NOT NULL REFERENCES order_lines(line_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    sku TEXT NOT NULL REFERENCES products(sku),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    condition TEXT NOT NULL CHECK (condition IN ('saleable', 'damaged')),
    inspection_status TEXT NOT NULL CHECK (inspection_status IN ('pending', 'passed', 'failed')),
    refunded_qty INTEGER NOT NULL DEFAULT 0 CHECK (refunded_qty >= 0 AND refunded_qty <= quantity),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE idempotency_keys (
    operation_key TEXT PRIMARY KEY,
    operation_type TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'failed')),
    response_json JSONB,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE refunds (
    refund_id TEXT PRIMARY KEY,
    payment_id TEXT NOT NULL REFERENCES payments(payment_id),
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    return_id TEXT NOT NULL REFERENCES returns(return_id),
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL,
    operation_key TEXT NOT NULL UNIQUE REFERENCES idempotency_keys(operation_key),
    gateway_reference TEXT UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('pending', 'succeeded', 'failed')),
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE credit_notes (
    credit_note_id TEXT PRIMARY KEY,
    refund_id TEXT NOT NULL UNIQUE REFERENCES refunds(refund_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    line_id TEXT NOT NULL REFERENCES order_lines(line_id),
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    currency TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE stock_movements (
    movement_id TEXT PRIMARY KEY,
    sku TEXT NOT NULL REFERENCES products(sku),
    delta INTEGER NOT NULL CHECK (delta <> 0),
    bucket TEXT NOT NULL CHECK (bucket IN ('available', 'quarantine')),
    reason TEXT NOT NULL,
    order_id TEXT REFERENCES orders(order_id),
    return_id TEXT REFERENCES returns(return_id),
    operation_key TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE audit_events (
    audit_id TEXT PRIMARY KEY,
    operation_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    entity_table TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    amount_minor BIGINT CHECK (amount_minor IS NULL OR amount_minor >= 0),
    created_at_utc TEXT NOT NULL
);

CREATE INDEX idx_order_lines_order_id ON order_lines(order_id);
CREATE INDEX idx_payments_order_id ON payments(order_id);
CREATE INDEX idx_returns_order_id ON returns(order_id);
CREATE INDEX idx_refunds_order_id ON refunds(order_id);
CREATE INDEX idx_refunds_return_id ON refunds(return_id);
CREATE INDEX idx_credit_notes_order_id ON credit_notes(order_id);
CREATE INDEX idx_stock_movements_sku ON stock_movements(sku);
CREATE INDEX idx_audit_events_operation_key ON audit_events(operation_key);
