from datetime import date, datetime, time, timedelta
from types import SimpleNamespace as NS

import pytest
import stripe

import convert_sent_links
import email_service
import payments
from conftest import make_booking
from models import Booking, utcnow
from test_payments import _auth, _event, fake_stripe  # noqa: F401  (fake_stripe is a fixture)

NOW = datetime(2026, 12, 1, 12, 0)  # naive UTC; the Azores are UTC−1 in December


def _slot(local):
    return NS(slot_date=local.date(), slot_time=local.time())


# ---- deadline rule ----

def test_more_than_72h_out_pays_by_48h_before_with_reminder_24h_earlier():
    b = _slot(datetime(2026, 12, 20, 17, 0))  # 18:00 UTC
    deadline = payments.link_deadline(b, NOW)
    assert deadline == datetime(2026, 12, 18, 18, 0)
    assert payments.reminder_due(deadline, NOW) == datetime(2026, 12, 17, 18, 0)


@pytest.mark.parametrize("local_slot", [
    datetime(2026, 12, 3, 23, 0),  # 60h out
    datetime(2026, 12, 2, 23, 0),  # 36h out
])
def test_under_72h_out_gets_24h_and_no_reminder(local_slot):
    deadline = payments.link_deadline(_slot(local_slot), NOW)
    assert deadline == NOW + timedelta(hours=24)
    assert payments.reminder_due(deadline, NOW) is None


def test_under_24h_out_is_capped_at_the_start():
    b = _slot(datetime(2026, 12, 1, 21, 0))  # 22:00 UTC, 10h out
    assert payments.link_deadline(b, NOW) == datetime(2026, 12, 1, 22, 0)


# ---- old links vs converted links ----

def _unpaid_link(**kw):
    for k, v in dict(status="aguarda_pagamento", payment_status="pending", stripe_session_id="cs_admin",
                     slot_date=date.today() + timedelta(days=10), slot_time=time(17, 0),
                     hold_expires_at=utcnow() + timedelta(hours=20)).items():
        kw.setdefault(k, v)
    return make_booking(**kw)


def test_expiry_spares_converted_links_and_still_cancels_old_ones(client, app, monkeypatch, fake_stripe):
    with app.app_context():
        _unpaid_link(reference="IB-NEW", stripe_session_id="cs_new", payment_link=True)
        _unpaid_link(reference="IB-OLD", stripe_session_id="cs_old", slot_time=time(18, 0))
    for sid in ("cs_new", "cs_old"):
        _event(monkeypatch, "checkout.session.expired", NS(id=sid))
        client.post("/api/stripe/webhook", data=b"{}")
    with app.app_context():
        new = Booking.query.filter_by(reference="IB-NEW").one()
        old = Booking.query.filter_by(reference="IB-OLD").one()
        assert (new.status, new.payment_status) == ("aguarda_pagamento", "pending")
        assert (old.status, old.payment_status) == ("cancelado", "expired")


def test_abandon_ignores_converted_links(client, app, monkeypatch, fake_stripe):
    expired = []
    monkeypatch.setattr(payments.stripe.checkout.Session, "expire", lambda sid: expired.append(sid))
    with app.app_context():
        _unpaid_link(reference="IB-NEW", payment_link=True)
    client.post("/api/payments/IB-NEW/abandon")
    assert expired == []
    with app.app_context():
        assert Booking.query.one().status == "aguarda_pagamento"


def test_copy_link_gives_the_pay_link_or_410_for_an_expired_old_checkout(client, app, monkeypatch, fake_stripe):
    monkeypatch.setattr(payments.stripe.checkout.Session, "retrieve", lambda sid: NS(url=None))
    with app.app_context():
        _unpaid_link(reference="IB-NEW", payment_link=True)
        _unpaid_link(reference="IB-OLD", stripe_session_id="cs_old", slot_time=time(18, 0))
    _auth(client)
    r = client.get("/api/admin/bookings/IB-NEW/payment-link")
    assert r.status_code == 200 and "/api/bookings/pay?token=" in r.get_json()["url"]
    assert client.get("/api/admin/bookings/IB-OLD/payment-link").status_code == 410


# ---- convert_sent_links.py ----

