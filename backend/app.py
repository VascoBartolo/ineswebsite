import logging
import os
from calendar import monthrange
from datetime import datetime, date, timedelta

from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from sqlalchemy import text
from werkzeug.middleware.proxy_fix import ProxyFix
from dotenv import load_dotenv
import stripe

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
logger = logging.getLogger("ibnutricao")

from models import (
    db, Booking, Client, MAX_CHILDREN_PER_BOOKING, age_months, find_or_create_child,
    find_or_create_client, generate_unique_reference, utcnow,
)
import calendar_service
import email_service
import legal
import payments
from validation import (
    BOOKING_LIMITS, CLINICS, EMAIL_RE, REGIMES, SUJEITOS, TIPOS_CONSULTA,
    BadInput, _canon, choice, int_arg, json_body, parse_children, parse_date, parse_time, s, too_long,
)

load_dotenv()

app = Flask(__name__)

# Behind the ACA ingress + nginx, the caller's IP arrives in X-Forwarded-For.
# Without this, request.remote_addr is the proxy, so rate limiting and request
# logging key on the proxy (one shared bucket) instead of the real client.
# x_for=3 verified empirically against the live chain (2026-08-16): the request
# passes through three trusted proxies — frontend ACA ingress, frontend nginx,
# backend ACA ingress — which append exactly three entries, so the real client
# IP sits at position -3. Client-supplied X-Forwarded-For entries stay to the
# left of those three, so this cannot be spoofed.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=3, x_proto=1)

allowed_origins = [os.environ.get("FRONTEND_URL", "")]
if os.environ.get("CORS_ALLOW_LOCALHOST", "false").lower() == "true":
    allowed_origins += ["http://localhost:5173", "http://localhost:3000"]
CORS(app, origins=[o for o in allowed_origins if o])

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per minute"],
    storage_uri="memory://",
)

app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL",
    "postgresql://ibnutricao:ibnutricao@localhost:5432/ibnutricao",
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["ADMIN_PASSWORD_HASH"] = os.environ.get("ADMIN_PASSWORD_HASH", "")
app.config["ADMIN_TOKEN_SECRET"] = os.environ.get("ADMIN_TOKEN_SECRET", "")
app.config["ADMIN_COOKIE_SECURE"] = os.environ.get("ADMIN_COOKIE_SECURE", "true").lower() == "true"
app.config["ADMIN_PASSWORD_LOGIN"] = os.environ.get("ADMIN_PASSWORD_LOGIN", "") == "1"
# Cap request bodies so an oversized payload can't exhaust memory. Bookings and
# contact messages are small; 64 KB is generous. Over-limit -> 413.
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

# An empty secret would sign admin sessions and email action links with a known key.
for _key in ("ADMIN_TOKEN_SECRET", "ADMIN_PASSWORD_HASH"):
    if not app.config[_key]:
        raise RuntimeError(f"{_key} must be set")
if len(app.config["ADMIN_TOKEN_SECRET"]) < 32:
    raise RuntimeError("ADMIN_TOKEN_SECRET must be at least 32 characters")

db.init_app(app)

from admin_routes import admin_bp
app.register_blueprint(admin_bp)

from booking_action_routes import booking_action_bp
app.register_blueprint(booking_action_bp)

from payment_routes import payment_bp
app.register_blueprint(payment_bp)

import oidc
from auth_routes import auth_bp
app.register_blueprint(auth_bp)
if app.config["ADMIN_COOKIE_SECURE"] and not app.config["ADMIN_PASSWORD_LOGIN"] and not oidc.enabled():
    logger.warning("No admin sign-in available: set OIDC_AUTHORITY/OIDC_CLIENT_ID/OIDC_CLIENT_SECRET or ADMIN_PASSWORD_LOGIN=1")

