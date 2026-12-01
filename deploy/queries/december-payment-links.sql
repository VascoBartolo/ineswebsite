-- Read-only preview (December 2026): which unpaid online payment links keep the
-- old 24h rule (consultations up to Dec 5) and which move to the 72h reminder +
-- 48h deadline (Dec 6 onward). Changes nothing; safe to run any time.
--
--   psql "<database-url>" -f deploy/queries/december-payment-links.sql
--
-- Admin links are recognised by their 24h hold (public checkouts hold ~35 min).
-- backend/convert_sent_links.py (dry run) prints the authoritative list, since it
-- also checks Stripe's admin_link metadata. Times are Azores wall-clock.

-- 1) One row per unpaid link, with its group.
SELECT
  CASE WHEN slot_date <= DATE '2026-12-05' THEN '24h (sem alterações)'
       ELSE '72h (lembrete + prazo 48h)' END                           AS grupo,
  reference, nome, email,
  slot_date, to_char(slot_time, 'HH24:MI')                             AS hora,
  created_at      AT TIME ZONE 'UTC' AT TIME ZONE 'Atlantic/Azores'    AS link_enviado,
  hold_expires_at AT TIME ZONE 'UTC' AT TIME ZONE 'Atlantic/Azores'    AS link_atual_expira,
  CASE WHEN slot_date > DATE '2026-12-05'
       THEN (slot_date + slot_time) - INTERVAL '72 hours' END          AS lembrete_em,
  CASE WHEN slot_date > DATE '2026-12-05'
       THEN (slot_date + slot_time) - INTERVAL '48 hours' END          AS cancela_se_nao_pago_em
FROM bookings
WHERE lower(regime) = 'online'
  AND status = 'aguarda_pagamento'
  AND payment_status = 'pending'
  AND hold_expires_at - created_at > INTERVAL '1 hour'
  AND slot_date >= DATE '2026-12-01'
ORDER BY grupo, slot_date, slot_time;

-- 2) Totals per group.
SELECT CASE WHEN slot_date <= DATE '2026-12-05' THEN '24h' ELSE '72h' END AS grupo,
       count(*) AS marcacoes
FROM bookings
WHERE lower(regime) = 'online'
  AND status = 'aguarda_pagamento'
  AND payment_status = 'pending'
  AND hold_expires_at - created_at > INTERVAL '1 hour'
  AND slot_date >= DATE '2026-12-01'
GROUP BY 1
ORDER BY 1;

-- 3) Presencial must never carry a payment link. Expected: no rows.
SELECT reference, nome, slot_date, status, payment_status
FROM bookings
WHERE lower(regime) = 'presencial'
  AND (status = 'aguarda_pagamento' OR payment_status IS NOT NULL);
