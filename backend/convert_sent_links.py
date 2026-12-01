"""One-off (December 2026): move admin payment links sent under the old 24h rule
onto the deadline rules (payments.link_deadline), for consultations on or after
--from. Earlier consultations keep their 24h link and are only listed.

Dry run by default: prints both groups and changes nothing until --apply.
Never sends an email; the client hears again only through the 72h reminder.

    python convert_sent_links.py --from 2026-12-06 [--include-cancelled] [--apply]
"""
import argparse
from datetime import date, datetime, timedelta

import pytz
import stripe

import calendar_service
import payments
from app import app, db_busy_intervals
from models import db, Booking, utcnow

# The expiry webhook cancels ~23h55 after the link was created; an admin cancel
# leaves the same status, so the timing is what tells them apart.
EXPIRED_BY_WEBHOOK = (timedelta(hours=23, minutes=45), timedelta(hours=24, minutes=45))


def _local(dt):
    if dt is None:
        return "-"
    return pytz.utc.localize(dt).astimezone(pytz.timezone(calendar_service.TIMEZONE)).strftime("%Y-%m-%d %H:%M")


def _is_admin_link(booking):
    try:
        return payments.is_admin_link(stripe.checkout.Session.retrieve(booking.stripe_session_id))
    except stripe.StripeError as e:
        print(f"  ! {booking.reference}: Stripe lookup failed ({e}); skipped")
        return False


def _eligible(b):
    if b.status == "aguarda_pagamento":
        return b.payment_status == "pending"
    lo, hi = EXPIRED_BY_WEBHOOK
    return b.payment_status == "expired" and lo <= b.updated_at - b.created_at <= hi


def _slot_taken(b):
    start = datetime.combine(b.slot_date, b.slot_time)
    end = start + timedelta(minutes=int(b.duration_minutes))
    return any(e["start_dt"] < end and start < e["end_dt"] for e in db_busy_intervals(b.slot_date))


def run(cutoff, apply=False, include_cancelled=False, today=None):
    """Returns the references converted (or that would be, on a dry run)."""
    today = today or calendar_service.now_azores().date()
    statuses = ["aguarda_pagamento"] + (["cancelado"] if include_cancelled else [])
    rows = Booking.query.filter(
        db.func.lower(Booking.regime) == "online",
        Booking.status.in_(statuses),
        Booking.stripe_session_id.isnot(None),
        Booking.payment_link.isnot(True),
        Booking.slot_date >= today,
    ).order_by(Booking.slot_date, Booking.slot_time).all()

    now = utcnow()
    converted = []
    for b in rows:
        if not _eligible(b) or not _is_admin_link(b):
            continue
        line = f"{b.reference}  {b.slot_date} {b.slot_time.strftime('%H:%M')}  {b.nome}"
        if b.slot_date < cutoff:
            print(f"fica 24h     {line}  link expira {_local(b.hold_expires_at)}")
            continue
        restored = b.status == "cancelado"
        if restored and _slot_taken(b):
            print(f"OCUPADO      {line}  horário entretanto ocupado; não restaurada")
            continue
        deadline = payments.link_deadline(b, now)
        reminder = payments.reminder_due(deadline, now)
        print(f"passa a 72h  {line}  lembrete {_local(reminder)}  cancela se não pago {_local(deadline)}"
              + ("  (restaurada)" if restored else ""))
        converted.append(b.reference)
        if apply:
            b.payment_link = True
            b.status = "aguarda_pagamento"
            b.payment_status = "pending"
            b.hold_expires_at = deadline
            b.reminder_due_at = reminder
            db.session.flush()  # a restored booking holds its slot for the next one checked

    if apply:
        db.session.commit()
        print(f"\n{len(converted)} marcação(ões) convertida(s).")
    else:
        db.session.rollback()
        print(f"\n{len(converted)} marcação(ões) a converter. Dry run: nada foi alterado (use --apply).")
    return converted


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="cutoff", required=True, type=date.fromisoformat,
                        help="first consultation date to convert (YYYY-MM-DD)")
    parser.add_argument("--include-cancelled", action="store_true",
                        help="also restore links the expiry webhook already cancelled")
    parser.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    args = parser.parse_args()
    with app.app_context():
        run(args.cutoff, apply=args.apply, include_cancelled=args.include_cancelled)
