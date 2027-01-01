-- ============================================================================
--  CafePOS — SQLite schema (schema_version 1)
--
--  Conventions
--    * Money is INTEGER centavos (PHP 1.00 = 100). Negative deltas allowed for
--      modifier price adjustments only.
--    * Timestamps are local wall-clock text 'YYYY-MM-DD HH:MM:SS'.
--    * business_date is 'YYYY-MM-DD' — the day a sale / payment is counted in.
--    * orders.rev is an optimistic-lock version: every change to an order,
--      its items, discount or payments increments it. Clients send the rev
--      they last saw with state-changing actions; a mismatch is a conflict.
-- ============================================================================

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sequences (
    name  TEXT PRIMARY KEY,
    value INTEGER NOT NULL DEFAULT 0
);

-- ---------------------------------------------------------------------------
-- Staff: role based PIN login (Admin, Manager, Cashier, Barista, Server)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS staff (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    role        TEXT NOT NULL CHECK (role IN ('admin','manager','cashier','barista','server')),
    pin_hash    TEXT NOT NULL,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS staff_sessions (
    token         TEXT PRIMARY KEY,
    staff_id      INTEGER NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
    device_id     INTEGER REFERENCES devices(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Devices: main POS (Windows host), paired tablets, kitchen display devices
--   * token        — long-lived device secret issued at pairing
--   * pairing_code — short-lived 6-digit code shown on the main POS
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS devices (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL UNIQUE,
    kind                TEXT NOT NULL DEFAULT 'tablet' CHECK (kind IN ('main_pos','tablet','kds')),
    token               TEXT NOT NULL UNIQUE,
    is_paired           INTEGER NOT NULL DEFAULT 0 CHECK (is_paired IN (0,1)),
    pairing_code        TEXT,
    pairing_expires_at  TEXT,
    revoked             INTEGER NOT NULL DEFAULT 0 CHECK (revoked IN (0,1)),
    model               TEXT NOT NULL DEFAULT '',
    app_version         TEXT NOT NULL DEFAULT '',
    last_ip             TEXT NOT NULL DEFAULT '',
    last_seen_at        TEXT,
    created_at          TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Menu: categories, products, modifier groups / modifiers
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    station     TEXT NOT NULL DEFAULT 'bar' CHECK (station IN ('bar','kitchen','none')),
    sort_order  INTEGER NOT NULL DEFAULT 0,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);

CREATE TABLE IF NOT EXISTS products (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id        INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    name               TEXT NOT NULL,
    description        TEXT NOT NULL DEFAULT '',
    price_centavos     INTEGER NOT NULL DEFAULT 0 CHECK (price_centavos >= 0),
    station            TEXT NOT NULL DEFAULT 'bar' CHECK (station IN ('bar','kitchen','none')),
    color              TEXT NOT NULL DEFAULT '',
    sort_order         INTEGER NOT NULL DEFAULT 0,
    is_active          INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS modifier_groups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    selection_type  TEXT NOT NULL DEFAULT 'single' CHECK (selection_type IN ('single','multi')),
    is_required     INTEGER NOT NULL DEFAULT 0 CHECK (is_required IN (0,1)),
    min_select      INTEGER NOT NULL DEFAULT 0 CHECK (min_select >= 0),
    max_select      INTEGER NOT NULL DEFAULT 1 CHECK (max_select >= 1),
    sort_order      INTEGER NOT NULL DEFAULT 0,
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);

CREATE TABLE IF NOT EXISTS modifiers (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id              INTEGER NOT NULL REFERENCES modifier_groups(id) ON DELETE CASCADE,
    name                  TEXT NOT NULL,
    price_delta_centavos  INTEGER NOT NULL DEFAULT 0,
    sort_order            INTEGER NOT NULL DEFAULT 0,
    is_active             INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);
CREATE INDEX IF NOT EXISTS idx_modifiers_group ON modifiers(group_id);

CREATE TABLE IF NOT EXISTS product_modifier_groups (
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    group_id    INTEGER NOT NULL REFERENCES modifier_groups(id) ON DELETE CASCADE,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (product_id, group_id)
);

-- ---------------------------------------------------------------------------
-- Tables (floor plan)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tables (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    zone        TEXT NOT NULL DEFAULT 'Indoor',
    seats       INTEGER NOT NULL DEFAULT 4 CHECK (seats > 0),
    sort_order  INTEGER NOT NULL DEFAULT 0,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);

-- ---------------------------------------------------------------------------
-- Orders / bills
--   status: open -> bill_requested -> closed
--           open -> voided (whole bill voided by a manager)
--           open -> merged (merged into another bill; see audit_log)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS orders (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no            TEXT NOT NULL UNIQUE,
    type                TEXT NOT NULL DEFAULT 'dine_in' CHECK (type IN ('dine_in','takeaway')),
    table_id            INTEGER REFERENCES tables(id) ON DELETE SET NULL,
    status              TEXT NOT NULL DEFAULT 'open'
                        CHECK (status IN ('open','bill_requested','closed','voided','merged')),
    guests              INTEGER NOT NULL DEFAULT 1 CHECK (guests >= 0),
    server_id           INTEGER REFERENCES staff(id) ON DELETE SET NULL,
    server_name         TEXT NOT NULL DEFAULT '',
    note                TEXT NOT NULL DEFAULT '',
    business_date       TEXT NOT NULL,
    opened_at           TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    closed_at           TEXT,
    closed_by           TEXT NOT NULL DEFAULT '',
    discount_type       TEXT CHECK (discount_type IS NULL OR discount_type IN ('percent','amount')),
    discount_value      INTEGER NOT NULL DEFAULT 0,
    discount_reason     TEXT NOT NULL DEFAULT '',
    discount_by         TEXT NOT NULL DEFAULT '',
    tax_rate            REAL NOT NULL DEFAULT 0,       -- rates snapshotted when the bill opens
    service_rate        REAL NOT NULL DEFAULT 0,
    tax_mode            TEXT NOT NULL DEFAULT 'inclusive' CHECK (tax_mode IN ('inclusive','exclusive','none')),
    subtotal_centavos   INTEGER NOT NULL DEFAULT 0,
    discount_centavos   INTEGER NOT NULL DEFAULT 0,
    service_centavos    INTEGER NOT NULL DEFAULT 0,
    tax_centavos        INTEGER NOT NULL DEFAULT 0,
    total_centavos      INTEGER NOT NULL DEFAULT 0,
    paid_centavos       INTEGER NOT NULL DEFAULT 0,
    change_centavos     INTEGER NOT NULL DEFAULT 0,
    receipt_no          TEXT UNIQUE,
    rev                 INTEGER NOT NULL DEFAULT 1,
    merged_into_id      INTEGER REFERENCES orders(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_orders_business_date ON orders(business_date);
CREATE INDEX IF NOT EXISTS idx_orders_table ON orders(table_id);

-- A fired batch sent to the bar or kitchen. One ticket per station per fire.
CREATE TABLE IF NOT EXISTS tickets (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id       INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    ticket_no      INTEGER NOT NULL,
    station        TEXT NOT NULL CHECK (station IN ('bar','kitchen')),
    business_date  TEXT NOT NULL,
    text           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    created_by     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tickets_order ON tickets(order_id);

CREATE TABLE IF NOT EXISTS order_items (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id             INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id           INTEGER REFERENCES products(id) ON DELETE SET NULL,
    name                 TEXT NOT NULL,
    category_name        TEXT NOT NULL DEFAULT '',
    station              TEXT NOT NULL DEFAULT 'bar' CHECK (station IN ('bar','kitchen','none')),
    qty                  INTEGER NOT NULL CHECK (qty > 0),
    unit_price_centavos  INTEGER NOT NULL CHECK (unit_price_centavos >= 0),  -- base + modifiers
    base_price_centavos  INTEGER NOT NULL DEFAULT 0,
    modifiers_json       TEXT NOT NULL DEFAULT '[]',
    note                 TEXT NOT NULL DEFAULT '',
    status               TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending','fired','ready','served','voided')),
    comped               INTEGER NOT NULL DEFAULT 0 CHECK (comped IN (0,1)),
    comp_reason          TEXT NOT NULL DEFAULT '',
    void_kind            TEXT CHECK (void_kind IS NULL OR void_kind IN ('void','comp')),
    void_reason          TEXT NOT NULL DEFAULT '',
    voided_by            TEXT NOT NULL DEFAULT '',
    voided_at            TEXT,
    seat                 INTEGER NOT NULL DEFAULT 1 CHECK (seat >= 1),
    course               TEXT NOT NULL DEFAULT 'drinks' CHECK (course IN ('drinks','food')),
    ticket_id            INTEGER REFERENCES tickets(id) ON DELETE SET NULL,
    ticket_no            INTEGER,
    added_by             TEXT NOT NULL DEFAULT '',
    created_at           TEXT NOT NULL,
    fired_at             TEXT,
    ready_at             TEXT,
    served_at            TEXT,
    line_total_centavos  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_ticket ON order_items(ticket_id);

CREATE TABLE IF NOT EXISTS payments (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id          INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    method            TEXT NOT NULL CHECK (method IN ('cash','card','gcash','ewallet','other')),
    amount_centavos   INTEGER NOT NULL CHECK (amount_centavos > 0),   -- applied to the bill
    tendered_centavos INTEGER NOT NULL DEFAULT 0,
    change_centavos   INTEGER NOT NULL DEFAULT 0,
    reference         TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    cashier           TEXT NOT NULL DEFAULT '',
    business_date     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_payments_order ON payments(order_id);
CREATE INDEX IF NOT EXISTS idx_payments_date ON payments(business_date);

-- Printable jobs. network/windows printers are attempted immediately by the
-- server (status printed/failed); browser printers stay pending until the
-- main POS prints them and acknowledges.
CREATE TABLE IF NOT EXISTS print_jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL CHECK (kind IN ('ticket','bill','receipt')),
    station       TEXT NOT NULL DEFAULT '',
    order_id      INTEGER,
    ticket_id     INTEGER,
    payload_text  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','printed','failed','skipped')),
    error         TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    printed_at    TEXT,
    created_by    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_print_jobs_status ON print_jobs(status);

-- ---------------------------------------------------------------------------
-- Reports, audit, idempotency
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS z_readings (
    business_date  TEXT PRIMARY KEY,
    data_json      TEXT NOT NULL,
    closed_at      TEXT NOT NULL,
    closed_by      TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    at           TEXT NOT NULL,
    staff_id     INTEGER,
    actor        TEXT NOT NULL DEFAULT '',
    role         TEXT NOT NULL DEFAULT '',
    device       TEXT NOT NULL DEFAULT '',
    action       TEXT NOT NULL,
    entity       TEXT NOT NULL DEFAULT '',
    entity_id    INTEGER,
    detail_json  TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(at);

-- Idempotency ledger: replayed action_id returns the original response.
CREATE TABLE IF NOT EXISTS action_log (
    action_id      TEXT PRIMARY KEY,
    device_id      INTEGER,
    type           TEXT NOT NULL DEFAULT '',
    response_json  TEXT NOT NULL,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_action_log_created ON action_log(created_at);

-- ---------------------------------------------------------------------------
-- Outbound notifications (Telegram bot). One row per message; retried by the
-- background notifier worker until sent or failed (3 attempts).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notify_queue (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    kind             TEXT NOT NULL,                 -- order | sale | void | test
    order_id         INTEGER,
    text             TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    last_error       TEXT NOT NULL DEFAULT '',
    next_attempt_at  TEXT,
    created_at       TEXT NOT NULL,
    sent_at          TEXT
);
CREATE INDEX IF NOT EXISTS idx_notify_queue_status ON notify_queue(status, next_attempt_at);
