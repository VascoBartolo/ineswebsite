-- Adds the columns for admin payment links that no longer expire after 24h: the
-- booking is held until its payment deadline (hold_expires_at), reminded once
-- (reminder_due_at) and the link can be reissued (pay_link_version).
--
-- Run ONCE against production Postgres BEFORE deploying the code that uses the
-- columns: db.create_all() never adds columns to an existing table, and every
-- booking query selects all mapped columns.
--
-- Additive and nullable, so existing rows stay valid (NULL = old 24h rules).
-- Safe to re-run.

BEGIN;

ALTER TABLE bookings ADD COLUMN IF NOT EXISTS payment_link     BOOLEAN;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS reminder_due_at  TIMESTAMP;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS pay_clicked_at   TIMESTAMP;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS pay_link_version INTEGER;

COMMIT;