@pytest.fixture
def sent(monkeypatch):
    """Admin links are the sessions named cs_admin*; records every email."""
    monkeypatch.setattr(stripe.checkout.Session, "retrieve",
                        lambda sid: NS(metadata=NS(admin_link="1") if sid.startswith("cs_admin") else None))
    out = []
    monkeypatch.setattr(email_service, "_send", lambda *a, **k: out.append(a))
    return out


def _december(today):
    """Links sent 'today': one before the cut-off, one after, plus look-alikes."""
    now = utcnow()
    _unpaid_link(reference="IB-EARLY", stripe_session_id="cs_admin_1", slot_date=today + timedelta(days=3))
    _unpaid_link(reference="IB-LATE", stripe_session_id="cs_admin_2", slot_date=today + timedelta(days=9))
    _unpaid_link(reference="IB-PUBLIC", stripe_session_id="cs_pub", slot_date=today + timedelta(days=9),
                 slot_time=time(18, 0))
    _unpaid_link(reference="IB-PRES", stripe_session_id="cs_admin_3", regime="presencial",
                 local_consulta="Clínica", slot_date=today + timedelta(days=9), slot_time=time(19, 0))
    # Cancelled by the expiry webhook ~23h55 after it was sent, vs cancelled by hand.
    make_booking(reference="IB-GONE", status="cancelado", payment_status="expired",
                 stripe_session_id="cs_admin_4", slot_date=today + timedelta(days=10), slot_time=time(17, 0),
                 created_at=now - timedelta(hours=24), updated_at=now - timedelta(minutes=5))
    make_booking(reference="IB-BYHAND", status="cancelado", payment_status="expired",
                 stripe_session_id="cs_admin_5", slot_date=today + timedelta(days=11), slot_time=time(17, 0),
                 created_at=now - timedelta(hours=3), updated_at=now - timedelta(hours=1))


def _get(ref):
    return Booking.query.filter_by(reference=ref).one()


def test_dry_run_lists_both_groups_and_changes_nothing(app, sent, capsys):
    today = date.today()
    _december(today)
    assert convert_sent_links.run(today + timedelta(days=5), today=today) == ["IB-LATE"]
    out = capsys.readouterr().out
    assert "fica 24h     IB-EARLY" in out and "passa a 72h  IB-LATE" in out
    assert "IB-PUBLIC" not in out and "IB-PRES" not in out and "IB-GONE" not in out
    assert _get("IB-LATE").payment_link is None
    assert sent == []


def test_apply_converts_only_from_the_cutoff_and_sends_nothing(app, sent):
    today = date.today()
    _december(today)
    early_hold = _get("IB-EARLY").hold_expires_at
    convert_sent_links.run(today + timedelta(days=5), apply=True, today=today)
    late, early = _get("IB-LATE"), _get("IB-EARLY")
    assert late.payment_link is True
    assert late.hold_expires_at == payments.slot_start_utc(late) - timedelta(hours=48)
    assert late.reminder_due_at == late.hold_expires_at - timedelta(hours=24)
    assert (late.status, late.payment_status, late.stripe_session_id) == ("aguarda_pagamento", "pending", "cs_admin_2")
    assert early.payment_link is None and early.hold_expires_at == early_hold
    assert _get("IB-PRES").payment_link is None and _get("IB-PUBLIC").payment_link is None
    assert sent == []


def test_include_cancelled_restores_only_webhook_expiries(app, sent):
    today = date.today()
    _december(today)
    converted = convert_sent_links.run(today + timedelta(days=5), apply=True, include_cancelled=True, today=today)
    assert converted == ["IB-LATE", "IB-GONE"]
    gone = _get("IB-GONE")
    assert (gone.status, gone.payment_status, gone.payment_link) == ("aguarda_pagamento", "pending", True)
    assert _get("IB-BYHAND").status == "cancelado"
    assert sent == []


def test_include_cancelled_skips_a_slot_taken_meanwhile(app, sent, capsys):
    today = date.today()
    _december(today)
    make_booking(reference="IB-OTHER", slot_date=today + timedelta(days=10), slot_time=time(17, 30))
    convert_sent_links.run(today + timedelta(days=5), apply=True, include_cancelled=True, today=today)
    assert "OCUPADO      IB-GONE" in capsys.readouterr().out
    assert _get("IB-GONE").status == "cancelado"