limiter.limit("5 per minute")(app.view_functions["admin.login"])
limiter.limit("20 per minute")(app.view_functions["auth.start"])
limiter.limit("20 per minute")(app.view_functions["auth.callback"])
# Booking-action links are clicked by the nutritionist from email; keep them usable
# but bounded against abuse of the (signed) endpoints.
limiter.limit("30 per minute")(app.view_functions["booking_action.action_page"])
limiter.limit("30 per minute")(app.view_functions["booking_action.action_execute"])


@app.errorhandler(400)
def bad_request(e):
    return jsonify({"error": "bad_request"}), 400

@app.errorhandler(BadInput)
def bad_input(e):
    return jsonify(e.to_dict()), 400

@app.errorhandler(404)
def not_found_error(e):
    return jsonify({"error": "not_found"}), 404

@app.errorhandler(405)
def method_not_allowed(e):
    return jsonify({"error": "method_not_allowed"}), 405

@app.errorhandler(413)
def payload_too_large(e):
    return jsonify({"error": "payload_too_large"}), 413

@app.errorhandler(429)
def rate_limited(e):
    return jsonify({"error": "rate_limited", "message": "Demasiados pedidos. Tente novamente mais tarde."}), 429

@app.errorhandler(500)
def internal_error(e):
    logger.exception("Unhandled exception")
    return jsonify({"error": "internal_error"}), 500


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    return response


@app.after_request
def log_request(response):
    logger.info("%s %s %s %s", request.method, request.path, response.status_code, request.remote_addr)
    return response


# ---- Business logic ----


def compute_price(is_first: bool, regime: str, n_children: int = 1) -> float:
    """
    Presencial: primeira=55€, seguimento=50€
    Online:     always 50€ regardless of first/following
    Two siblings in one consultation: +10€ (65€ / 60€ presencial, 60€ online).
    """
    extra = 10.0 if n_children == 2 else 0.0
    if regime.lower() == "presencial":
        return (55.0 if is_first else 50.0) + extra
    return 50.0 + extra


def compute_duration(sujeito: str, is_first: bool) -> int:
    """First consultation is 60 min (adults and babies); follow-ups are 45 min."""
    return 60 if is_first else 45


def db_busy_intervals_range(start_date, end_date):
    """Confirmed DB bookings in [start_date, end_date] bucketed by date, as event
    dicts compatible with calendar_service. One query for the whole range."""
    now = utcnow()
    bookings = Booking.query.filter(
        Booking.slot_date >= start_date,
        Booking.slot_date <= end_date,
        db.or_(
            Booking.status == "confirmado",
            # Pending requests hold the slot too, until their payment deadline
            # lapses; expired ones are freed lazily, without a scheduler.
            db.and_(Booking.status == "pendente",
                    db.or_(Booking.capture_before.is_(None), Booking.capture_before > now)),
            # An open Checkout holds it only for the length of the hold.
            db.and_(Booking.status == "aguarda_pagamento", Booking.hold_expires_at > now),
        ),
    ).all()
    buckets = {}
    for b in bookings:
        start = datetime.combine(b.slot_date, b.slot_time)
        end = start + timedelta(minutes=int(b.duration_minutes))
        buckets.setdefault(b.slot_date, []).append({
            "start_dt": start,
            "end_dt": end,
            "location": (b.regime.lower(), b.local_consulta),
        })
    return buckets


def db_busy_intervals(query_date):
    """Returns DB bookings as event dicts compatible with calendar_service."""
    return db_busy_intervals_range(query_date, query_date).get(query_date, [])


# ---- Routes ----

@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/api/availability")
def availability():
    date_str = request.args.get("date", "").strip()
    duration = int_arg("duration", 60, 30, 180)
    regime = request.args.get("regime", "").strip().lower() or None
    local_consulta = request.args.get("local_consulta", "").strip() or None

    if not date_str:
        return jsonify({"error": "date required"}), 400

    try:
        query_date = date.fromisoformat(date_str)
    except ValueError:
        return jsonify({"error": "invalid date"}), 400

    if query_date < calendar_service.now_azores().date():
        return jsonify({"slots": [], "date": date_str})

    new_location = (regime, local_consulta) if regime else None
    all_events = db_busy_intervals(query_date) + calendar_service.get_gcal_events(query_date)
    slots = calendar_service.get_available_slots(query_date, duration, all_events, new_location)
    return jsonify({"slots": slots, "date": date_str})


