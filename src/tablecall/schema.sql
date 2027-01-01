-- Runs at every start. Each statement is safe to run again.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS dining_tables (
    name    text PRIMARY KEY,
    seats   int  NOT NULL CHECK (seats > 0),
    area    text NOT NULL,
    -- Tables taken out of the config stay here, because old bookings point to them.
    active  boolean NOT NULL DEFAULT true
);
ALTER TABLE dining_tables ADD COLUMN IF NOT EXISTS branch text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS calls (
    id           text PRIMARY KEY,
    caller_phone text,
    channel      text NOT NULL CHECK (channel IN ('phone', 'browser')),
    started_at   timestamptz NOT NULL DEFAULT now(),
    ended_at     timestamptz,
    outcome      text NOT NULL DEFAULT 'in_progress',
    -- Seconds from the end of the caller's words to the first sound of the answer.
    median_delay real,
    transcript   jsonb
);
CREATE INDEX IF NOT EXISTS calls_started ON calls (started_at DESC);
CREATE INDEX IF NOT EXISTS calls_caller ON calls (caller_phone, started_at DESC);

CREATE TABLE IF NOT EXISTS bookings (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code        text NOT NULL,
    table_name  text NOT NULL REFERENCES dining_tables (name),
    guest_name  text NOT NULL CHECK (guest_name <> ''),
    phone       text,
    party_size  int  NOT NULL CHECK (party_size > 0),
    starts_at   timestamptz NOT NULL,
    ends_at     timestamptz NOT NULL CHECK (ends_at > starts_at),
    status      text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
    notes       text NOT NULL DEFAULT '',
    source      text NOT NULL CHECK (source IN ('phone', 'browser', 'staff')),
    call_id     text REFERENCES calls (id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    -- The rule that matters most: one table cannot have two confirmed bookings that overlap.
    -- PostgreSQL enforces it, so it holds even when two calls save at the same moment.
    CONSTRAINT no_double_booking EXCLUDE USING gist (
        table_name WITH =,
        tstzrange(starts_at, ends_at) WITH &&
    ) WHERE (status = 'confirmed')
);
-- Filled in by db.py for bookings that are older than the branches.
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS branch text NOT NULL DEFAULT '';
CREATE UNIQUE INDEX IF NOT EXISTS bookings_code ON bookings (code) WHERE status = 'confirmed';
CREATE INDEX IF NOT EXISTS bookings_start ON bookings (starts_at);
CREATE INDEX IF NOT EXISTS bookings_phone ON bookings (phone, starts_at);

-- All amounts of money are whole numbers of hundredths, such as cents.
CREATE TABLE IF NOT EXISTS orders (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code           text NOT NULL,
    branch         text NOT NULL,
    kind           text NOT NULL CHECK (kind IN ('pickup', 'delivery', 'table')),
    status         text NOT NULL DEFAULT 'new' CHECK (status IN
                       ('new', 'preparing', 'ready', 'on_the_way', 'served', 'done', 'cancelled')),
    table_name     text REFERENCES dining_tables (name),
    guest_name     text NOT NULL DEFAULT '',
    phone          text,
    address        text NOT NULL DEFAULT '',
    notes          text NOT NULL DEFAULT '',
    subtotal       int  NOT NULL CHECK (subtotal >= 0),
    delivery_fee   int  NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0),
    service_charge int  NOT NULL DEFAULT 0 CHECK (service_charge >= 0),
    total          int  NOT NULL CHECK (total = subtotal + delivery_fee + service_charge),
    ready_at       timestamptz NOT NULL,
    payment        text CHECK (payment IN ('cash', 'card')),
    paid_at        timestamptz,
    source         text NOT NULL CHECK (source IN ('phone', 'browser', 'staff')),
    call_id        text REFERENCES calls (id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'table') = (table_name IS NOT NULL)),
    CHECK (kind <> 'delivery' OR address <> ''),
    CHECK ((payment IS NULL) = (paid_at IS NULL)),
    -- Nobody closes an order that is not paid, and nobody cancels one that is.
    CHECK (status <> 'done' OR paid_at IS NOT NULL),
    CHECK (status <> 'cancelled' OR paid_at IS NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS orders_code ON orders (code)
    WHERE status NOT IN ('done', 'cancelled');
CREATE INDEX IF NOT EXISTS orders_ready ON orders (branch, ready_at);
CREATE INDEX IF NOT EXISTS orders_paid ON orders (branch, paid_at);
CREATE INDEX IF NOT EXISTS orders_phone ON orders (phone, created_at);

-- The name and the price are copies, so an old order never changes with the menu.
CREATE TABLE IF NOT EXISTS order_lines (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id   bigint NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    item_id    text NOT NULL,
    name       text NOT NULL,
    size       text NOT NULL DEFAULT '',
    quantity   int  NOT NULL CHECK (quantity > 0),
    unit_price int  NOT NULL CHECK (unit_price >= 0),
    note       text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS order_lines_order ON order_lines (order_id);

-- Dishes that a branch cannot serve now. The staff switch them off and on.
CREATE TABLE IF NOT EXISTS sold_out (
    branch  text NOT NULL,
    item_id text NOT NULL,
    since   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (branch, item_id)
);

-- One row for each phone number. The notes are the staff's own, and no guest hears them.
CREATE TABLE IF NOT EXISTS customers (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone      text NOT NULL UNIQUE,
    name       text NOT NULL,
    address    text NOT NULL DEFAULT '',
    notes      text NOT NULL DEFAULT '',
    first_seen timestamptz NOT NULL DEFAULT now(),
    last_seen  timestamptz NOT NULL DEFAULT now()
);
-- Guests who booked before this table existed.
INSERT INTO customers (phone, name, first_seen, last_seen)
SELECT phone, (array_agg(guest_name ORDER BY created_at))[1], min(created_at), max(created_at)
FROM bookings WHERE phone IS NOT NULL GROUP BY phone
ON CONFLICT (phone) DO NOTHING;

CREATE TABLE IF NOT EXISTS staff_messages (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    call_id    text REFERENCES calls (id),
    guest_name text NOT NULL,
    phone      text,
    body       text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    done_at    timestamptz
);

-- How long each part of an answer took. See measure.py for what the columns mean.
CREATE TABLE IF NOT EXISTS turns (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source       text NOT NULL CHECK (source IN ('call', 'benchmark')),
    call_id      text REFERENCES calls (id),
    at           timestamptz NOT NULL,
    stt_model    text NOT NULL,
    llm_model    text NOT NULL,
    tts_model    text NOT NULL,
    words_after  double precision,
    turn_after   double precision,
    answer_after double precision,
    stt_time     double precision,
    stt_sound    double precision,
    word_errors  double precision,
    ttft         double precision,
    llm_time     double precision,
    tokens_in    int,
    tokens_out   int,
    ttfa         double precision,
    tts_time     double precision,
    tts_sound    double precision
);
CREATE INDEX IF NOT EXISTS turns_at ON turns (at DESC);
CREATE INDEX IF NOT EXISTS turns_call ON turns (call_id);

-- Tells the staff page that something changed. It carries no personal data.
CREATE OR REPLACE FUNCTION notify_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('tablecall', TG_TABLE_NAME);
    RETURN NULL;
END $$;

CREATE OR REPLACE TRIGGER bookings_changed AFTER INSERT OR UPDATE ON bookings
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER orders_changed AFTER INSERT OR UPDATE ON orders
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER sold_out_changed AFTER INSERT OR DELETE ON sold_out
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER calls_changed AFTER INSERT OR UPDATE ON calls
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER messages_changed AFTER INSERT OR UPDATE ON staff_messages
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
