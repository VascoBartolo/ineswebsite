-- Clients and their children, with every booking linked to its client.
--
-- Order in production:
--   1. Run this file ONCE against production Postgres BEFORE deploying the code:
--      db.create_all() never adds columns to an existing table, and every booking
--      query selects all mapped columns.
--   2. Deploy the backend.
--   3. Run `python backfill_clients.py --dry-run`, then `python backfill_clients.py`
--      inside the backend container. It links every booking to a client and then
--      makes bookings.client_id NOT NULL.
--
-- The column stays nullable until step 3 so the old code, still running between
-- steps 1 and 2, can keep inserting bookings. Safe to re-run.

BEGIN;

CREATE TABLE IF NOT EXISTS clients (
    id         SERIAL PRIMARY KEY,
    nome       VARCHAR(200),
    email      VARCHAR(200) NOT NULL UNIQUE,
    contacto   VARCHAR(50),
    notas      TEXT,
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS children (
    id              SERIAL PRIMARY KEY,
    client_id       INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    nome            VARCHAR(200) NOT NULL,
    data_nascimento DATE,
    notas           TEXT,
    created_at      TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_children_client_id ON children (client_id);

CREATE TABLE IF NOT EXISTS booking_children (
    booking_id INTEGER NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    child_id   INTEGER NOT NULL REFERENCES children(id) ON DELETE CASCADE,
    PRIMARY KEY (booking_id, child_id)
);

ALTER TABLE bookings ADD COLUMN IF NOT EXISTS client_id INTEGER REFERENCES clients(id);
CREATE INDEX IF NOT EXISTS ix_bookings_client_id ON bookings (client_id);

COMMIT;