@app.route("/api/availability/month")
def availability_month():
    """
    Number of free slots for every day of a month, so the booking calendar can
    show availability at a glance. Deliberately batched: ONE Google Calendar
    fetch and ONE DB query for the whole month, not one per day.
    """
    year = int_arg("year", None, 2020, 2100)
    month = int_arg("month", None, 1, 12)
    if year is None or month is None:
        return jsonify({"error": "year and month required"}), 400

    duration = int_arg("duration", 60, 30, 180)
    regime = request.args.get("regime", "").strip().lower() or None
    local_consulta = request.args.get("local_consulta", "").strip() or None
    new_location = (regime, local_consulta) if regime else None

    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])

    gcal_by_day = calendar_service.get_gcal_events_range(first, last)
    db_by_day = db_busy_intervals_range(first, last)

    today = calendar_service.now_azores().date()
    days = {}
    current = first
    while current <= last:
        if current < today:
            days[current.isoformat()] = 0
        else:
            events = db_by_day.get(current, []) + gcal_by_day.get(current, [])
            days[current.isoformat()] = len(
                calendar_service.get_available_slots(current, duration, events, new_location)
            )
        current += timedelta(days=1)

    return jsonify({"year": year, "month": month, "days": days})


class SlotUnavailable(Exception):
    pass


@app.errorhandler(SlotUnavailable)
def slot_unavailable(e):
    return jsonify({"error": "slot_unavailable", "message": "Este horário já não está disponível. Por favor escolha outro."}), 409


def booking_from_form(data, status):
    """Validate the public booking form, lock the day and re-check the slot.
    Returns an unsaved Booking; the day's lock is held until the caller commits."""
    idade = data.get("idade")
    idade = str(idade).strip() if isinstance(idade, (str, int)) and not isinstance(idade, bool) else ""
    values = {f: s(data, f) for f in ("sujeito", "tipo_consulta", "regime", "nome", "email", "contacto")}
    values["idade"] = idade
    required = ["sujeito", "tipo_consulta", "regime", "nome", "email", "contacto", "slot_date", "slot_time"]
    # A baby's age is computed from its birth date; only adults type theirs.
    if _canon(values["sujeito"]) != _canon("bebé"):
        required.append("idade")
    missing = [f for f in required if not (values[f] if f in values else data.get(f))]
    if missing:
        raise BadInput(f"missing fields: {', '.join(missing)}")

    field = too_long(data, BOOKING_LIMITS)
    if field:
        raise BadInput("field_too_long", field)
    if not EMAIL_RE.match(values["email"]):
        raise BadInput("invalid_email", message="Email inválido.")
    # The checkbox is UX; this is the control. The timestamp is taken here, never
    # from the client, so it stands as evidence.
    if data.get("terms_accepted") is not True:
        raise BadInput("terms_not_accepted", message="É necessário aceitar os Termos e Condições e a Política de Privacidade.")

    # Price and duration derive from these, so only the options the form offers are accepted.
    sujeito = choice(data, "sujeito", SUJEITOS)
    regime = choice(data, "regime", REGIMES)
    tipo_consulta = choice(data, "tipo_consulta", TIPOS_CONSULTA[sujeito])
    local_consulta_val = choice(data, "local_consulta", CLINICS) if regime == "presencial" else None

    is_first = data.get("is_first", True)
    if not isinstance(is_first, bool):
        raise BadInput("invalid_is_first", "is_first")

    slot_date = parse_date(data["slot_date"])
    slot_time = parse_time(data["slot_time"])

    children = parse_children(data.get("criancas"), MAX_CHILDREN_PER_BOOKING) if sujeito == "bebé" else []
    if children:
        values["idade"] = " / ".join(f"{age_months(birth, slot_date)} meses" for _, birth in children)

    price = compute_price(is_first, regime, len(children) or 1)
    duration = compute_duration(sujeito, is_first)
    new_location = (regime, local_consulta_val)

    # Serialize concurrent bookings for the same day so the availability check and the
    # insert below can't interleave into a double-booking (TOCTOU). Transaction-scoped
    # advisory lock: auto-released on commit/rollback and shared across all replicas.
    # Postgres only — a harmless no-op on SQLite (tests).
    if db.engine.dialect.name == "postgresql":
        db.session.execute(text("SELECT pg_advisory_xact_lock(:k)"),
                           {"k": int(slot_date.strftime("%Y%m%d"))})

    # Confirm slot still available
    all_events = db_busy_intervals(slot_date) + calendar_service.get_gcal_events(slot_date)
    available = calendar_service.get_available_slots(slot_date, duration, all_events, new_location)
    if slot_time.strftime("%H:%M") not in available:
        raise SlotUnavailable()

    client = find_or_create_client(values["email"], values["nome"], values["contacto"])
    return Booking(
        client=client,
        children=[find_or_create_child(client, nome, birth) for nome, birth in children],
        reference=generate_unique_reference(),
        sujeito=sujeito,
        tipo_consulta=tipo_consulta,
        regime=regime,
        local_consulta=local_consulta_val,
        nome=values["nome"],
        idade=values["idade"],
        email=values["email"].lower(),
        contacto=values["contacto"],
        contexto=s(data, "contexto") or None,
        slot_date=slot_date,
        slot_time=slot_time,
        duration_minutes=duration,
        price=price,
        is_first=is_first,
        status=status,
        terms_accepted_at=utcnow(),
        terms_version=legal.TERMS_VERSION,
    )


