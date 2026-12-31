-- Runs at every start. Each statement is safe to run again.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS dining_tables (
    name    text PRIMARY KEY,
    seats   int  NOT NULL CHECK (seats > 0),
    area    text NOT NULL,
    -- Tables taken out of the config stay here, because old bookings point to them.
    active  boolean NOT NULL DEFAULT true
);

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
CREATE UNIQUE INDEX IF NOT EXISTS bookings_code ON bookings (code) WHERE status = 'confirmed';
CREATE INDEX IF NOT EXISTS bookings_start ON bookings (starts_at);
CREATE INDEX IF NOT EXISTS bookings_phone ON bookings (phone, starts_at);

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
CREATE OR REPLACE TRIGGER calls_changed AFTER INSERT OR UPDATE ON calls
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER messages_changed AFTER INSERT OR UPDATE ON staff_messages
    FOR EACH STATEMENT EXECUTE FUNCTION notify_change();
