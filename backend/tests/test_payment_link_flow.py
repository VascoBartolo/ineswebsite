from datetime import date, time, timedelta
from types import SimpleNamespace as NS

import pytest
import stripe

import app as app_module
import email_service
import payment_routes
import payments
from conftest import make_booking
from models import Booking, db, utcnow
from test_payments import _auth, fake_stripe  # noqa: F401  (fake_stripe is a fixture)


def _link_booking(**kw):
    """An unpaid admin payment link on the deadline rules, 10 days out."""
    kw.setdefault("slot_date", date.today() + timedelta(days=10))
    kw.setdefault("slot_time", time(17, 0))
    b = make_booking(status="aguarda_pagamento", **kw)
    payments.start_link(b)
    db.session.commit()
    return b


def _token(booking):
    return payments.pay_url(booking).split("token=", 1)[1]


@pytest.fixture
def sessions(monkeypatch, fake_stripe):
    """Stripe Checkout state by session id; expire() fails unless the session is open."""
    state = {}

    def retrieve(sid):
        return NS(id=sid, status=state.get(sid, "open"), url=f"https://checkout.stripe.com/{sid}")

    def expire(sid):
        if state.get(sid, "open") != "open":
            raise stripe.InvalidRequestError("not open", None)
        state[sid] = "expired"

    monkeypatch.setattr(payments.stripe.checkout.Session, "retrieve", retrieve)
    monkeypatch.setattr(payments.stripe.checkout.Session, "expire", expire)
    return state


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(email_service, "_send", lambda to, subject, html, reply_to=None, ics=None: sent.append((to, subject)))
    return sent


# ---- the client's pay link ----

def test_pay_page_shows_deadline_and_has_no_side_effects(client, app, fake_stripe):
    with app.app_context():
        token = _token(_link_booking())
    r = client.get(f"/api/bookings/pay?token={token}")
    assert r.status_code == 200
    assert "Pagar 50€" in r.get_data(as_text=True)
    assert "https://checkout.stripe.com" in r.headers["Content-Security-Policy"]
    assert fake_stripe["sessions"] == []
    with app.app_context():
        assert Booking.query.one().pay_clicked_at is None


def test_pay_reuses_an_open_checkout_and_replaces_an_expired_one(client, app, sessions, fake_stripe):
    with app.app_context():
        token = _token(_link_booking())
    first = client.post("/api/bookings/pay", data={"token": token})
    assert (first.status_code, first.headers["Location"]) == (303, "https://checkout.stripe.com/x")
    again = client.post("/api/bookings/pay", data={"token": token})
    assert again.headers["Location"] == "https://checkout.stripe.com/cs_1"  # the same open Checkout
    assert len(fake_stripe["sessions"]) == 1
    sessions["cs_1"] = "expired"
    client.post("/api/bookings/pay", data={"token": token})
    assert len(fake_stripe["sessions"]) == 2
    with app.app_context():
        b = Booking.query.one()
        assert b.stripe_session_id == "cs_2" and b.pay_clicked_at is not None
        assert b.hold_expires_at == payments.slot_start_utc(b) - timedelta(hours=48)  # deadline untouched


@pytest.mark.parametrize("change, status, text", [
    (dict(status="cancelado"), 200, "cancelada"),
    (dict(status="confirmado", payment_status="paid"), 200, "já paga"),
    (dict(pay_link_version=1), 410, "já não é válido"),
    (dict(hold_expires_at="past"), 410, "Prazo de pagamento terminado"),
])
def test_pay_link_explains_why_it_cannot_be_paid(client, app, fake_stripe, change, status, text):
    with app.app_context():
        b = _link_booking()
        token = _token(b)
        for k, v in change.items():
            setattr(b, k, utcnow() - timedelta(minutes=1) if v == "past" else v)
        db.session.commit()
    for r in (client.get(f"/api/bookings/pay?token={token}"),
              client.post("/api/bookings/pay", data={"token": token})):
        assert r.status_code == status and text in r.get_data(as_text=True)
    assert fake_stripe["sessions"] == []


def test_forged_pay_token_is_rejected(client, app, fake_stripe):
    with app.app_context():
        _link_booking()
    assert client.get("/api/bookings/pay?token=forged").status_code == 400


# ---- admin: reissue the link ----

def test_new_link_invalidates_the_old_one_and_keeps_the_deadline(client, app, sessions, fake_stripe):
    with app.app_context():
        b = _link_booking()
        old, deadline = _token(b), b.hold_expires_at
    client.post("/api/bookings/pay", data={"token": old})  # opens cs_1
    _auth(client)
    r = client.post("/api/admin/bookings/IB-TEST0001/payment-link")
    assert r.status_code == 200
    new = r.get_json()["url"].split("token=", 1)[1]
    assert sessions["cs_1"] == "expired"
    assert client.get(f"/api/bookings/pay?token={old}").status_code == 410
    assert client.get(f"/api/bookings/pay?token={new}").status_code == 200
    assert client.get("/api/admin/bookings/IB-TEST0001/payment-link").get_json()["url"].endswith(new)
    with app.app_context():
        b = Booking.query.one()
        assert (b.pay_link_version, b.stripe_session_id, b.hold_expires_at) == (1, None, deadline)