@app.route("/api/bookings", methods=["POST"])
@limiter.limit("10 per minute")
def create_booking():
    data = json_body()
    # Online consultations are paid up front through /api/payments/checkout.
    if s(data, "regime").lower() == "online":
        return jsonify({"error": "payment_required"}), 400
    booking = booking_from_form(data, "pendente")

    db.session.add(booking)
    db.session.commit()

    # NB: no Google Calendar event is created here. The event is created only when
    # the nutritionist approves the request (see booking_action_routes.action_execute).
    # The slot is still held meanwhile because pending bookings count as busy.

    # Email notifications. The client is told the slot is reserved and awaiting the
    # nutritionist's confirmation ("Consulta Marcada"); she confirms/revises from the
    # action buttons in her own notification email.
    email_service.send_booking_received_client(booking)
    email_service.send_nutritionist_new_booking(booking)

    return jsonify({"booking": booking.to_dict()}), 201


@app.route("/api/payments/checkout", methods=["POST"])
@limiter.limit("10 per minute")
def create_checkout():
    """The online variant of create_booking: the slot is held while the client
    pays on Stripe, and the stripe webhook turns it into a pendente request."""
    data = json_body()
    if s(data, "regime").lower() != "online":
        return jsonify({"error": "online_only"}), 400
    if not payments.enabled():
        return jsonify({"error": "payments_unavailable",
                        "message": "Os pagamentos online estão temporariamente indisponíveis."}), 503
    booking = booking_from_form(data, "aguarda_pagamento")
    try:
        session = payments.create_checkout(booking)
    except stripe.StripeError as e:
        db.session.rollback()
        logger.error("Checkout creation failed: %s", e)
        return jsonify({"error": "payment_error",
                        "message": "Não foi possível iniciar o pagamento. Tente novamente."}), 502
    db.session.add(booking)
    db.session.commit()
    return jsonify({"url": session.url, "reference": booking.reference}), 201


@app.route("/api/payments/<reference>/abandon", methods=["POST"])
@limiter.limit("10 per minute")
def abandon_checkout(reference):
    """The client came back from Checkout without paying: free the slot now, not
    when the hold lapses, so they can choose it again. Only an unpaid Checkout is
    affected, and the reference is unguessable."""
    booking = Booking.query.filter_by(reference=reference.upper()).first()
    if (booking and booking.status == "aguarda_pagamento" and not booking.payment_link
            and payments.expire_checkout(booking)):
        booking.status = "cancelado"
        db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/contact", methods=["POST"])