def test_new_link_refused_when_already_paid(client, app, sessions, fake_stripe):
    with app.app_context():
        _link_booking(stripe_session_id="cs_paid")
    sessions["cs_paid"] = "complete"
    _auth(client)
    assert client.post("/api/admin/bookings/IB-TEST0001/payment-link").status_code == 409
    with app.app_context():
        assert Booking.query.one().pay_link_version is None


def test_email_the_current_link(client, app, mails, fake_stripe):
    with app.app_context():
        _link_booking()
    _auth(client)
    assert client.post("/api/admin/bookings/IB-TEST0001/payment-link/email").status_code == 200
    assert mails == [("cliente@teste.pt", "Pagamento da Consulta — IB-TEST0001")]


def test_rescheduling_moves_the_deadline_and_reminder(client, app, fake_stripe):
    with app.app_context():
        _link_booking()
    _auth(client)
    later = date.today() + timedelta(days=20)
    client.put("/api/admin/bookings/IB-TEST0001", json={"slot_date": later.isoformat(), "notify": False})
    with app.app_context():
        b = Booking.query.one()
        assert b.slot_date == later
        assert b.hold_expires_at == payments.slot_start_utc(b) - timedelta(hours=48)
        assert b.reminder_due_at == b.hold_expires_at - timedelta(hours=24)


def test_cancelling_an_unpaid_link_without_checkout_marks_it_expired(client, app, fake_stripe):
    with app.app_context():
        _link_booking()
    _auth(client)
    client.post("/api/admin/bookings/IB-TEST0001/cancel", json={"notify": False})
    with app.app_context():
        b = Booking.query.one()
        assert (b.status, b.payment_status) == ("cancelado", "expired")


# ---- the sweep job ----

def _due(b, **minutes_ago):
    for k, v in minutes_ago.items():
        setattr(b, k, utcnow() - timedelta(minutes=v))
    db.session.commit()


def test_sweep_sends_the_reminder_once(app, mails, fake_stripe):
    _due(_link_booking(), reminder_due_at=1)
    payment_routes.sweep_payment_links()
    payment_routes.sweep_payment_links()
    assert mails == [("cliente@teste.pt", "Pagamento em Falta — IB-TEST0001"),
                     (email_service.NUTRITIONIST_EMAIL, "Pagamento em Falta — IB-TEST0001 — Cliente Teste")]
    b = Booking.query.one()
    assert (b.status, b.reminder_due_at) == ("aguarda_pagamento", None)


def test_sweep_cancels_at_the_deadline_and_frees_the_slot_once(app, mails, sessions, fake_stripe):
    b = _link_booking(stripe_session_id="cs_open")
    slot_date = b.slot_date
    _due(b, hold_expires_at=1, reminder_due_at=1500)
    payment_routes.sweep_payment_links()
    payment_routes.sweep_payment_links()
    assert sessions["cs_open"] == "expired"
    assert mails == [("cliente@teste.pt", "Marcação Cancelada — IB-TEST0001"),
                     (email_service.NUTRITIONIST_EMAIL, "Marcação Libertada — IB-TEST0001 — Cliente Teste")]
    assert Booking.query.one().status == "cancelado"
    assert app_module.db_busy_intervals(slot_date) == []


def test_sweep_leaves_a_link_paid_at_the_last_minute(app, mails, sessions, fake_stripe):
    _due(_link_booking(stripe_session_id="cs_paid"), hold_expires_at=1)
    sessions["cs_paid"] = "complete"
    payment_routes.sweep_payment_links()
    assert mails == [] and Booking.query.one().status == "aguarda_pagamento"


def test_sweep_ignores_old_24h_links_and_presencial(app, mails, fake_stripe):
    make_booking(reference="IB-OLD", status="aguarda_pagamento", payment_status="pending",
                 hold_expires_at=utcnow() - timedelta(minutes=1), reminder_due_at=utcnow() - timedelta(minutes=1))
    make_booking(reference="IB-PRES", regime="presencial", local_consulta="Clínica", slot_time=time(9, 0))
    payment_routes.sweep_payment_links()
    assert mails == []


# ---- presencial clients get no automatic emails ----

CLIENT_EMAILS = [
    lambda b: email_service.send_booking_received_client(b),
    lambda b: email_service.send_booking_confirmed_client(b),
    lambda b: email_service.send_booking_review_client(b),
    lambda b: email_service.send_booking_updated_client(b),
    lambda b: email_service.send_booking_cancelled_client(b, 0),
    lambda b: email_service.send_payment_expired_client(b, 0),
    lambda b: email_service.send_refund_client(b, 0),
    lambda b: email_service.send_payment_link_client(b, "https://x"),
    lambda b: email_service.send_payment_reminder_client(b, "https://x"),
    lambda b: email_service.send_payment_link_lapsed_client(b),
]


@pytest.mark.parametrize("send", CLIENT_EMAILS)
def test_client_emails_go_only_to_online_clients(app, mails, send):
    online = make_booking(reference="IB-ONLINE", hold_expires_at=utcnow() + timedelta(days=1))
    presencial = make_booking(reference="IB-PRES", regime="Presencial", local_consulta="Clínica",
                              slot_time=time(9, 0), hold_expires_at=utcnow() + timedelta(days=1))
    send(presencial)
    assert mails == []
    send(online)
    assert len(mails) == 1


def test_nutritionist_still_hears_about_presencial(app, mails):
    email_service.send_nutritionist_new_booking(make_booking(regime="presencial", local_consulta="Clínica"))
    assert [to for to, _ in mails] == [email_service.NUTRITIONIST_EMAIL]