@limiter.limit("5 per minute")
def contact():
    data = json_body()
    name = s(data, "name")
    email = s(data, "email").lower()
    subject = s(data, "subject")
    message = s(data, "message")

    if not name or not email or not subject or not message:
        return jsonify({"error": "missing fields"}), 400
    if len(name) > 200 or len(email) > 200 or len(subject) > 200 or len(message) > 5000:
        return jsonify({"error": "field_too_long"}), 400
    if not EMAIL_RE.match(email):
        return jsonify({"error": "invalid_email", "message": "Email inválido."}), 400

    phone = s(data, "phone")[:50]
    email_service.send_contact_message(name, email, phone, subject, message)
    return jsonify({"message": "sent"}), 200


def _client_booking(reference, email):
    """The booking with this reference, if `email` is the one typed on it or the
    client's current one (the admin may have corrected it on the profile)."""
    return Booking.query.outerjoin(Client).filter(
        Booking.reference == reference.upper(),
        db.or_(db.func.lower(Booking.email) == email, Client.email == email),
    ).first()


@app.route("/api/bookings/lookup", methods=["POST"])
@limiter.limit("20 per minute")
def lookup():
    # POST body, not query string: a URL carrying the client's email ends up in
    # proxy access logs and browser history.
    data = json_body()
    reference = s(data, "reference").upper()
    email = s(data, "email").lower()

    if not reference or not email:
        return jsonify({"error": "reference and email required"}), 400

    booking = _client_booking(reference, email)

    if not booking:
        return jsonify({"error": "not_found", "message": "Marcação não encontrada."}), 404

    return jsonify({"booking": booking.to_dict()})


@app.route("/api/bookings/<reference>/cancel", methods=["PUT"])
@limiter.limit("20 per minute")
def cancel_booking(reference):
    data = json_body()
    email = s(data, "email").lower()

    booking = _client_booking(reference, email)

    if not booking:
        return jsonify({"error": "not_found"}), 404
    if booking.status == "cancelado":
        return jsonify({"error": "already_cancelled"}), 400

    slot_dt = datetime.combine(booking.slot_date, booking.slot_time)
    if slot_dt < calendar_service.now_azores():
        return jsonify({"error": "past_booking", "message": "Não é possível cancelar uma consulta passada."}), 400

    # Settle the money first: a failed refund must leave the booking as it was,
    # not cancelled with the client still charged.
    try:
        refunded = payments.client_cancel(booking)
    except payments.PaymentError as e:
        db.session.rollback()
        logger.error("Client cancel: refund failed for %s: %s", booking.reference, e)
        return jsonify({"error": "refund_failed",
                        "message": "Não foi possível processar o reembolso. Por favor contacte-nos."}), 502

    booking.status = "cancelado"
    booking.updated_at = utcnow()
    db.session.commit()

    if booking.google_event_id:
        calendar_service.delete_event(booking.google_event_id)

    email_service.send_booking_cancelled_client(booking, refunded)
    email_service.send_nutritionist_cancellation(booking)

    return jsonify({"message": "cancelled", "refunded": float(refunded), "booking": booking.to_dict()})


@app.route("/api/bookings/<reference>/edit-request", methods=["PUT"])
@limiter.limit("20 per minute")
def edit_request(reference):
    data = json_body()
    email = s(data, "email").lower()
    message = s(data, "message")

    if not message:
        return jsonify({"error": "message required"}), 400
    if len(message) > 2000:
        return jsonify({"error": "field_too_long", "field": "message"}), 400

    booking = _client_booking(reference, email)

    if not booking:
        return jsonify({"error": "not_found"}), 404
    if booking.status == "cancelado":
        return jsonify({"error": "booking_cancelled"}), 400

    email_service.send_nutritionist_edit_request(booking, message)
    return jsonify({"message": "edit_request_sent"})


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true",
            host="0.0.0.0", port=5000)
